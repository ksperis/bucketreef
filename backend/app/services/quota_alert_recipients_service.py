# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import S3Account, S3User, UiGroup, UiGroupS3Account, UiGroupS3User, User, UserS3Account, UserS3User, UserUiGroup
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, UserRole
from app.services.quota_subject import SubjectContext
from app.services.organization_scope import native_resource_in_scope
from app.utils.normalize import normalize_optional_email


@dataclass
class QuotaAlertRecipientIndex:
    account_emails: dict[int, set[str]] = field(default_factory=dict)
    s3_user_emails: dict[int, set[str]] = field(default_factory=dict)
    global_emails: set[str] = field(default_factory=set)
    account_user_ids: dict[int, set[int]] = field(default_factory=dict)
    s3_user_member_ids: dict[int, set[int]] = field(default_factory=dict)
    global_user_ids: set[int] = field(default_factory=set)


class QuotaAlertRecipientsService:
    """Resolve email and in-app recipients from effective quota access."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def load(self) -> QuotaAlertRecipientIndex:
        index = QuotaAlertRecipientIndex()
        self._load_account_users(index)
        self._load_account_group_users(index)
        self._load_s3_users(index)
        self._load_s3_group_users(index)
        self._load_global_users(index)
        return index

    @staticmethod
    def email_recipients(
        *,
        subject: SubjectContext,
        index: QuotaAlertRecipientIndex,
        include_subject_contact: bool,
    ) -> list[str]:
        recipients = set(index.global_emails)
        if subject.subject_type == "account":
            recipients.update(
                index.account_emails.get(subject.subject_id, set())
            )
        else:
            recipients.update(
                index.s3_user_emails.get(subject.subject_id, set())
            )
        if include_subject_contact:
            subject_email = normalize_optional_email(subject.contact_email)
            if subject_email:
                recipients.add(subject_email)
        return sorted(recipients)

    @staticmethod
    def notification_user_ids(
        *,
        subject: SubjectContext,
        index: QuotaAlertRecipientIndex,
    ) -> list[int]:
        user_ids = set(index.global_user_ids)
        if subject.subject_type == "account":
            user_ids.update(
                index.account_user_ids.get(subject.subject_id, set())
            )
        else:
            user_ids.update(
                index.s3_user_member_ids.get(subject.subject_id, set())
            )
        return sorted(user_ids)

    def _load_account_users(
        self,
        index: QuotaAlertRecipientIndex,
    ) -> None:
        rows = self.db.execute(
            select(
                UserS3Account.account_id,
                User.id,
                User.email,
                User.quota_alerts_enabled,
            )
            .join(User, User.id == UserS3Account.user_id)
            .join(S3Account, S3Account.id == UserS3Account.account_id)
            .where(
                User.is_active.is_(True),
                native_resource_in_scope(S3Account, User.organization_id),
                or_(
                    UserS3Account.manager_role
                    == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    UserS3Account.portal_role
                    == PortalAccountRole.PORTAL_MANAGER.value,
                ),
            )
        ).all()
        self._add_scoped_recipients(rows, index.account_emails, index.account_user_ids)

    def _load_account_group_users(
        self,
        index: QuotaAlertRecipientIndex,
    ) -> None:
        rows = self.db.execute(
            select(
                UiGroupS3Account.account_id,
                User.id,
                User.email,
                User.quota_alerts_enabled,
            )
            .join(
                UserUiGroup,
                UserUiGroup.group_id == UiGroupS3Account.group_id,
            )
            .join(User, User.id == UserUiGroup.user_id)
            .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
            .join(S3Account, S3Account.id == UiGroupS3Account.account_id)
            .where(
                User.is_active.is_(True),
                UiGroup.organization_id.is_not_distinct_from(User.organization_id),
                native_resource_in_scope(S3Account, User.organization_id),
                or_(
                    UiGroupS3Account.manager_role
                    == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    UiGroupS3Account.portal_role
                    == PortalAccountRole.PORTAL_MANAGER.value,
                ),
            )
        ).all()
        self._add_scoped_recipients(rows, index.account_emails, index.account_user_ids)

    def _load_s3_users(self, index: QuotaAlertRecipientIndex) -> None:
        rows = self.db.execute(
            select(
                UserS3User.s3_user_id,
                User.id,
                User.email,
                User.quota_alerts_enabled,
            )
            .join(User, User.id == UserS3User.user_id)
            .join(S3User, S3User.id == UserS3User.s3_user_id)
            .where(User.is_active.is_(True), native_resource_in_scope(S3User, User.organization_id))
        ).all()
        self._add_scoped_recipients(rows, index.s3_user_emails, index.s3_user_member_ids)

    def _load_s3_group_users(
        self,
        index: QuotaAlertRecipientIndex,
    ) -> None:
        rows = self.db.execute(
            select(
                UiGroupS3User.s3_user_id,
                User.id,
                User.email,
                User.quota_alerts_enabled,
            )
            .join(
                UserUiGroup,
                UserUiGroup.group_id == UiGroupS3User.group_id,
            )
            .join(User, User.id == UserUiGroup.user_id)
            .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
            .join(S3User, S3User.id == UiGroupS3User.s3_user_id)
            .where(
                User.is_active.is_(True),
                UiGroup.organization_id.is_not_distinct_from(User.organization_id),
                native_resource_in_scope(S3User, User.organization_id),
            )
        ).all()
        self._add_scoped_recipients(rows, index.s3_user_emails, index.s3_user_member_ids)

    def _load_global_users(
        self,
        index: QuotaAlertRecipientIndex,
    ) -> None:
        rows = self.db.execute(
            select(
                User.id,
                User.email,
                User.quota_alerts_enabled,
            )
            .where(
                User.is_active.is_(True),
                User.quota_alerts_global_watch.is_(True),
                User.organization_id.is_(None),
                User.role.in_(
                    [
                        UserRole.UI_ADMIN.value,
                        UserRole.UI_SUPERADMIN.value,
                    ]
                ),
            )
        ).all()
        for user_id, email, email_enabled in rows:
            index.global_user_ids.add(int(user_id))
            if email_enabled:
                normalized = normalize_optional_email(email)
                if normalized:
                    index.global_emails.add(normalized)

    @staticmethod
    def _add_scoped_recipient(
        *,
        email_map: dict[int, set[str]],
        user_id_map: dict[int, set[int]],
        subject_id: int,
        user_id: int,
        email: Optional[str],
        email_enabled: bool,
    ) -> None:
        canonical_subject_id = int(subject_id)
        user_id_map.setdefault(canonical_subject_id, set()).add(
            int(user_id)
        )
        if not email_enabled:
            return
        normalized = normalize_optional_email(email)
        if normalized:
            email_map.setdefault(canonical_subject_id, set()).add(
                normalized
            )

    @classmethod
    def _add_scoped_recipients(
        cls,
        rows: Iterable[tuple[int, int, Optional[str], bool]],
        email_map: dict[int, set[str]],
        user_id_map: dict[int, set[int]],
    ) -> None:
        for subject_id, user_id, email, email_enabled in rows:
            cls._add_scoped_recipient(
                email_map=email_map,
                user_id_map=user_id_map,
                subject_id=subject_id,
                user_id=user_id,
                email=email,
                email_enabled=email_enabled,
            )
