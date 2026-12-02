"""Connecting integrations that need the user's own authorization.

Twitch chat: Device Code Flow. The device_code never leaves the server (kept encrypted until used);
the dashboard only shows the user_code and the twitch.tv/activate link, then polls.

YouTube (M8): OAuth for web server apps. The dashboard opens Google's page; Google sends the browser back to
/youtube/callback with a code and the `state` we made (used once, 10 minutes), and we return to /integracoes.
"""

import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import SystemConfiguration
from app.platforms.base import PlatformError, PlatformUnavailable
from app.platforms.twitch_user import TwitchUserTokenStore
from app.platforms.tiktok_oauth import TikTokAccounts
from app.platforms.youtube_oauth import YouTubeAccounts
from app.security import CurrentUser

router = APIRouter(prefix="/api/integrations", tags=["integrations"], dependencies=[CurrentUser])

DEVICE_KEY = "twitch_user:device"


def _store(request: Request) -> TwitchUserTokenStore:
    return TwitchUserTokenStore(request.app.state.session_factory, request.app.state.vault,
                                request.app.state.twitch_user_auth)


@router.get("/twitch-chat")
def twitch_chat_status(request: Request):
    available = request.app.state.twitch_user_auth is not None
    return {"available": available, **_store(request).status()}


@router.post("/twitch-chat/connect")
async def twitch_chat_connect(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    auth = request.app.state.twitch_user_auth
    if auth is None:
        raise HTTPException(409, "Configura primeiro TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET no .env")
    try:
        start = await auth.start_device()
    except (PlatformError, PlatformUnavailable) as exc:
        raise HTTPException(502, str(exc)) from exc
    expires = datetime.now(timezone.utc) + timedelta(seconds=start.expires_in)
    value = {"blob": request.app.state.vault.encrypt({"device_code": start.device_code}),
             "expires_at": expires.isoformat(), "interval": start.interval}
    row = session.get(SystemConfiguration, DEVICE_KEY)
    if row:
        row.value = value
    else:
        session.add(SystemConfiguration(key=DEVICE_KEY, value=value))
    audit(session, user, "integration.twitch_chat.connect_started")
    session.commit()
    return {"user_code": start.user_code, "verification_uri": start.verification_uri,
            "interval": start.interval, "expires_in": start.expires_in}


@router.post("/twitch-chat/poll")
async def twitch_chat_poll(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    auth = request.app.state.twitch_user_auth
    row = session.get(SystemConfiguration, DEVICE_KEY)
    if auth is None or row is None:
        return {"status": "not_started"}
    if datetime.fromisoformat(row.value["expires_at"]) <= datetime.now(timezone.utc):
        session.delete(row)
        session.commit()
        return {"status": "expired"}
    device_code = request.app.state.vault.decrypt(row.value["blob"])["device_code"]
    try:
        result = await auth.poll_device(device_code)
    except PlatformUnavailable as exc:
        return {"status": "pending", "detail": str(exc)}
    if result.status == "connected":
        _store(request).save(result)
        session.delete(row)
        audit(session, user, "integration.twitch_chat.connected", details={"login": result.login})
        session.commit()
        return {"status": "connected", "login": result.login}
    if result.status == "failed":
        session.delete(row)
        session.commit()
        return {"status": "failed", "error": result.error}
    return {"status": result.status, "interval": row.value.get("interval", 5)}


@router.delete("/twitch-chat", status_code=204)
def twitch_chat_disconnect(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    _store(request).delete()
    audit(session, user, "integration.twitch_chat.disconnected")
    session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- YouTube (publishing)
YOUTUBE_STATE_KEY = "youtube:oauth_state"
STATE_MINUTES = 10


def youtube_accounts(request: Request) -> YouTubeAccounts:
    return YouTubeAccounts(request.app.state.session_factory, request.app.state.vault, request.app.state.youtube_oauth)


def _back(request: Request, outcome: str, detail: str = "", platform: str = "youtube") -> RedirectResponse:
    url = request.app.state.settings.dashboard_url.rstrip("/") + f"/integracoes?{platform}={outcome}"
    return RedirectResponse(url + (f"&detalhe={quote(detail[:200])}" if detail else ""), status_code=303)


class YouTubeAccountUpdate(BaseModel):
    language: Literal["pt", "en"]


@router.get("/youtube")
def youtube_status(request: Request):
    oauth = request.app.state.youtube_oauth
    return {"available": oauth is not None, "redirect_uri": oauth.redirect_uri if oauth else None,
            "accounts": youtube_accounts(request).list()}


@router.post("/youtube/connect")
def youtube_connect(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    oauth = request.app.state.youtube_oauth
    if oauth is None:
        raise HTTPException(409, "Configura primeiro YOUTUBE_OAUTH_CLIENT_ID e YOUTUBE_OAUTH_CLIENT_SECRET no .env")
    state = secrets.token_urlsafe(24)
    value = {"state": state, "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=STATE_MINUTES)).isoformat()}
    row = session.get(SystemConfiguration, YOUTUBE_STATE_KEY)
    if row:
        row.value = value
    else:
        session.add(SystemConfiguration(key=YOUTUBE_STATE_KEY, value=value))
    audit(session, user, "integration.youtube.connect_started")
    session.commit()
    return {"url": oauth.auth_url(state)}


@router.get("/youtube/callback")
async def youtube_callback(request: Request, state: str = "", code: str | None = None, error: str | None = None,
                           session: Session = Depends(get_session), user: str = CurrentUser):
    oauth = request.app.state.youtube_oauth
    row = session.get(SystemConfiguration, YOUTUBE_STATE_KEY)
    expected = row.value if row else None
    if row:  # used once, whatever happens
        session.delete(row)
        session.commit()
    if error:
        return _back(request, "erro", "Autorização recusada na Google" if error == "access_denied" else error)
    if (oauth is None or not code or not expected or not hmac.compare_digest(state, expected["state"])
            or datetime.fromisoformat(expected["expires_at"]) <= datetime.now(timezone.utc)):
        return _back(request, "erro", "Pedido de ligação inválido ou expirado: tenta outra vez")
    try:
        tokens, channel = await oauth.connect(code)
        youtube_accounts(request).save(channel, tokens)
    except (PlatformError, ValueError) as exc:
        return _back(request, "erro", str(exc))
    audit(session, user, "integration.youtube.connected", details={"channel": channel["id"], "title": channel["title"]})
    session.commit()
    return _back(request, "ligado")


@router.patch("/youtube/{channel_id}")
def youtube_update(channel_id: str, body: YouTubeAccountUpdate, request: Request):
    accounts = youtube_accounts(request)
    if not accounts.set_language(channel_id, body.language):
        raise HTTPException(404, "Canal não ligado")
    return next(a for a in accounts.list() if a["channel_id"] == channel_id)


@router.delete("/youtube/{channel_id}", status_code=204)
async def youtube_disconnect(channel_id: str, request: Request, session: Session = Depends(get_session),
                             user: str = CurrentUser):
    secret = youtube_accounts(request).delete(channel_id)
    if secret is None:
        raise HTTPException(404, "Canal não ligado")
    if request.app.state.youtube_oauth is not None:
        await request.app.state.youtube_oauth.revoke(secret["refresh_token"])
    audit(session, user, "integration.youtube.disconnected", details={"channel": channel_id})
    session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- TikTok (drafts in the TikTok inbox)
TIKTOK_STATE_KEY = "tiktok:oauth_state"


def tiktok_accounts(request: Request) -> TikTokAccounts:
    return TikTokAccounts(request.app.state.session_factory, request.app.state.vault, request.app.state.tiktok_oauth)


@router.get("/tiktok")
def tiktok_status(request: Request):
    oauth = request.app.state.tiktok_oauth
    return {"available": oauth is not None, "redirect_uri": oauth.redirect_uri if oauth else None,
            "accounts": tiktok_accounts(request).list()}


@router.post("/tiktok/connect")
def tiktok_connect(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    oauth = request.app.state.tiktok_oauth
    if oauth is None:
        raise HTTPException(409, "Configura primeiro TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET no .env")
    state = secrets.token_urlsafe(24)
    value = {"state": state, "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=STATE_MINUTES)).isoformat()}
    row = session.get(SystemConfiguration, TIKTOK_STATE_KEY)
    if row:
        row.value = value
    else:
        session.add(SystemConfiguration(key=TIKTOK_STATE_KEY, value=value))
    audit(session, user, "integration.tiktok.connect_started")
    session.commit()
    return {"url": oauth.auth_url(state)}


@router.get("/tiktok/callback")
async def tiktok_callback(request: Request, state: str = "", code: str | None = None, error: str | None = None,
                          error_description: str | None = None, session: Session = Depends(get_session),
                          user: str = CurrentUser):
    oauth = request.app.state.tiktok_oauth
    row = session.get(SystemConfiguration, TIKTOK_STATE_KEY)
    expected = row.value if row else None
    if row:  # used once, whatever happens
        session.delete(row)
        session.commit()
    if error:
        return _back(request, "erro", "Autorização recusada no TikTok" if error == "access_denied"
                     else (error_description or error), platform="tiktok")
    if (oauth is None or not code or not expected or not hmac.compare_digest(state, expected["state"])
            or datetime.fromisoformat(expected["expires_at"]) <= datetime.now(timezone.utc)):
        return _back(request, "erro", "Pedido de ligação inválido ou expirado: tenta outra vez", platform="tiktok")
    try:
        tokens, account = await oauth.connect(code)
        tiktok_accounts(request).save(account, tokens)
    except (PlatformError, ValueError) as exc:
        return _back(request, "erro", str(exc), platform="tiktok")
    audit(session, user, "integration.tiktok.connected", details={"title": account["title"]})
    session.commit()
    return _back(request, "ligado", platform="tiktok")


@router.patch("/tiktok/{open_id}")
def tiktok_update(open_id: str, body: YouTubeAccountUpdate, request: Request):
    accounts = tiktok_accounts(request)
    if not accounts.set_language(open_id, body.language):
        raise HTTPException(404, "Conta não ligada")
    return next(a for a in accounts.list() if a["channel_id"] == open_id)


@router.delete("/tiktok/{open_id}", status_code=204)
async def tiktok_disconnect(open_id: str, request: Request, session: Session = Depends(get_session),
                            user: str = CurrentUser):
    secret = tiktok_accounts(request).delete(open_id)
    if secret is None:
        raise HTTPException(404, "Conta não ligada")
    if request.app.state.tiktok_oauth is not None:
        await request.app.state.tiktok_oauth.revoke(secret["access_token"])
    audit(session, user, "integration.tiktok.disconnected")
    session.commit()
    return Response(status_code=204)
