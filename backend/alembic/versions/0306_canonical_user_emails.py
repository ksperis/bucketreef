# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Canonicalize UI user emails so identity uniqueness no longer depends on casing."""

from alembic import op
import sqlalchemy as sa

revision = "0306_canonical_user_emails"
down_revision = "0305_app_settings_revision"
branch_labels = None
depends_on = None

_USERS = sa.table(
    "users",
    sa.column("id", sa.Integer()),
    sa.column("email", sa.String()),
)


def _canonical_email(value: str) -> str:
    # Normalize in Python so both dialects share one rule: SQLite lower() is
    # ASCII-only and PostgreSQL lower() follows the database locale, while
    # Python lowercases Unicode consistently for every stored identity.
    return str(value or "").strip().lower()


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.select(_USERS.c.id, _USERS.c.email).order_by(_USERS.c.id)).all()
    # Inventory canonical collisions before rewriting anything: identities
    # differing only by case or surrounding whitespace must be resolved
    # explicitly and are never merged automatically.
    identities: dict[str, list[int]] = {}
    for user_id, email in rows:
        identities.setdefault(_canonical_email(email), []).append(int(user_id))
    collisions = {
        canonical: user_ids
        for canonical, user_ids in identities.items()
        if len(user_ids) > 1
    }
    if collisions:
        details = "; ".join(
            f"{canonical} (user ids {', '.join(str(user_id) for user_id in user_ids)})"
            for canonical, user_ids in sorted(collisions.items())
        )
        raise RuntimeError(
            "UI user emails collide once canonicalized; resolve each identity "
            f"explicitly before upgrading: {details}"
        )
    for user_id, email in rows:
        canonical = _canonical_email(email)
        if canonical != email:
            bind.execute(_USERS.update().where(_USERS.c.id == user_id).values(email=canonical))


def downgrade() -> None:
    # Canonicalization is a one-way normalization of stored identities: the
    # original casing is not recoverable, so the downgrade only moves the
    # schema version back and keeps the canonical values.
    pass
