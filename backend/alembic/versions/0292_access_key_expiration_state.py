# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Require a canonical expiration state for Manager access-key metadata."""

from alembic import op
import sqlalchemy as sa

revision = "0292_access_key_expiration_state"
down_revision = "0291_remove_precheck_report_state"
branch_labels = None
depends_on = None

_TABLE = "manager_access_key_metadata"
_CONSTRAINT = "ck_manager_access_key_metadata_expiration_state"
_CHECK = (
    "(expires_at IS NULL AND expiration_state IS NULL) OR "
    "(expires_at IS NOT NULL AND expiration_state IS NOT NULL AND "
    "expiration_state IN ('scheduled', 'retrying', 'enforced', 'blocked'))"
)


def upgrade() -> None:
    metadata = sa.table(
        _TABLE,
        sa.column("expires_at", sa.DateTime()),
        sa.column("expiration_state", sa.String()),
        sa.column("expiration_enforced_at", sa.DateTime()),
        sa.column("expiration_last_attempt_at", sa.DateTime()),
        sa.column("expiration_last_error", sa.Text()),
    )
    bind = op.get_bind()
    bind.execute(
        metadata.update()
        .where(metadata.c.expires_at.is_not(None), metadata.c.expiration_state.is_(None))
        .values(expiration_state="scheduled")
    )
    bind.execute(
        metadata.update()
        .where(metadata.c.expires_at.is_(None))
        .values(
            expiration_state=None,
            expiration_enforced_at=None,
            expiration_last_attempt_at=None,
            expiration_last_error=None,
        )
    )
    with op.batch_alter_table(_TABLE) as batch:
        batch.create_check_constraint(_CONSTRAINT, _CHECK)


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_constraint(_CONSTRAINT, type_="check")
