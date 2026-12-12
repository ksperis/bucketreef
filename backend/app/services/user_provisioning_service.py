# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import logging

from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.security import get_password_hash
from app.db import User
from app.models.user import UserCreate, validate_password_policy
from app.services.ui_principal_access import user_access_column_values
from app.services.user_associations_service import UserAssociationsService
from app.services.user_query_service import UserQueryService

logger = logging.getLogger(__name__)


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
            user = User(
                email=payload.email,
                full_name=payload.full_name,
                hashed_password=password_hash,
                is_active=True,
                role=role,
                **user_access_column_values(payload, role=role),
            )
            write_db.add(user)
            write_db.flush()

            UserAssociationsService(write_db).apply_updates(user, payload)
            write_db.add(user)
            write_db.flush()
            return int(user.id)

        user_id = run_replayable_db_unit(self.db, create_once)
        user = self.query.require_by_id(user_id)
        self.db.refresh(user)
        logger.debug(
            "Created user id=%s email=%s role=%s",
            user.id,
            user.email,
            role,
        )
        return user
