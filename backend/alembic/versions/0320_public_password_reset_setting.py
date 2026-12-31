# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Materialize the public password-reset request switch.

``general.allow_public_password_reset_request`` keeps the anonymous "Forgot
your password?" entry point dormant until an administrator enables it, so
existing installations receive the disabled default without a settings write.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0320_public_password_reset_setting"
down_revision = "0319_ui_user_password_resets"
branch_labels = None
depends_on = None


_SETTINGS = sa.table("app_settings", sa.column("key", sa.String()), sa.column("payload", sa.JSON()))
_FEATURE = "allow_public_password_reset_request"


def _update_feature_default(*, upgrading: bool) -> None:
    bind = op.get_bind()
    row = bind.execute(sa.select(_SETTINGS.c.payload).where(_SETTINGS.c.key == "default")).first()
    if row is None:
        return
    payload = row.payload
    if not isinstance(payload, dict) or not isinstance(payload.get("general"), dict):
        raise ValueError("app_settings[default].payload.general must contain a JSON object")
    general = dict(payload["general"])
    if upgrading:
        general.setdefault(_FEATURE, False)
    else:
        general.pop(_FEATURE, None)
    bind.execute(
        _SETTINGS.update().where(_SETTINGS.c.key == "default").values(payload={**payload, "general": general})
    )


def upgrade() -> None:
    _update_feature_default(upgrading=True)


def downgrade() -> None:
    _update_feature_default(upgrading=False)