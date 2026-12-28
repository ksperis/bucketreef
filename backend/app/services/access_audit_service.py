# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read-only effective-access inventory for Admin governance views."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import S3Account, S3Connection, S3User, User, UserUiGroup
from app.core.domain_enums import ManagerAccountRole
from app.models.access_audit import (
    AccessAuditFilters,
    AccessAuditGrantSource,
    AccessAuditListingRequest,
    AccessAuditPrincipal,
    AccessAuditRight,
    AccessAuditRightCode,
    AccessAuditRow,
    AccessAuditScope,
    AccessAuditSourceKind,
    AccessAuditTarget,
    PaginatedAccessAuditResponse,
)
from app.services.access_context_contracts import EffectiveAccountLink
from app.services.effective_access_contracts import EffectiveAccessSource, ResolvedUserAccess
from app.services.effective_access_service import EffectiveAccessService
from app.services.sequence_pagination import paginate_sequence


RIGHT_LABELS: dict[AccessAuditRightCode, str] = {
    "ceph_admin": "Ceph Admin",
    "storage_ops": "Storage Ops",
    "manager_bucket_compare": "Manager · Bucket compare",
    "manager_bucket_integrity_check": "Manager · Integrity check",
    "manager_bucket_migration": "Manager · Bucket migration",
    "manager_feature_rules": "Manager · Feature rules",
    "manager_bucket_purge": "Manager · Bucket purge",
    "private_connection_create": "Create manual private connections",
    "browser_advanced_features": "Browser advanced features",
    "account_administrator": "Account administrator",
    "portal_manager": "Portal manager",
    "portal_user": "Portal user",
    "manager_browser_data_access": "Manager Browser data access",
    "rgw_user_access": "RGW user access",
    "shared_connection_access": "Shared S3 connection access",
    "browser_portal": "Browser · Portal access",
    "browser_personal_iam": "Browser · Personal IAM access",
    "browser_account_root": "Browser · Account Root access",
    "browser_personal_key": "Browser · Personal key access",
    "browser_shared_key": "Browser · Shared key access",
    "browser_connection": "Browser · Shared S3 connection",
}

SCOPE_ORDER: dict[AccessAuditScope, int] = {
    "platform": 0,
    "rgw_account": 1,
    "rgw_user": 2,
    "s3_connection": 3,
}


@dataclass(frozen=True)
class _AccessAuditTargets:
    accounts: dict[int, S3Account]
    s3_users: dict[int, S3User]
    connections: dict[int, S3Connection]


class AccessAuditService:
    """Build effective rights from EffectiveAccessService and attach provenance."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.effective_access = EffectiveAccessService(db)

    @staticmethod
    def _source(source: EffectiveAccessSource) -> AccessAuditGrantSource:
        return AccessAuditGrantSource(
            kind=source.kind,
            group_id=source.group_id,
            group_name=source.group_name,
        )

    @classmethod
    def _right(
        cls,
        code: AccessAuditRightCode,
        sources: tuple[EffectiveAccessSource, ...] | list[EffectiveAccessSource],
    ) -> AccessAuditRight:
        return AccessAuditRight(
            code=code,
            sources=[cls._source(source) for source in sources],
        )

    @staticmethod
    def _direct_source() -> EffectiveAccessSource:
        return EffectiveAccessSource(kind="direct")

    @staticmethod
    def _group_source(group_id: int, group_name: str) -> EffectiveAccessSource:
        return EffectiveAccessSource(kind="group", group_id=group_id, group_name=group_name)

    def _account_rights(
        self,
        link: EffectiveAccountLink,
        browser_sources: tuple[EffectiveAccessSource, ...],
    ) -> list[AccessAuditRight]:
        rights: list[AccessAuditRight] = []
        admin_role = ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
        manager_sources: list[EffectiveAccessSource] = []
        if link.direct_manager_role == admin_role:
            manager_sources.append(self._direct_source())
        manager_sources.extend(
            self._group_source(source.group_id, source.group_name)
            for source in link.group_sources
            if source.manager_role == admin_role
        )
        if link.manager_role == admin_role:
            rights.append(self._right("account_administrator", manager_sources))

        if link.portal_role is not None:
            portal_sources: list[EffectiveAccessSource] = []
            if link.direct_determines_effective_portal_role:
                portal_sources.append(self._direct_source())
            portal_sources.extend(
                self._group_source(source.group_id, source.group_name)
                for source in link.group_sources
                if source.determines_effective_portal_role
            )
            portal_code: AccessAuditRightCode = (
                "portal_manager" if link.portal_role == "portal_manager" else "portal_user"
            )
            rights.append(self._right(portal_code, portal_sources))

        if browser_sources:
            rights.append(self._right("manager_browser_data_access", browser_sources))
        return rights

    @staticmethod
    def _principal(user: User) -> AccessAuditPrincipal:
        return AccessAuditPrincipal(
            id=int(user.id),
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            is_active=user.is_active,
        )

    def _load_targets(
        self,
        resolved_by_user: dict[int, ResolvedUserAccess],
    ) -> _AccessAuditTargets:
        account_ids = {
            link.account_id
            for resolved in resolved_by_user.values()
            for link in resolved.account_links
        }
        s3_user_ids = {
            s3_user_id
            for resolved in resolved_by_user.values()
            for s3_user_id in resolved.s3_user_sources
        }
        connection_ids = {
            connection_id
            for resolved in resolved_by_user.values()
            for connection_id in resolved.s3_connection_sources
        }
        for resolved in resolved_by_user.values():
            for kind, resource_id in resolved.browser_access:
                {"account": account_ids, "s3_user": s3_user_ids, "connection": connection_ids}[kind].add(resource_id)
        accounts = (
            {
                int(account.id): account
                for account in self.db.scalars(
                    select(S3Account).where(S3Account.id.in_(account_ids))
                ).all()
            }
            if account_ids
            else {}
        )
        s3_users = (
            {
                int(s3_user.id): s3_user
                for s3_user in self.db.scalars(
                    select(S3User).where(S3User.id.in_(s3_user_ids))
                ).all()
            }
            if s3_user_ids
            else {}
        )
        connections = (
            {
                int(connection.id): connection
                for connection in self.db.scalars(
                    select(S3Connection).where(
                        S3Connection.id.in_(connection_ids),
                        S3Connection.is_shared.is_(True),
                    )
                ).all()
            }
            if connection_ids
            else {}
        )
        return _AccessAuditTargets(
            accounts=accounts,
            s3_users=s3_users,
            connections=connections,
        )

    def _platform_row(
        self,
        user_id: int,
        principal: AccessAuditPrincipal,
        resolved: ResolvedUserAccess,
    ) -> AccessAuditRow | None:
        platform_order: tuple[AccessAuditRightCode, ...] = (
            "ceph_admin",
            "storage_ops",
            "manager_bucket_compare",
            "manager_bucket_integrity_check",
            "manager_bucket_migration",
            "manager_feature_rules",
            "manager_bucket_purge",
            "private_connection_create",
            "browser_advanced_features",
        )
        rights = [
            self._right(code, resolved.feature_sources[code])
            for code in platform_order
            if code in resolved.feature_sources
        ]
        if not rights:
            return None
        return AccessAuditRow(
            key=f"{user_id}:platform",
            principal=principal,
            scope="platform",
            target=AccessAuditTarget(id=None, name="Platform", identifier=None),
            rights=rights,
        )

    def _standalone_browser_rights(self, resolved: ResolvedUserAccess, kind, resource_id: int) -> list[AccessAuditRight]:
        decision = resolved.browser_access.get((kind, resource_id))
        if decision is None:
            return []
        sources = {}
        for grant in decision.grants:
            sources.setdefault(grant.mode, []).append(grant.source)
        rights = []
        for mode, origins in sorted(sources.items()):
            right = self._right(f"browser_{mode}", self.effective_access._ordered_sources(origins))
            right.selected = mode == decision.mode
            right.blocked_reason = decision.blocked_modes.get(mode)
            rights.append(right)
        return rights

    def _account_rows(
        self,
        user_id: int,
        principal: AccessAuditPrincipal,
        resolved: ResolvedUserAccess,
        accounts: dict[int, S3Account],
    ) -> list[AccessAuditRow]:
        rows: list[AccessAuditRow] = []
        resource_ids = {link.account_id for link in resolved.account_links}
        resource_ids.update(resource_id for kind, resource_id in resolved.browser_access if kind == "account")
        for account_id in sorted(resource_ids):
            account = accounts.get(account_id)
            link = resolved.account_link_for(account_id)
            rights = self._account_rights(
                link,
                resolved.account_browser_sources.get(account_id, ()),
            ) if link else []
            rights.extend(self._standalone_browser_rights(resolved, "account", account_id))
            if account is None or not rights:
                continue
            rows.append(
                AccessAuditRow(
                    key=f"{user_id}:rgw_account:{account.id}",
                    principal=principal,
                    scope="rgw_account",
                    target=AccessAuditTarget(
                        id=int(account.id),
                        name=str(account.name),
                        identifier=str(account.rgw_account_id),
                    ),
                    rights=rights,
                )
            )
        return rows

    def _s3_user_rows(
        self,
        user_id: int,
        principal: AccessAuditPrincipal,
        resolved: ResolvedUserAccess,
        s3_users: dict[int, S3User],
    ) -> list[AccessAuditRow]:
        rows: list[AccessAuditRow] = []
        resource_ids = set(resolved.s3_user_sources)
        resource_ids.update(resource_id for kind, resource_id in resolved.browser_access if kind == "s3_user")
        for s3_user_id in sorted(resource_ids):
            s3_user = s3_users.get(s3_user_id)
            if s3_user is None:
                continue
            rights = [
                self._right(
                    "rgw_user_access",
                    resolved.s3_user_sources[s3_user_id],
                )
            ] if resolved.has_s3_user(s3_user_id) else []
            if resolved.can_browse_s3_user(s3_user_id):
                rights.append(
                    self._right(
                        "manager_browser_data_access",
                        resolved.s3_user_browser_sources[s3_user_id],
                    )
                )
            rights.extend(self._standalone_browser_rights(resolved, "s3_user", s3_user_id))
            rows.append(
                AccessAuditRow(
                    key=f"{user_id}:rgw_user:{s3_user_id}",
                    principal=principal,
                    scope="rgw_user",
                    target=AccessAuditTarget(
                        id=int(s3_user.id),
                        name=str(s3_user.name),
                        identifier=str(s3_user.rgw_user_uid),
                    ),
                    rights=rights,
                )
            )
        return rows

    def _connection_rows(
        self,
        user_id: int,
        principal: AccessAuditPrincipal,
        resolved: ResolvedUserAccess,
        connections: dict[int, S3Connection],
    ) -> list[AccessAuditRow]:
        rows: list[AccessAuditRow] = []
        resource_ids = set(resolved.s3_connection_sources)
        resource_ids.update(resource_id for kind, resource_id in resolved.browser_access if kind == "connection")
        for connection_id in sorted(resource_ids):
            connection = connections.get(connection_id)
            if connection is None:
                continue
            rights = [
                self._right("shared_connection_access", resolved.s3_connection_sources[connection_id])
            ] if connection_id in resolved.s3_connection_sources else []
            rights.extend(self._standalone_browser_rights(resolved, "connection", connection_id))
            rows.append(
                AccessAuditRow(
                    key=f"{user_id}:s3_connection:{connection_id}",
                    principal=principal,
                    scope="s3_connection",
                    target=AccessAuditTarget(
                        id=int(connection.id),
                        name=str(connection.name),
                        identifier=None,
                    ),
                    rights=rights,
                )
            )
        return rows

    def _build_rows(self, users: list[User]) -> list[AccessAuditRow]:
        if not users:
            return []
        resolved_by_user = self.effective_access.resolve_users(users)
        targets = self._load_targets(resolved_by_user)

        rows: list[AccessAuditRow] = []
        for user in users:
            user_id = int(user.id)
            resolved = resolved_by_user[user_id]
            principal = self._principal(user)
            platform_row = self._platform_row(user_id, principal, resolved)
            if platform_row is not None:
                rows.append(platform_row)
            rows.extend(
                self._account_rows(
                    user_id,
                    principal,
                    resolved,
                    targets.accounts,
                )
            )
            rows.extend(
                self._s3_user_rows(
                    user_id,
                    principal,
                    resolved,
                    targets.s3_users,
                )
            )
            rows.extend(
                self._connection_rows(
                    user_id,
                    principal,
                    resolved,
                    targets.connections,
                )
            )
        return rows

    @staticmethod
    def _matches_search(row: AccessAuditRow, search: str) -> bool:
        needle = search.strip().lower()
        if not needle:
            return True
        values = [
            row.principal.email,
            row.principal.full_name or "",
            row.principal.role,
            row.scope,
            row.target.name,
            row.target.identifier or "",
            str(row.target.id or ""),
        ]
        for right in row.rights:
            values.extend([right.code, RIGHT_LABELS[right.code]])
            values.extend(source.group_name or source.kind for source in right.sources)
        return any(needle in str(value).lower() for value in values)

    @staticmethod
    def _matches_scalar_filters(row: AccessAuditRow, filters: AccessAuditFilters) -> bool:
        filters_and_values = (
            (filters.scope, row.scope),
            (filters.user_id, row.principal.id),
            (filters.target_id, row.target.id),
        )
        return all(expected is None or actual == expected for expected, actual in filters_and_values)

    @staticmethod
    def _matches_provenance_filters(row: AccessAuditRow, filters: AccessAuditFilters) -> bool:
        sources = tuple(source for right in row.rights for source in right.sources)
        if filters.group_id is not None and not any(
            source.kind == "group" and source.group_id == filters.group_id
            for source in sources
        ):
            return False
        if filters.right is not None and not any(right.code == filters.right for right in row.rights):
            return False
        if filters.source is not None and not any(
            source.kind == filters.source for source in sources
        ):
            return False
        return True

    @classmethod
    def _matches_filters(cls, row: AccessAuditRow, filters: AccessAuditFilters) -> bool:
        if not cls._matches_scalar_filters(row, filters):
            return False
        if not cls._matches_provenance_filters(row, filters):
            return False
        return not filters.search or cls._matches_search(row, filters.search)

    @staticmethod
    def _sort_rows(rows: list[AccessAuditRow], sort_by: str, sort_dir: str) -> list[AccessAuditRow]:
        def user_name(row: AccessAuditRow) -> str:
            return (row.principal.full_name or row.principal.email).lower()

        if sort_by == "scope":
            key = lambda row: (SCOPE_ORDER[row.scope], user_name(row), row.target.name.lower(), row.key)
        elif sort_by == "target":
            key = lambda row: (row.target.name.lower(), user_name(row), SCOPE_ORDER[row.scope], row.key)
        else:
            key = lambda row: (user_name(row), row.principal.email.lower(), SCOPE_ORDER[row.scope], row.target.name.lower(), row.key)
        return sorted(rows, key=key, reverse=sort_dir.lower() == "desc")

    def list_rows(
        self, filters: AccessAuditFilters, *, organization_id: int | None = None,
        native_targets: set[tuple[str, int]] | None = None,
    ) -> list[AccessAuditRow]:
        statement = select(User)
        if organization_id is not None:
            statement = statement.where(User.organization_id == organization_id)
        if filters.user_id is not None:
            statement = statement.where(User.id == filters.user_id)
        if filters.group_id is not None:
            statement = statement.join(UserUiGroup, UserUiGroup.user_id == User.id).where(
                UserUiGroup.group_id == filters.group_id
            )
        users = self.db.scalars(
            statement.order_by(User.email.asc(), User.id.asc())
        ).all()
        rows = [
            row for row in self._build_rows(users)
            if (native_targets is None or (row.scope, row.target.id) in native_targets)
            and self._matches_filters(row, filters)
        ]
        return self._sort_rows(rows, filters.sort_by, filters.sort_dir)

    def paginate(
        self,
        request: AccessAuditListingRequest,
        *,
        organization_id: int | None = None,
        native_targets: set[tuple[str, int]] | None = None,
    ) -> PaginatedAccessAuditResponse:
        rows = self.list_rows(request, organization_id=organization_id, native_targets=native_targets)
        items, total, has_next = paginate_sequence(
            rows,
            page=request.page,
            page_size=request.page_size,
        )
        return PaginatedAccessAuditResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    @staticmethod
    def _source_label(source: AccessAuditGrantSource) -> str:
        if source.kind == "group":
            return f"UI Group: {source.group_name or source.group_id}"
        return {"platform": "Platform", "direct": "Direct", "resource": "Resource"}[source.kind]

    def export_csv(self, filters: AccessAuditFilters) -> tuple[str, str]:
        rows = self.list_rows(filters)
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow([
            "ui_user_id",
            "email",
            "full_name",
            "ui_role",
            "active",
            "scope",
            "target_id",
            "target_name",
            "target_identifier",
            "effective_rights",
            "sources",
        ])
        for row in rows:
            rights = "; ".join(
                RIGHT_LABELS[right.code] + (
                    " (selected)" if right.selected else f" ({right.blocked_reason})" if right.blocked_reason else ""
                )
                for right in row.rights
            )
            sources = "; ".join(
                f"{RIGHT_LABELS[right.code]}: {', '.join(self._source_label(source) for source in right.sources)}"
                for right in row.rights
            )
            writer.writerow([
                row.principal.id,
                row.principal.email,
                row.principal.full_name or "",
                row.principal.role,
                "true" if row.principal.is_active else "false",
                row.scope,
                row.target.id or "",
                row.target.name,
                row.target.identifier or "",
                rights,
                sources,
            ])
        return "access-audit.csv", output.getvalue()
