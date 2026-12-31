# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Require an owner on private connection tag definitions.

User deletion used to release the owner of a deleted user's private
connection tag definitions instead of deleting them. Two owners of the
same private label then collided on the ownerless-label unique index
when the second owner was deleted, and the released definition became
a silently shared global tag. This revision deletes the verified
ownerless orphans left behind by that path, refuses to upgrade while an
ownerless private definition still carries a connection link (an
operator decision), and adds the constraint that keeps private
connection definitions owner-scoped.

Revision ID: 0313_private_connection_tag_owner
Revises: 0312_bucket_usage_stats_64bit_volumes
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa

from app.db.tag_definition import (
    PRIVATE_CONNECTION_OWNER_CONSTRAINT_NAME,
    PRIVATE_CONNECTION_OWNER_REQUIRED_SQL,
)


revision = "0313_private_connection_tag_owner"
down_revision = "0312_bucket_usage_stats_64bit_volumes"
branch_labels = None
depends_on = None

_TABLE = "tag_definitions"
_DOMAIN = "private_connection_user"


def upgrade() -> None:
    bind = op.get_bind()
    linked = bind.execute(
        sa.text(
            "SELECT td.id, td.label, count(link.id) AS link_count "
            "FROM tag_definitions td "
            "LEFT JOIN s3_connection_tags link ON link.tag_definition_id = td.id "
            "WHERE td.domain_kind = :domain AND td.owner_user_id IS NULL "
            "GROUP BY td.id, td.label "
            "HAVING count(link.id) > 0 "
            "ORDER BY td.id"
        ),
        {"domain": _DOMAIN},
    ).all()
    if linked:
        details = ", ".join(
            f"id={row.id} label={row.label!r} links={row.link_count}" for row in linked
        )
        raise RuntimeError(
            "Migration blocked: ownerless private connection tag definitions still "
            f"carry connection links; resolve them before upgrading: {details}"
        )
    # Verified orphans only: ownerless definitions without any connection
    # link. Anything else already blocked the upgrade above.
    bind.execute(
        sa.text(
            "DELETE FROM tag_definitions "
            "WHERE domain_kind = :domain AND owner_user_id IS NULL "
            "AND id NOT IN (SELECT tag_definition_id FROM s3_connection_tags)"
        ),
        {"domain": _DOMAIN},
    )
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.create_check_constraint(
            PRIVATE_CONNECTION_OWNER_CONSTRAINT_NAME,
            PRIVATE_CONNECTION_OWNER_REQUIRED_SQL,
        )


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.drop_constraint(
            PRIVATE_CONNECTION_OWNER_CONSTRAINT_NAME,
            type_="check",
        )
