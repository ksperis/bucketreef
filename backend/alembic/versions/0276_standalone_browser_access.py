# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Migrate standalone Browser access to explicit workspace grants."""

from alembic import op
import sqlalchemy as sa

revision = "0276_standalone_browser_access"
down_revision = "0275_rgw_resource_descriptions"
branch_labels = None
depends_on = None

ACCOUNT_LINKS = ("user_s3_accounts", "ui_group_s3_accounts")
USER_LINKS = ("user_s3_users", "ui_group_s3_users")
CONNECTION_LINKS = ("user_s3_connections", "ui_group_s3_connections")
NATIVE_SOURCES = ("account", "s3_user")


def _column(name, type_=sa.Integer):
    return sa.column(name, type_)


def _migrate_portal(bind):
    settings = sa.table("app_settings", _column("key", sa.String), _column("payload", sa.JSON))
    payload = bind.scalar(sa.select(settings.c.payload).where(settings.c.key == "default"))
    policy = (payload or {}).get("portal", {}).get("feature_policies", {}).get("browser_access", "default_on")
    if policy not in {"disabled", "targeted", "default_on"}:
        raise ValueError(f"Unknown legacy Portal Browser policy: {policy!r}")

    accounts = sa.table("s3_accounts", _column("id"), _column("portal_settings_override", sa.JSON))
    enabled = []
    for account_id, value in bind.execute(sa.select(accounts.c.id, accounts.c.portal_settings_override)).all():
        override = dict(value or {})
        browser_override = override.pop("browser_access_enabled", None)
        if browser_override is not None and type(browser_override) is not bool:
            raise ValueError(f"Invalid Portal Browser override for account {account_id}")
        if policy != "disabled" and (policy == "default_on" if browser_override is None else browser_override):
            enabled.append(account_id)
        if "browser_access_enabled" in (value or {}):
            bind.execute(accounts.update().where(accounts.c.id == account_id).values(portal_settings_override=override or None))

    for table in ACCOUNT_LINKS:
        links = sa.table(table, _column("account_id"), _column("portal_role", sa.String), _column("browser_mode", sa.String))
        for offset in range(0, len(enabled), 500):
            bind.execute(links.update().where(
                links.c.account_id.in_(enabled[offset:offset + 500]), links.c.portal_role.is_not(None),
            ).values(browser_mode="portal"))

    if payload is not None:
        policies = payload.get("portal", {}).get("feature_policies", {})
        policies.pop("browser_access", None)
        payload.setdefault("general", {})["allow_shared_identity_access"] = False
        bind.execute(settings.update().where(settings.c.key == "default").values(payload=payload))

    requests = sa.table(
        "portal_admin_requests", _column("id"), _column("request_type", sa.String),
        _column("status", sa.String), _column("payload", sa.JSON),
        _column("error_message", sa.Text), _column("updated_at", sa.DateTime(timezone=True)),
    )
    pending = bind.execute(sa.select(requests.c.id, requests.c.payload).where(
        requests.c.request_type == "portal_setting_change",
        requests.c.status.in_(("pending", "processing")),
    )).all()
    for request_id, request in pending:
        if request.get("setting") == "browser_access_enabled":
            bind.execute(requests.update().where(requests.c.id == request_id).values(
                status="failed", updated_at=sa.func.now(),
                error_message="Portal Browser access is now managed through Browser workspace grants.",
            ))


def _migrate_managed_access(bind):
    managed = sa.table(
        "managed_private_accesses",
        _column("id"), _column("owner_user_id"), _column("source_context_id"),
        _column("source_context_type", sa.String), _column("s3_connection_id"),
        _column("state", sa.String), _column("browser_self_service", sa.Boolean),
    )
    connections = sa.table(
        "s3_connections", _column("id"), _column("created_by_user_id"), _column("is_shared", sa.Boolean),
        _column("access_browser", sa.Boolean), _column("is_active", sa.Boolean),
        _column("remediation_required", sa.Boolean), _column("expires_at", sa.DateTime(timezone=True)),
    )
    identity = (managed.c.owner_user_id, managed.c.source_context_type, managed.c.source_context_id)
    duplicates = bind.execute(
        sa.select(*identity).where(managed.c.source_context_type.in_(NATIVE_SOURCES), managed.c.state == "active")
        .group_by(*identity).having(sa.func.count() > 1)
    ).first()
    if duplicates:
        raise RuntimeError(f"Duplicate managed native identity for user, resource kind and ID: {tuple(duplicates)}")

    source = managed.join(connections, connections.c.id == managed.c.s3_connection_id)
    eligible = sa.select(managed.c.id).select_from(source).where(
        managed.c.source_context_type.in_(NATIVE_SOURCES),
        managed.c.state == "active",
        connections.c.created_by_user_id == managed.c.owner_user_id,
        connections.c.is_shared.is_(False),
        connections.c.access_browser.is_(True),
        connections.c.is_active.is_(True),
        connections.c.remediation_required.is_(False),
        sa.or_(connections.c.expires_at.is_(None), connections.c.expires_at > sa.func.now()),
    )
    bind.execute(managed.update().where(managed.c.id.in_(eligible)).values(browser_self_service=True))
    favorites = sa.table("browser_favorites", _column("user_id"), _column("context", sa.String))
    for owner_id, kind, source_id, conn_id in bind.execute(sa.select(
        managed.c.owner_user_id, managed.c.source_context_type, managed.c.source_context_id, managed.c.s3_connection_id,
    ).where(managed.c.browser_self_service.is_(True))).all():
        native_context = str(source_id) if kind == "account" else f"s3u-{source_id}"
        bind.execute(favorites.update().where(
            favorites.c.user_id == owner_id, favorites.c.context == f"conn-{conn_id}",
        ).values(context=native_context))


def upgrade():
    for table in ACCOUNT_LINKS:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("browser_mode", sa.String(), nullable=True))
            batch.drop_constraint(f"ck_{table}_has_role", type_="check")
            batch.create_check_constraint(
                f"ck_{table}_has_role", "manager_role IS NOT NULL OR portal_role IS NOT NULL OR browser_mode IS NOT NULL",
            )
            batch.create_check_constraint(f"ck_{table}_browser_mode", "browser_mode IN ('portal', 'personal_iam', 'account_root')")
    for table in USER_LINKS:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("manager_access", sa.Boolean(), nullable=False, server_default=sa.true()))
            batch.add_column(sa.Column("browser_mode", sa.String(), nullable=True))
            batch.create_check_constraint(f"ck_{table}_has_access", "manager_access OR browser_mode IS NOT NULL")
            batch.create_check_constraint(f"ck_{table}_browser_mode", "browser_mode IN ('personal_key', 'shared_key')")
            batch.create_check_constraint(f"ck_{table}_manager_browser_role", "NOT allow_manager_browser_data_access OR manager_access")
    for table in CONNECTION_LINKS:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("manager_access", sa.Boolean(), nullable=False, server_default=sa.true()))
            batch.add_column(sa.Column("browser_access", sa.Boolean(), nullable=False, server_default=sa.false()))
            batch.create_check_constraint(f"ck_{table}_has_access", "manager_access OR browser_access")
    with op.batch_alter_table("managed_private_accesses") as batch:
        batch.add_column(sa.Column("browser_self_service", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("key_rotation_intents") as batch:
        batch.drop_constraint("ck_key_rotation_intent_type", type_="check")
        batch.create_check_constraint(
            "ck_key_rotation_intent_type",
            "key_type IN ('endpoint_admin', 'endpoint_runtime', 'endpoint_supervision', 'ceph_admin', "
            "'account', 's3_user', 'managed_private_access')",
        )
    bind = op.get_bind()
    _migrate_portal(bind)
    _migrate_managed_access(bind)


def downgrade():
    raise RuntimeError("Restore a pre-migration backup. Older versions cannot represent independent Browser grants.")
