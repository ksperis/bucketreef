# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Persist Portal quota change targets in bytes."""

import math

from alembic import op
import sqlalchemy as sa

revision = "0280_portal_quota_request_bytes"
down_revision = "0279_openstack_catalog_checks"
branch_labels = None
depends_on = None

UNIT_BYTES = {"MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}


def upgrade() -> None:
    requests = sa.table(
        "portal_admin_requests",
        sa.column("id", sa.Integer()),
        sa.column("request_type", sa.String()),
        sa.column("payload", sa.JSON()),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(requests.c.id, requests.c.payload).where(
            requests.c.request_type == "account_quota_change"
        )
    ).all()
    for request_id, payload in rows:
        try:
            value = payload["target_quota_value"]
            unit = payload["target_quota_unit"]
            if type(value) not in (int, float) or value <= 0 or not math.isfinite(value):
                raise ValueError("Invalid quota size")
            # Match the conversion performed by previous releases, including truncation.
            target_bytes = int(float(value) * UNIT_BYTES[unit])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(f"Invalid quota target in Portal request {request_id}") from exc
        updated = dict(payload)
        del updated["target_quota_value"]
        updated["target_quota_bytes"] = target_bytes
        bind.execute(requests.update().where(requests.c.id == request_id).values(payload=updated))


def downgrade() -> None:
    raise RuntimeError("Restore a pre-migration backup. The original quota values cannot always be reconstructed.")
