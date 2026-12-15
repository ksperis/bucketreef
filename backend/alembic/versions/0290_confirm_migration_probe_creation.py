# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Record whether a migration probe bucket was confirmed created."""

from alembic import op
import sqlalchemy as sa

revision = "0290_confirm_migration_probe_creation"
down_revision = "0289_derive_precheck_diagnostic_counts"
branch_labels = None
depends_on = None

_items = sa.table(
    "bucket_migration_items",
    sa.column("id", sa.Integer()),
    sa.column("preparation_effects", sa.JSON(none_as_null=True)),
)


def _pending_effects():
    return sa.select(_items.c.id, _items.c.preparation_effects).where(
        _items.c.preparation_effects.is_not(None),
    )


def upgrade() -> None:
    bind = op.get_bind()
    for item_id, effects in bind.execute(_pending_effects()):
        probe = effects.get("probe_bucket")
        if probe is None or "creation_confirmed" in probe:
            continue
        updated = {**effects, "probe_bucket": {**probe, "creation_confirmed": False}}
        bind.execute(_items.update().where(_items.c.id == item_id).values(preparation_effects=updated))


def downgrade() -> None:
    for _item_id, effects in op.get_bind().execute(_pending_effects()):
        probe = effects.get("probe_bucket")
        if probe is not None and probe.get("creation_confirmed") is not True:
            raise RuntimeError("Resolve unconfirmed migration probe buckets before downgrading.")
