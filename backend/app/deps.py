from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AuditLog


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def audit(
    session: Session,
    actor: str,
    action: str,
    entity_type: str | None = None,
    entity_id: object | None = None,
    details: dict | None = None,
) -> None:
    session.add(
        AuditLog(
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            details=details,
        )
    )
