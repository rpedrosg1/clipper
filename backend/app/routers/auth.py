from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.schemas import LoginIn
from app.security import COOKIE_NAME, CurrentUser, create_token

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, session: Session = Depends(get_session)):
    state = request.app.state
    ip = request.client.host if request.client else "unknown"
    if state.login_limiter.blocked(ip):
        raise HTTPException(429, "Demasiadas tentativas. Tenta novamente dentro de um minuto.")
    if not state.authenticator.verify(body.username, body.password):
        state.login_limiter.fail(ip)
        audit(session, "anonymous", "auth.login_failed", details={"ip": ip})
        session.commit()
        raise HTTPException(401, "Credenciais inválidas")
    state.login_limiter.clear(ip)
    audit(session, body.username, "auth.login", details={"ip": ip})
    session.commit()
    settings = state.settings
    response.set_cookie(
        COOKIE_NAME,
        create_token(settings, body.username),
        max_age=settings.session_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"username": body.username}


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/me")
def me(user: str = CurrentUser):
    return {"username": user}
