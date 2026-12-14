# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Remove Manager private provisioning and migrate independent connections.

This is strictly a local schema/data migration. Managed identity and key
records for native grants, credentials, pending operations and RGW resources
are preserved. Direct and group Browser grants are unchanged.
"""

from alembic import op
import sqlalchemy as sa

revision = "0286_remove_manager_private_provisioning"
down_revision = "0285_usage_scan_mode"
branch_labels = None
depends_on = None

_PERMISSION = "can_provision_managed_private_connections"
_OVERRIDE = "allow_managed_private_connection_provisioning"
_POLICY = "managed_private_connection_provisioning"
_MANAGER_COLUMNS = (
    "can_access_storage_ops",
    "can_create_manual_private_connections",
    "allow_multisite_endpoint_switching",
    "can_access_manager_bucket_compare",
    "can_access_manager_bucket_integrity_check",
    "can_access_manager_bucket_migration",
    "can_access_manager_feature_rules",
    "can_access_manager_bucket_purge",
)


def _manager_check(columns):
    return "role != 'ui_none' OR (" + " AND ".join(
        f"{column} IS FALSE" for column in columns
    ) + ")"


def _update_policy(*, restore: bool) -> None:
    settings = sa.table("app_settings", sa.column("key", sa.String()), sa.column("payload", sa.JSON()))
    bind = op.get_bind()
    row = bind.execute(sa.select(settings.c.payload).where(settings.c.key == "default")).first()
    if row is None:
        return
    payload = dict(row.payload)
    manager = dict(payload.get("manager", {}))
    policies = dict(manager.get("feature_policies", {}))
    if restore:
        policies[_POLICY] = "disabled"
    else:
        policies.pop(_POLICY, None)
    manager["feature_policies"] = policies
    payload["manager"] = manager
    bind.execute(settings.update().where(settings.c.key == "default").values(payload=payload))


def _native_personal_grant(managed):
    memberships = sa.table("user_ui_groups", sa.column("user_id"), sa.column("group_id"))
    groups = sa.table("ui_groups", sa.column("id"), sa.column("system_key"))

    def has_grant(kind, resource_column, mode):
        direct = sa.table(f"user_s3_{kind}s", sa.column("user_id"),
                          sa.column(resource_column), sa.column("browser_mode"))
        inherited = sa.table(f"ui_group_s3_{kind}s", sa.column("group_id"),
                             sa.column(resource_column), sa.column("browser_mode"))
        return sa.or_(
            sa.exists(sa.select(1).select_from(direct).where(
                direct.c.user_id == managed.c.owner_user_id,
                direct.c[resource_column] == managed.c.source_context_id,
                direct.c.browser_mode == mode,
            )),
            sa.exists(sa.select(1).select_from(inherited.join(groups, groups.c.id == inherited.c.group_id)).where(
                inherited.c[resource_column] == managed.c.source_context_id,
                inherited.c.browser_mode == mode,
                sa.or_(groups.c.system_key == "all_users", sa.exists(
                    sa.select(1).select_from(memberships).where(
                        memberships.c.group_id == inherited.c.group_id,
                        memberships.c.user_id == managed.c.owner_user_id,
                    ).correlate(managed, inherited)
                )),
            ).correlate(managed)),
        )

    return sa.or_(
        sa.and_(managed.c.source_context_type == "account", has_grant("account", "account_id", "personal_iam")),
        sa.and_(managed.c.source_context_type == "s3_user", has_grant("user", "s3_user_id", "personal_key")),
    )


def _convert_independent_connections(managed, connections) -> None:
    """Transfer healthy former self-service connections to their owner.

    A persisted native grant (including an inherited or suspended grant) or an
    unfinished lifecycle operation retains managed ownership. Never copy a key
    or create an association. The existing connection becomes a regular private
    connection and its remote resources become the owner's responsibility.
    """
    rotations = sa.table("key_rotation_intents", sa.column("key_type"), sa.column("target_id"))
    dependents = managed.alias("dependent_access")
    candidates = sa.select(managed.c.id, connections.c.id.label("connection_id")).select_from(
        managed.join(connections, connections.c.id == managed.c.s3_connection_id)
    ).where(
        managed.c.source_context_type.in_(("account", "s3_user", "connection")),
        managed.c.state == "active", managed.c.key_state.is_(None),
        managed.c.created_access_key.is_(True),
        managed.c.owner_user_id == connections.c.created_by_user_id,
        managed.c.access_key_id == connections.c.access_key_id,
        managed.c.access_key_id != "", connections.c.secret_access_key != "",
        connections.c.server_managed.is_(True), connections.c.is_shared.is_(False),
        connections.c.is_active.is_(True), connections.c.remediation_required.is_(False),
        sa.or_(connections.c.access_manager.is_(True),
               sa.and_(connections.c.access_browser.is_(True), sa.or_(
                   managed.c.browser_self_service.is_(True),
                   # Connection-sourced Browser-only provisioning never set this marker.
                   managed.c.source_context_type == "connection",
               ))),
        ~_native_personal_grant(managed),
        ~sa.exists(sa.select(1).select_from(rotations).where(
            rotations.c.key_type == "managed_private_access", rotations.c.target_id == managed.c.id,
        )),
        ~sa.exists(sa.select(1).select_from(dependents).where(
            dependents.c.source_context_type == "connection",
            dependents.c.source_context_id == connections.c.id,
        )),
    )
    bind = op.get_bind()
    # Convert leaves first. Once their managed records are gone, their former
    # sources can also qualify. Retained dependents and cycles stay protected.
    while rows := bind.execute(candidates).all():
        for row in rows:
            bind.execute(connections.update().where(connections.c.id == row.connection_id).values(server_managed=False))
            bind.execute(managed.delete().where(managed.c.id == row.id))


def _migrate_native_favorites(managed, connections) -> None:
    """Move favorites only for retained, explicitly granted native identities."""
    favorites = sa.table("browser_favorites", sa.column("user_id", sa.Integer()), sa.column("context", sa.String()))
    bind = op.get_bind()
    rows = bind.execute(sa.select(
        managed.c.owner_user_id, managed.c.source_context_type,
        managed.c.source_context_id, managed.c.s3_connection_id,
    ).select_from(managed.join(connections, connections.c.id == managed.c.s3_connection_id)).where(
        managed.c.browser_self_service.is_(True),
        managed.c.owner_user_id == connections.c.created_by_user_id,
        _native_personal_grant(managed),
    ))
    for owner_id, kind, source_id, conn_id in rows.all():
        native_context = str(source_id) if kind == "account" else f"s3u-{source_id}"
        bind.execute(favorites.update().where(
            favorites.c.user_id == owner_id, favorites.c.context == f"conn-{conn_id}",
        ).values(context=native_context))


def upgrade() -> None:
    managed = sa.table(
        "managed_private_accesses",
        sa.column("id", sa.Integer()), sa.column("owner_user_id", sa.Integer()),
        sa.column("source_context_type", sa.String()),
        sa.column("source_context_id", sa.Integer()), sa.column("state", sa.String()),
        sa.column("key_state", sa.String()), sa.column("access_key_id", sa.String()),
        sa.column("created_access_key", sa.Boolean()),
        sa.column("browser_self_service", sa.Boolean()),
        sa.column("s3_connection_id", sa.Integer()),
    )
    connections = sa.table(
        "s3_connections", sa.column("id", sa.Integer()),
        sa.column("access_browser", sa.Boolean()), sa.column("access_manager", sa.Boolean()),
        sa.column("created_by_user_id", sa.Integer()), sa.column("access_key_id", sa.String()),
        sa.column("secret_access_key", sa.String()), sa.column("server_managed", sa.Boolean()),
        sa.column("is_shared", sa.Boolean()), sa.column("is_active", sa.Boolean()),
        sa.column("remediation_required", sa.Boolean()),
    )
    _convert_independent_connections(managed, connections)
    _migrate_native_favorites(managed, connections)
    # Native records remain managed by the resource's Browser lifecycle.
    # Retained connection-sourced records keep their existing workspace flags.
    # No key retirement intent or new Browser association is created.
    op.execute(connections.update().where(connections.c.id.in_(
        sa.select(managed.c.s3_connection_id).where(
            managed.c.source_context_type.in_(("account", "s3_user")),
            managed.c.s3_connection_id.is_not(None),
        )
    )).values(access_browser=False, access_manager=False))
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_manager_access_role", type_="check")
        batch.drop_column(_PERMISSION)
        batch.create_check_constraint("ck_users_manager_access_role", _manager_check(_MANAGER_COLUMNS))
    op.drop_column("ui_groups", _PERMISSION)
    op.drop_column("s3_users", _OVERRIDE)
    op.drop_column("managed_private_accesses", "browser_self_service")
    _update_policy(restore=False)


def downgrade() -> None:
    # Former grants cannot be reconstructed safely. Restore disabled defaults.
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_manager_access_role", type_="check")
        batch.add_column(sa.Column(_PERMISSION, sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.create_check_constraint("ck_users_manager_access_role", _manager_check((*_MANAGER_COLUMNS, _PERMISSION)))
    op.add_column("ui_groups", sa.Column(_PERMISSION, sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("s3_users", sa.Column(_OVERRIDE, sa.Boolean(), nullable=True))
    op.add_column("managed_private_accesses", sa.Column("browser_self_service", sa.Boolean(), nullable=False, server_default=sa.false()))
    _update_policy(restore=True)
