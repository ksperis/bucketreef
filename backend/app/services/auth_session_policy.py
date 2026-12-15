# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read-only validity checks shared by authentication and delegated sessions."""

from datetime import datetime

from app.db import AuthSession, User


def auth_session_is_active(session: AuthSession, now: datetime) -> bool:
    return (
        session.revoked_at is None
        and session.idle_expires_at > now
        and session.absolute_expires_at > now
    )


def auth_session_has_current_user(session: AuthSession, user: User | None) -> bool:
    return bool(
        user is not None
        and user.id == session.user_id
        and user.is_active
        and user.auth_version == session.auth_version
    )
