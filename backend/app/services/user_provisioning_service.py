# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.security import get_password_hash
from app.db import User
from app.models.user import UserCreate, UserCreateIdentity, validate_password_policy
from app.services.ui_principal_access import user_access_column_values
from app.services.user_associations_service import UserAssociationsService
from app.services.user_query_service import UserQueryService
from app.utils.normalize import normalize_optional_email

logger = logging.getLogger(__name__)


def is_ui_user_email_uniqueness_conflict(exc: IntegrityError) -> bool:
    """True when an IntegrityError comes from the canonical email uniqueness."""
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    return constraint == "uq_users_email" or str(exc.orig) == "UNIQUE constraint failed: users.email"


class UserProvisioningService:
    """Create local UI users with their initial access and associations."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.query = UserQueryService(db)
        self.associations = UserAssociationsService(db)

    def create_user(self, payload: UserCreate) -> User:
        role = payload.role
        staged_password_hash: str | None = None
        if self.db.get_bind().dialect.name == "sqlite":
            validate_password_policy(payload.password)
            staged_password_hash = get_password_hash(payload.password)

        def create_once(write_db: Session) -> int:
            query = UserQueryService(write_db)
            if query.get_by_email(payload.email):
                raise ValueError("User already exists")
            password_hash = staged_password_hash
            if password_hash is None:
                validate_password_policy(payload.password)
                password_hash = get_password_hash(payload.password)
            return int(UserProvisioningService(write_db).stage_local_user(payload, password_hash=password_hash).id)

        try:
            user_id = run_replayable_db_unit(self.db, create_once)
        except IntegrityError as exc:
            # Two concurrent creations can pass the pre-check with addresses
            # differing only by case; the canonical unique constraint decides.
            if is_ui_user_email_uniqueness_conflict(exc):
                raise ValueError("User already exists") from None
            raise
        user = self.query.require_by_id(user_id)
        self.db.refresh(user)
        logger.debug(
            "Created user id=%s email=%s role=%s",
            user.id,
            user.email,
            role,
        )
        return user

    def stage_local_user(
        self,
        payload: UserCreateIdentity,
        *,
        password_hash: str | None,
        organization_id: int | None = None,
    ) -> User:
        """Insert a local identity and its associations in the caller's transaction."""
        # Every local identity is stored under its canonical email so the
        # uniqueness constraint covers case- and whitespace-variants.
        email = normalize_optional_email(payload.email)
        if not email:
            raise ValueError("Email is required")
        user = User(
            email=email,
            full_name=payload.full_name,
            hashed_password=password_hash,
            is_active=password_hash is not None,
            role=payload.role,
            organization_id=organization_id,
            **user_access_column_values(payload, role=payload.role),
        )
        self.db.add(user)
        self.db.flush()
        self.associations.apply_updates(user, payload)
        self.db.flush()
        return user
