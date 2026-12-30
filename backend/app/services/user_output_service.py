# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.domain_enums import is_admin_ui_role
from app.db import UiGroup, User, UserUiGroup
from app.models.user import (
    EffectiveUserAccess,
    LinkedUiGroup,
    UiPreferences,
    UiPrincipalStorageAssociationsOut,
    UserAvatar,
    UserOut,
)
from app.models.user_invitation import InvitationDetails
from app.services.effective_access_service import EffectiveAccessService
from app.services.organization_scope import organization_names_by_id
from app.services.ui_principal_access import read_principal_access
from app.services.ui_principal_storage_projection import load_principal_storage_associations
from app.services.asset_service import AssetService
from app.services.user_invitation_state import invitation_details


@dataclass(frozen=True)
class UserOutputPreload:
    storage_by_user: dict[int, UiPrincipalStorageAssociationsOut]
    groups_by_user: dict[int, list[LinkedUiGroup]]
    effective_access_by_user: dict[int, EffectiveUserAccess]
    organization_names_by_id: dict[int, str]
    avatar_by_user: dict[int, UserAvatar]
    invitations_by_user: dict[int, InvitationDetails]


class UserOutputService:
    """Build the complete public user projection from direct and effective access."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def preload(self, users: list[User], *, include_invitation: bool = False) -> UserOutputPreload:
        user_ids = [int(user.id) for user in users]
        groups_by_user: dict[int, list[LinkedUiGroup]] = {
            user_id: [] for user_id in user_ids
        }
        storage_by_user = load_principal_storage_associations(self.db, User, user_ids)
        if user_ids:
            group_rows = self.db.execute(
                select(UserUiGroup.user_id, UiGroup.id, UiGroup.name)
                .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
                .where(UserUiGroup.user_id.in_(user_ids))
                .order_by(UserUiGroup.user_id, UserUiGroup.id)
            ).all()
            for user_id, group_id, name in group_rows:
                groups_by_user[user_id].append(
                    LinkedUiGroup(id=group_id, name=name or f"Group #{group_id}")
                )
        organization_names = organization_names_by_id(
            self.db, [user.organization_id for user in users]
        )
        effective_access_by_user = EffectiveAccessService(self.db).to_users_effective_access(users)
        avatar_by_user = AssetService(self.db).user_avatar_descriptors(users)
        return UserOutputPreload(
            storage_by_user,
            groups_by_user,
            effective_access_by_user,
            organization_names,
            avatar_by_user,
            invitation_details(self.db, users) if include_invitation else {},
        )

    def to_out(
        self,
        user: User,
        *,
        preloaded: UserOutputPreload | None = None,
        include_invitation: bool = False,
    ) -> UserOut:
        projection = preloaded or self.preload([user], include_invitation=include_invitation)
        user_id = int(user.id)

        return UserOut(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            picture_url=user.picture_url,
            avatar=projection.avatar_by_user[user_id],
            has_local_password=bool(user.hashed_password),
            is_active=user.is_active,
            is_admin=is_admin_ui_role(user.role),
            role=user.role,
            organization_id=user.organization_id,
            organization_name=(
                projection.organization_names_by_id[user.organization_id]
                if user.organization_id is not None
                else None
            ),
            **read_principal_access(user),
            ui_language=user.ui_language,
            quota_alerts_enabled=user.quota_alerts_enabled,
            quota_alerts_global_watch=user.quota_alerts_global_watch,
            ui_preferences=UiPreferences.model_validate(user.ui_preferences),
            **dict(projection.storage_by_user[user_id]),
            group_details=projection.groups_by_user[user_id],
            effective_access=projection.effective_access_by_user[user_id],
            last_login_at=user.last_login_at,
            invitation=projection.invitations_by_user.get(user_id),
        )
