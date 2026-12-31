# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Store the exact latency cumulative of health status segments.

Status segments used to rebuild their running total from the already rounded
average, so a long segment accumulated rounding error (the series 1, 1, 2, 2, 2
reported 1 ms instead of 2 ms). The new column stores the exact sum of the
segment latency samples so the average is rounded once from the precise total.
Segments whose raw samples were partly purged keep NULL, marking their exact
total unknowable instead of inventing one.

Revision ID: 0318_healthcheck_segment_latency_total
Revises: 0317_portal_public_links_storage_space_anchor
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa


revision = "0318_healthcheck_segment_latency_total"
down_revision = "0317_portal_public_links_storage_space_anchor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("endpoint_health_status_segments") as batch_op:
        batch_op.add_column(sa.Column("latency_total_ms", sa.BigInteger(), nullable=True))
    # Backfill the exact cumulative for segments whose raw latency samples are
    # still fully retained: the raw count must equal the stored sample count.
    # The service counts a latency sample only for a check carrying the same
    # status as the segment, never for a down probe, so the same-status and
    # non-down conditions reproduce that rule: a boundary probe that closed the
    # segment belongs to the next segment, and a down segment stays empty even
    # when its failed probes measured a duration. Partly purged segments keep
    # NULL so the service treats them as incomplete instead of trusting an
    # invented sum.
    op.execute(
        """
        UPDATE endpoint_health_status_segments
        SET latency_total_ms = (
            SELECT COALESCE(SUM(ec.latency_ms), 0)
            FROM endpoint_health_checks ec
            WHERE ec.storage_endpoint_id = endpoint_health_status_segments.storage_endpoint_id
              AND ec.check_mode = endpoint_health_status_segments.check_mode
              AND ec.status = endpoint_health_status_segments.status
              AND ec.status <> 'down'
              AND ec.checked_at >= endpoint_health_status_segments.started_at
              AND (endpoint_health_status_segments.ended_at IS NULL
                   OR ec.checked_at <= endpoint_health_status_segments.ended_at)
              AND ec.latency_ms IS NOT NULL
        )
        WHERE latency_sample_count = (
            SELECT COUNT(*)
            FROM endpoint_health_checks ec
            WHERE ec.storage_endpoint_id = endpoint_health_status_segments.storage_endpoint_id
              AND ec.check_mode = endpoint_health_status_segments.check_mode
              AND ec.status = endpoint_health_status_segments.status
              AND ec.status <> 'down'
              AND ec.checked_at >= endpoint_health_status_segments.started_at
              AND (endpoint_health_status_segments.ended_at IS NULL
                   OR ec.checked_at <= endpoint_health_status_segments.ended_at)
              AND ec.latency_ms IS NOT NULL
        )
        """
    )
    # Recompute the stored average from the exact cumulative with the same
    # rounding as the service, so a backfilled segment reflects the precise mean
    # rather than the historically rounded one.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, latency_total_ms, latency_sample_count "
            "FROM endpoint_health_status_segments "
            "WHERE latency_total_ms IS NOT NULL"
        )
    ).mappings().all()
    updates = [
        {
            "segment_id": int(row["id"]),
            "avg_latency_ms": (
                int(round(int(row["latency_total_ms"]) / int(row["latency_sample_count"])))
                if int(row["latency_sample_count"]) > 0
                else None
            ),
        }
        for row in rows
    ]
    if updates:
        bind.execute(
            sa.text(
                "UPDATE endpoint_health_status_segments "
                "SET avg_latency_ms = :avg_latency_ms WHERE id = :segment_id"
            ),
            updates,
        )


def downgrade() -> None:
    with op.batch_alter_table("endpoint_health_status_segments") as batch_op:
        batch_op.drop_column("latency_total_ms")