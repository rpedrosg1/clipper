"""Connecting integrations that need the user's own authorization.

Twitch chat: Device Code Flow. The device_code never leaves the server (kept encrypted until used);
the dashboard only shows the user_code and the twitch.tv/activate link, then polls.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import SystemConfiguration
from app.platforms.base import PlatformError, PlatformUnavailable
from app.platforms.twitch_user import TwitchUserTokenStore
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
