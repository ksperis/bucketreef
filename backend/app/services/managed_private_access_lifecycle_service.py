# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Provisioning lifecycle coordination for managed private access."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db import ManagedPrivateAccess, User
from app.services.managed_private_access_audit_service import (
    ManagedPrivateAccessAuditService,
)
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
)
from app.services.managed_private_access_sources import ManagedPrivateAccessSource
from app.services.managed_private_access_state_service import (
    ManagedPrivateAccessStateService,
)



class ManagedPrivateAccessLifecycleService:
    """Resolve idempotency and start durable managed-access provisioning."""

    def __init__(
        self,
        db: Session,
        *,
        audit: ManagedPrivateAccessAuditService | None = None,
        state: ManagedPrivateAccessStateService | None = None,
        queries: ManagedPrivateAccessQueryService | None = None,
    ) -> None:
        self.audit = audit or ManagedPrivateAccessAuditService(db)
        self.state = state or ManagedPrivateAccessStateService(db)
        self.queries = queries or ManagedPrivateAccessQueryService(db)

    def start(
        self,
        user: User,
        source: ManagedPrivateAccessSource,
    ) -> ManagedPrivateAccess:
        provisioning = self.state.claim(user, source)
        self.audit.record(user, provisioning, "managed_private_access.provision.start")
        return provisioning
