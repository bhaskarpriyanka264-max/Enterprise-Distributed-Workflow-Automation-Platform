from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models import Event


def record_event(db: Session, event_type: str, message: str, metadata: dict[str, Any] | None = None) -> Event:
    event = Event(event_type=event_type, message=message, metadata_json=metadata or {})
    db.add(event)
    return event
