# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Reconcile Portal IAM identities from canonical database access roles."""

from __future__ import annotations

import argparse
import json
import logging
from typing import Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logging_security import configure_secure_logging
from app.core.sensitive_data import sanitized_error_log_detail
from app.db import AccountIAMUser, PortalIAMRevocation, PortalStorageSpaceMetadata, S3Account, User
from app.models.app_settings import GeneralSettings
from app.services.app_settings_service import load_app_settings_for_db
from app.services.effective_access_contracts import ResolvedUserAccess
from app.services.effective_access_service import EffectiveAccessService, standalone_browser_enabled
from app.services.portal_service import PortalService
from app.utils.account_roles import PORTAL_BROWSER_DATA_ROLE

logger = logging.getLogger(__name__)


class ReconcileError(TypedDict):
    user_id: int
    error: str


class ReconcileSummary(TypedDict):
    account_id: int
    account: str
    compatible: bool
    planned: int
    reconciled: int
    removed: int
    errors: list[ReconcileError]


class StorageSpacePolicyResult(TypedDict):
    account_id: int
    space_id: int
    status: Literal["current", "outdated", "updated", "error"]
    error: str | None


def _new_summary(account: S3Account) -> ReconcileSummary:
    return {
        "account_id": int(account.id),
        "account": account.name,
        "compatible": EffectiveAccessService.portal_account_is_compatible(account),
        "planned": 0,
        "reconciled": 0,
        "removed": 0,
        "errors": [],
    }


def _desired_portal_roles(
    users: list[User],
    resolved_by_user: dict[int, ResolvedUserAccess],
    account_id: int,
) -> dict[int, str]:
    desired: dict[int, str] = {}
    for user in users:
        user_id = int(user.id)
        role = resolved_by_user[user_id].portal_data_role(account_id)
        if role is not None:
            desired[user_id] = role
    return desired


def _existing_portal_user_ids(db: Session, account_id: int) -> set[int]:
    user_ids = {
        int(value)
        for value in db.scalars(
            select(AccountIAMUser.user_id).where(
                AccountIAMUser.account_id == account_id
            )
        ).all()
    }
    user_ids.update(
        int(value)
        for value in db.scalars(
            select(PortalIAMRevocation.user_id).where(
                PortalIAMRevocation.account_id == account_id
            )
        ).all()
    )
    return user_ids


def _apply_target(
    db: Session,
    portal: PortalService,
    user: User,
    account: S3Account,
    role: str | None,
) -> Literal["reconciled", "removed"]:
    if role is None:
        portal.revoke_portal_user(user, account)
        outcome: Literal["reconciled", "removed"] = "removed"
    else:
        portal.provision_portal_user(user, account, role)
        db.commit()
        outcome = "reconciled"
    return outcome


def _reconcile_account(
    db: Session,
    portal: PortalService,
    account: S3Account,
    *,
    users: list[User],
    users_by_id: dict[int, User],
    resolved_by_user: dict[int, ResolvedUserAccess],
    general: GeneralSettings,
    dry_run: bool,
) -> ReconcileSummary:
    summary = _new_summary(account)
    if not summary["compatible"] or not general.portal_enabled:
        return summary

    account_id = int(account.id)
    desired = _desired_portal_roles(users, resolved_by_user, account_id)
    target_ids = desired.keys() | _existing_portal_user_ids(db, account_id)
    if not (standalone_browser_enabled(general) and general.browser_portal_enabled):
        target_ids.difference_update(user_id for user_id, role in desired.items() if role == PORTAL_BROWSER_DATA_ROLE)
    summary["planned"] = len(target_ids)
    for user_id in sorted(target_ids):
        target = users_by_id.get(user_id)
        if target is None:
            pending = db.scalar(
                select(PortalIAMRevocation.id).where(
                    PortalIAMRevocation.user_id == user_id,
                    PortalIAMRevocation.account_id == account_id,
                )
            )
            if pending is not None:
                if not dry_run:
                    try:
                        portal._finalize_portal_iam_revocation(
                            user_id=user_id,
                            account_id=account_id,
                        )
                        summary["removed"] += 1
                    except Exception as exc:  # noqa: BLE001 - reconcile remaining users independently
                        db.rollback()
                        summary["errors"].append(
                            {"user_id": user_id, "error": sanitized_error_log_detail(exc)}
                        )
                continue
            summary["errors"].append(
                {"user_id": user_id, "error": "UI user not found"}
            )
            continue
        if dry_run:
            continue
        try:
            outcome = _apply_target(
                db,
                portal,
                target,
                account,
                desired.get(user_id),
            )
            summary[outcome] += 1
        except Exception as exc:  # noqa: BLE001 - reconcile remaining users independently
            db.rollback()
            summary["errors"].append(
                {"user_id": user_id, "error": sanitized_error_log_detail(exc)}
            )
    return summary


def reconcile_portal_iam(
    *,
    dry_run: bool = True,
    account_id: int | None = None,
) -> list[ReconcileSummary]:
    db = SessionLocal()
    try:
        statement = select(S3Account).order_by(S3Account.id.asc())
        if account_id is not None:
            statement = statement.where(S3Account.id == account_id)
        accounts = db.scalars(statement).all()
        all_users = db.scalars(select(User).order_by(User.id.asc())).all()
        users = [user for user in all_users if user.is_active]
        users_by_id = {int(user.id): user for user in all_users}
        service = EffectiveAccessService(db)
        resolved_by_user = service.resolve_users(users)
        portal = PortalService(db)
        general = load_app_settings_for_db(db).general
        return [
            _reconcile_account(
                db,
                portal,
                account,
                users=users,
                users_by_id=users_by_id,
                resolved_by_user=resolved_by_user,
                general=general,
                dry_run=dry_run,
            )
            for account in accounts
        ]
    finally:
        db.close()


def reconcile_storage_space_policies(
    *, dry_run: bool = True, account_id: int | None = None,
) -> list[StorageSpacePolicyResult]:
    with SessionLocal() as db:
        if not load_app_settings_for_db(db).general.portal_enabled:
            logger.info("Portal is disabled. Storage Space policies were skipped.")
            return []
        statement = select(PortalStorageSpaceMetadata.id, PortalStorageSpaceMetadata.account_id)
        if account_id is not None:
            statement = statement.where(PortalStorageSpaceMetadata.account_id == account_id)
        targets = db.execute(statement.order_by(PortalStorageSpaceMetadata.id)).all()
        portal = PortalService(db)
        results: list[StorageSpacePolicyResult] = []
        for space_id, project_id in targets:
            result: StorageSpacePolicyResult = {
                "account_id": project_id, "space_id": space_id, "status": "current", "error": None,
            }
            try:
                account = db.get(S3Account, project_id)
                metadata = db.get(PortalStorageSpaceMetadata, space_id)
                if account is None or metadata is None or metadata.account_id != project_id:
                    raise ValueError("Storage Space or account changed during reconciliation")
                if portal.reconcile_storage_space_bucket_policy(account, metadata, dry_run=dry_run):
                    result["status"] = "outdated" if dry_run else "updated"
            except Exception as exc:  # noqa: BLE001 - reconcile remaining Spaces independently
                db.rollback()
                result["status"] = "error"
                result["error"] = sanitized_error_log_detail(exc)
            results.append(result)
        return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile Portal IAM identities from canonical access roles.")
    parser.add_argument("--apply", action="store_true", help="Apply changes. Without this flag, only a dry-run is performed.")
    parser.add_argument("--account-id", type=int, help="Limit reconciliation to one database account id.")
    parser.add_argument(
        "--storage-space-policies-only", action="store_true",
        help="Check or update Storage Space bucket policies without modifying IAM users, groups, or keys.",
    )
    args = parser.parse_args()
    configure_secure_logging(level="INFO")
    if args.storage_space_policies_only:
        results = reconcile_storage_space_policies(dry_run=not args.apply, account_id=args.account_id)
        logger.info("mode=%s storage-space-policies-only", "apply" if args.apply else "dry-run")
        for result in results:
            logger.info("%s", json.dumps(result, sort_keys=True))
        if any(result["status"] == "error" for result in results):
            raise SystemExit(1)
        return
    summaries = reconcile_portal_iam(dry_run=not args.apply, account_id=args.account_id)
    logger.info("mode=%s", "apply" if args.apply else "dry-run")
    for summary in summaries:
        logger.info("%s", json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
