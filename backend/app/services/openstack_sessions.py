# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Local secret erasure for OpenStack session revocation and expiration."""
from datetime import datetime

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from app.core.db_transactions import run_replayable_db_unit
from app.db.openstack import OpenStackConnection, OpenStackSession, OpenStackProjectCredential


def _erase_session_secrets(
    db: Session,
    condition: ColumnElement[bool],
    *,
    additional_credentials: ColumnElement[bool] | None = None,
    lock: bool = False,
) -> None:
    if lock:
        session_ids = list(db.scalars(
            select(OpenStackSession.id).where(condition).with_for_update()
        ))
        if not session_ids and additional_credentials is None:
            return
        condition = OpenStackSession.id.in_(session_ids)
    sessions = select(OpenStackSession.id).where(condition)
    credentials = OpenStackProjectCredential.session_id.in_(sessions)
    if additional_credentials is not None:
        credentials = or_(credentials, additional_credentials)
    db.execute(delete(OpenStackProjectCredential).where(credentials))
    db.execute(update(OpenStackSession).where(condition).values(token=None))


def erase_openstack_sessions(db: Session, auth_session_ids: list[str]) -> None:
    if auth_session_ids:
        _erase_session_secrets(db, OpenStackSession.auth_session_id.in_(auth_session_ids))


def erase_openstack_connection_sessions(
    db: Session, connection_id: str, auth_id: str | None = None,
) -> None:
    condition = OpenStackSession.connection_id == connection_id
    if auth_id is not None:
        condition = condition & (OpenStackSession.auth_session_id == auth_id)
    _erase_session_secrets(db, condition, lock=True)


def erase_expired_openstack_session(db: Session, session_id: str, now: datetime) -> None:
    _erase_session_secrets(
        db,
        (OpenStackSession.id == session_id)
        & (OpenStackSession.expires_at <= now)
        & OpenStackSession.token.is_not(None),
        lock=True,
    )


def erase_expired_openstack_project_credential(db: Session, credential_id: str, now: datetime) -> None:
    db.execute(delete(OpenStackProjectCredential).where(
        OpenStackProjectCredential.id == credential_id,
        OpenStackProjectCredential.expires_at <= now,
    ))


def erase_expired_openstack_secrets(db: Session, now: datetime) -> None:
    _erase_session_secrets(
        db, OpenStackSession.expires_at <= now,
        additional_credentials=OpenStackProjectCredential.expires_at <= now,
    )


def cleanup_expired_openstack_secrets_for_auth_session(
    db: Session, user_id: int, auth_id: str, now: datetime,
) -> None:
    """Erase expired delegated secrets on catalogue access without touching other UI sessions."""
    scope = and_(
        OpenStackSession.auth_session_id == auth_id,
        OpenStackSession.connection.has(OpenStackConnection.user_id == user_id),
    )
    expired_session = OpenStackSession.expires_at <= now
    expired_credential = OpenStackProjectCredential.expires_at <= now
    stale = db.scalar(
        select(OpenStackSession.id)
        .outerjoin(OpenStackProjectCredential)
        .where(
            scope,
            or_(
                and_(expired_session, or_(
                    OpenStackSession.token.is_not(None),
                    OpenStackProjectCredential.id.is_not(None),
                )),
                expired_credential,
            ),
        )
        .limit(1)
    )
    if stale is None:
        return

    def persist(write_db: Session) -> None:
        _erase_session_secrets(
            write_db,
            and_(scope, expired_session),
            additional_credentials=and_(
                OpenStackProjectCredential.session_id.in_(select(OpenStackSession.id).where(scope)),
                expired_credential,
            ),
            lock=True,
        )

    run_replayable_db_unit(db, persist)
