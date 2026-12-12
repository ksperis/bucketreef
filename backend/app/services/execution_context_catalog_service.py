# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import get_settings as get_runtime_settings
from app.core.runtime_surfaces import runtime_surface_enabled
from app.db import ManagedPrivateAccess, S3Account, S3AccountTag, S3User, S3UserTag, StorageEndpoint, StorageEndpointTag, User
from app.core.domain_enums import is_admin_ui_role
from app.models.execution_context import (
    ExecutionContext,
    ExecutionContextCapabilities,
    ExecutionContextOption,
    ExecutionContextOptionListingRequest,
    PaginatedExecutionContextOptionsResponse,
    WorkspaceAccess,
    WorkspaceAvailability,
)
from app.services import app_settings_service
from app.services.effective_access_service import EffectiveAccessService, standalone_browser_enabled
from app.services.feature_policy_service import multisite_endpoint_switching_allowed
from app.services.mappers.execution_context import (
    account_execution_context_from_db,
    connection_execution_context_from_db,
    execution_destination_from_db,
    portal_account_execution_context_from_db,
    s3_user_execution_context_from_db,
)
from app.services.rgw_multisite_endpoints import list_compatible_rgw_execution_endpoints
from app.services.sequence_pagination import paginate_sequence
from app.services.tags_service import TagsService


_DEFAULT_WORKSPACE_ORDER = (
    "admin",
    "manager",
    "storage-ops",
    "portal",
    "browser",
    "ceph-admin",
)


class ExecutionContextCatalogService:
    """Build execution-context catalogues and workspace availability."""

    def __init__(self, db: Session, auth_session_id: str | None = None) -> None:
        self.auth_session_id = auth_session_id
        self.db = db
        self.access_service = EffectiveAccessService(db)
        self.tags_service = TagsService(db)

    def _load_native_resources(self, model, tag_model, ids):
        if not ids:
            return []
        return self.db.scalars(
            select(model)
            .options(
                selectinload(model.tag_links).joinedload(tag_model.tag_definition),
                joinedload(model.storage_endpoint)
                .selectinload(StorageEndpoint.tag_links)
                .joinedload(StorageEndpointTag.tag_definition),
            )
            .where(model.id.in_(ids))
            .order_by(model.id)
        ).all()

    def _execution_destinations(
        self,
        endpoint,
        effective,
        *,
        workspace: str | None,
        resource: S3Account | S3User | None = None,
    ):
        policies = app_settings_service.load_app_settings_for_db(
            self.db
        ).manager.feature_policies
        if (
            workspace not in {"manager", "browser"}
            or endpoint is None
            or not multisite_endpoint_switching_allowed(
                policies,
                resource,
                principal_allowed=effective.allow_multisite_endpoint_switching,
            )
        ):
            return [], False
        destinations = [
            execution_destination_from_db(candidate)
            for candidate in list_compatible_rgw_execution_endpoints(self.db, endpoint)
        ]
        return destinations, len(destinations) > 1

    def _browser_native_contexts(self, user: User, effective) -> list[ExecutionContext]:
        results: list[ExecutionContext] = []
        previous: dict[tuple[str, int], list[str]] = {}
        permitted = {
            resource: decision.mode for resource, decision in effective.browser_access.items()
            if resource[0] != "connection" and decision.mode is not None
        }
        if not permitted:
            return results
        for kind, resource_id, connection_id in self.db.execute(select(
            ManagedPrivateAccess.source_context_type, ManagedPrivateAccess.source_context_id,
            ManagedPrivateAccess.s3_connection_id,
        ).where(
            ManagedPrivateAccess.owner_user_id == user.id,
            ManagedPrivateAccess.state == "active",
            ManagedPrivateAccess.s3_connection_id.is_not(None),
        )):
            if (kind, resource_id) in permitted:
                previous.setdefault((kind, resource_id), []).append(f"conn-{connection_id}")

        for kind, model, tag_model, projector in (
            ("account", S3Account, S3AccountTag, account_execution_context_from_db),
            ("s3_user", S3User, S3UserTag, s3_user_execution_context_from_db),
        ):
            ids = [resource_id for resource_kind, resource_id in permitted if resource_kind == kind]
            for resource in self._load_native_resources(model, tag_model, ids):
                mode = permitted[(kind, resource.id)]
                if mode == "portal":
                    link = effective.account_link_for(resource.id)
                    context = portal_account_execution_context_from_db(
                        resource,
                        tags_service=self.tags_service,
                        portal_role=link.portal_role if link else None,
                        manager_role=None,
                    )
                else:
                    destinations, allowed = self._execution_destinations(
                        resource.storage_endpoint, effective, workspace="browser", resource=resource,
                    )
                    context = projector(
                        resource,
                        tags_service=self.tags_service,
                        execution_destinations=destinations,
                        destination_switching_allowed=allowed,
                    )
                    context.capabilities = ExecutionContextCapabilities(
                        can_manage_iam=False, sts_capable=False, admin_api_capable=False,
                    )
                context.browser_mode = mode
                context.previous_context_ids = previous.get((kind, resource.id), [])
                results.append(context)
        return results

    def _account_contexts(self, effective, *, workspace: str | None) -> list[ExecutionContext]:
        if not app_settings_service.load_app_settings_for_db(
            self.db
        ).general.managed_rgw_accounts_enabled:
            return []
        account_ids = {link.account_id for link in effective.account_links}
        accounts = self._load_native_resources(S3Account, S3AccountTag, account_ids)
        if workspace != "manager":
            return [
                account_execution_context_from_db(
                    account,
                    tags_service=self.tags_service,
                )
                for account in accounts
            ]

        account_by_id = {account.id: account for account in accounts}
        results: list[ExecutionContext] = []
        for link in effective.account_links:
            if not self.access_service.manager_account_allowed(link) or link.account_id not in account_by_id:
                continue
            account = account_by_id[link.account_id]
            destinations, allowed = self._execution_destinations(
                account.storage_endpoint,
                effective,
                workspace=workspace,
                resource=account,
            )
            results.append(
                account_execution_context_from_db(
                    account,
                    tags_service=self.tags_service,
                    manager_role=link.manager_role,
                    execution_destinations=destinations,
                    destination_switching_allowed=allowed,
                )
            )
        return results

    def _s3_user_contexts(self, effective, *, workspace: str | None) -> list[ExecutionContext]:
        if not app_settings_service.load_app_settings_for_db(
            self.db
        ).general.managed_rgw_users_enabled:
            return []
        s3_user_ids = set(effective.s3_user_ids)
        s3_users = self._load_native_resources(S3User, S3UserTag, s3_user_ids)
        results: list[ExecutionContext] = []
        for s3_user in s3_users:
            destinations, allowed = self._execution_destinations(
                s3_user.storage_endpoint,
                effective,
                workspace=workspace,
                resource=s3_user,
            )
            results.append(
                s3_user_execution_context_from_db(
                    s3_user,
                    tags_service=self.tags_service,
                    execution_destinations=destinations,
                    destination_switching_allowed=allowed,
                )
            )
        return results

    def _connection_contexts(
        self,
        user: User,
        effective,
        *,
        workspace: str | None,
    ) -> list[ExecutionContext]:
        connection_workspace = workspace or "manager"
        results: list[ExecutionContext] = []
        for connection in self.access_service.list_workspace_connections(
            user,
            workspace=connection_workspace,
            resolved=effective,
            include_tags=True,
        ):
            # Session credentials can carry endpoint-scoped authorization. Keep
            # those connections pinned to the endpoint that issued the token.
            if connection.session_token is None:
                destinations, allowed = self._execution_destinations(
                    connection.storage_endpoint,
                    effective,
                    workspace=workspace,
                )
            else:
                destinations, allowed = [], False
            context = connection_execution_context_from_db(
                    connection,
                    tags_service=self.tags_service,
                    execution_destinations=destinations,
                    destination_switching_allowed=allowed,
            )
            if workspace == "browser" and connection.is_shared:
                context.browser_mode = "connection"
            results.append(context)
        return results

    def list_contexts(
        self,
        user: User,
        *,
        workspace: str | None = None,
    ) -> list[ExecutionContext]:
        effective = self.access_service.resolve_user(user)
        if workspace == "browser":
            if not standalone_browser_enabled(app_settings_service.load_app_settings_for_db(self.db).general):
                return []
            results = self._browser_native_contexts(user, effective)
        else:
            results = self._account_contexts(effective, workspace=workspace)
            results.extend(self._s3_user_contexts(effective, workspace=workspace))
        results.extend(
            self._connection_contexts(
                user,
                effective,
                workspace=workspace,
            )
        )
        from app.services.openstack_service import OpenStackService
        results.extend(OpenStackService(self.db).catalogue(user, self.auth_session_id))
        return results

    def list_context_options(
        self,
        user: User,
        request: ExecutionContextOptionListingRequest,
    ) -> PaginatedExecutionContextOptionsResponse:
        contexts = self.list_contexts(user, workspace=request.workspace)
        needle = request.search.strip().casefold()
        filtered = [
            context
            for context in contexts
            if (request.exclude_id is None or context.id != request.exclude_id)
            and (
                not request.manager_account_admin_only
                or context.kind != "account"
                or context.manager_role == "account_administrator"
            )
            and (
                not needle
                or needle in context.id.casefold()
                or needle in context.display_name.casefold()
                or needle in context.endpoint_name.casefold()
            )
        ]
        filtered.sort(key=lambda context: (context.display_name.casefold(), context.id.casefold()))
        page_contexts, total, has_next = paginate_sequence(
            filtered,
            page=request.page,
            page_size=request.page_size,
        )
        items = [
            ExecutionContextOption(
                kind=context.kind,
                id=context.id,
                display_name=context.display_name,
                manager_role=context.manager_role,
                endpoint_id=context.endpoint_id,
                endpoint_url=context.endpoint_url,
            )
            for context in page_contexts
        ]
        return PaginatedExecutionContextOptionsResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def _workspace_context_counts(self, user: User, effective) -> dict[str, int]:
        general = app_settings_service.load_app_settings_for_db(self.db).general
        manager_count = (
            sum(
                1
                for link in effective.account_links
                if general.managed_rgw_accounts_enabled
                and self.access_service.manager_account_allowed(link)
            )
            + (len(effective.s3_user_ids) if general.managed_rgw_users_enabled else 0)
            + len(
                self.access_service.list_workspace_connections(
                    user,
                    workspace="manager",
                    resolved=effective,
                )
            )
        )
        browser_count = len(
            self.access_service.list_workspace_connections(
                user,
                workspace="browser",
                resolved=effective,
            )
        ) + sum(
            1 for (kind, _), decision in effective.browser_access.items()
            if kind != "connection" and decision.mode is not None
        )
        portal_count = len(
            self.access_service.list_portal_accounts(
                user,
                resolved=effective,
            )
        )
        from app.services.openstack_service import OpenStackService
        openstack = OpenStackService(self.db)
        external_count = len(openstack.catalogue(user, self.auth_session_id))
        pending_openstack_count = openstack.pending_connection_count(user, self.auth_session_id)
        storage_ops_count = manager_count
        manager_count += external_count + pending_openstack_count
        browser_count += external_count + pending_openstack_count
        return {
            "manager": manager_count,
            "storage-ops": storage_ops_count,
            "browser": browser_count,
            "portal": portal_count,
        }

    @staticmethod
    def _default_workspace(availability: dict[str, bool]) -> str | None:
        return next(
            (
                workspace
                for workspace in _DEFAULT_WORKSPACE_ORDER
                if availability[workspace]
            ),
            None,
        )

    def _workspace_availability(
        self,
        user: User,
        effective,
        counts: dict[str, int],
    ) -> dict[str, bool]:
        settings = app_settings_service.load_app_settings_for_db(self.db).general
        runtime = get_runtime_settings()
        manager_count = counts["manager"]

        admin_available = bool(
            runtime_surface_enabled(runtime, "admin") and is_admin_ui_role(user.role)
        )
        ceph_admin_available = bool(
            runtime_surface_enabled(runtime, "ceph_admin")
            and settings.ceph_admin_enabled
            and effective.can_access_ceph_admin
        )
        storage_ops_available = bool(
            runtime_surface_enabled(runtime, "storage_ops")
            and settings.storage_ops_enabled
            and effective.can_access_storage_ops
            and counts["storage-ops"]
        )
        manager_available = bool(
            runtime_surface_enabled(runtime, "manager")
            and settings.manager_enabled
            and manager_count
        )
        browser_available = bool(
            runtime_surface_enabled(runtime, "browser")
            and settings.browser_enabled
            and settings.browser_root_enabled
            and counts["browser"]
        )
        portal_available = bool(
            runtime_surface_enabled(runtime, "portal")
            and settings.portal_enabled
            and counts["portal"]
        )
        return {
            "admin": admin_available,
            "ceph-admin": ceph_admin_available,
            "storage-ops": storage_ops_available,
            "manager": manager_available,
            "browser": browser_available,
            "portal": portal_available,
        }

    def workspace_access(self, user: User) -> WorkspaceAccess:
        effective = self.access_service.resolve_user(user)
        counts = self._workspace_context_counts(user, effective)
        availability = self._workspace_availability(user, effective, counts)

        from app.services.openstack_service import OpenStackService
        return WorkspaceAccess(
            openstack_connect_available=bool(OpenStackService(self.db).allowed_clouds(user)),
            admin=WorkspaceAvailability(
                available=availability["admin"],
                context_count=1 if availability["admin"] else 0,
            ),
            ceph_admin=WorkspaceAvailability(
                available=availability["ceph-admin"],
                context_count=1 if availability["ceph-admin"] else 0,
            ),
            storage_ops=WorkspaceAvailability(
                available=availability["storage-ops"],
                context_count=counts["storage-ops"] if availability["storage-ops"] else 0,
            ),
            manager=WorkspaceAvailability(
                available=availability["manager"],
                context_count=counts["manager"],
            ),
            browser=WorkspaceAvailability(
                available=availability["browser"],
                context_count=counts["browser"],
            ),
            portal=WorkspaceAvailability(
                available=availability["portal"],
                context_count=counts["portal"],
            ),
            default_workspace=self._default_workspace(availability),
        )
