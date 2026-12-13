# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Optional

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select

from app.db import (
    PortalStorageSpaceMetadata,
    S3Account,
)
from app.models.app_settings import PortalSettings
from app.services import s3_bucket_access, s3_bucket_metadata, s3_client, s3_deletion
from app.services.portal.exceptions import PortalOperationError
from app.services.managed_resource_naming import (
    PORTAL_SERVER_ACCESS_LOGGING_MANAGER_DENY_SID,
    PORTAL_SERVER_ACCESS_LOGGING_RETENTION_RULE_ID,
    PORTAL_SERVER_ACCESS_LOGGING_SID,
    portal_access_log_bucket_name,
)
from app.services.s3_client import get_s3_client
from app.utils.aws_errors import aws_error_code

logger = logging.getLogger(__name__)


SERVER_ACCESS_LOGGING_PREFIX_ROOT = "portal-server-access/"


@dataclass(frozen=True)
class _PortalServerAccessLoggingSnapshot:
    source_logging: dict[str, Optional[dict]]
    log_bucket: str
    log_bucket_existed: bool
    log_bucket_policy: Optional[dict]
    log_bucket_lifecycle: list[dict]


class PortalServerAccessLoggingReconcileError(PortalOperationError):
    def __init__(self, failures: list[tuple[str, Exception]]) -> None:
        self.failures = failures
        count = len(failures)
        noun = "account" if count == 1 else "accounts"
        sample = ", ".join(account_name for account_name, _exc in failures[:3])
        extra = f" (+{count - 3} more)" if count > 3 else ""
        super().__init__(
            f"Unable to reconcile Portal Server Access Logging for {count} {noun}: "
            f"{sample}{extra}. Check S3 endpoint availability and permissions, then retry."
        )


class PortalServerAccessLoggingMixin:
    def _portal_server_access_log_bucket_name(self, account: S3Account) -> str:
        return portal_access_log_bucket_name(
            account.id,
            account.rgw_account_id,
            account.name or "",
        )

    def _portal_server_access_log_source_prefix(self, source_bucket: str) -> str:
        return f"{SERVER_ACCESS_LOGGING_PREFIX_ROOT}{source_bucket}/"

    def _portal_server_access_source_account_id(self, account: S3Account) -> str:
        return account.rgw_account_id

    def _portal_server_access_client(self, account: S3Account):
        access_key, secret_key = self._account_credentials(account)
        return get_s3_client(
            access_key,
            secret_key,
            request_profile="interactive",
            **self._s3_client_kwargs(account),
        )

    def _portal_server_access_log_source_buckets(self, account: S3Account) -> list[str]:
        return [
            metadata.bucket_name
            for metadata in self.db.scalars(
                select(PortalStorageSpaceMetadata).where(
                    PortalStorageSpaceMetadata.account_id == account.id
                )
            ).all()
        ]

    def _capture_portal_server_access_logging_state(
        self,
        account: S3Account,
    ) -> Optional[_PortalServerAccessLoggingSnapshot]:
        source_buckets = self._portal_server_access_log_source_buckets(account)
        if not source_buckets:
            return None
        access_key, secret_key = self._account_credentials(account)
        kwargs = self._s3_client_kwargs(account)
        source_logging = {
            source_bucket: copy.deepcopy(
                s3_bucket_metadata.get_bucket_logging_configuration(
                    source_bucket,
                    access_key=access_key,
                    secret_key=secret_key,
                    **kwargs,
                )
            )
            for source_bucket in source_buckets
        }
        log_bucket = self._portal_server_access_log_bucket_name(account)
        client = self._portal_server_access_client(account)
        try:
            client.head_bucket(Bucket=log_bucket)
        except ClientError as exc:
            code = aws_error_code(exc, lowercase=True)
            if code not in {"404", "notfound", "nosuchbucket"}:
                raise PortalOperationError(
                    f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}"
                ) from exc
            return _PortalServerAccessLoggingSnapshot(
                source_logging=source_logging,
                log_bucket=log_bucket,
                log_bucket_existed=False,
                log_bucket_policy=None,
                log_bucket_lifecycle=[],
            )
        except BotoCoreError as exc:
            raise PortalOperationError(
                f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}"
            ) from exc
        return _PortalServerAccessLoggingSnapshot(
            source_logging=source_logging,
            log_bucket=log_bucket,
            log_bucket_existed=True,
            log_bucket_policy=copy.deepcopy(
                s3_bucket_access.get_bucket_policy(
                    log_bucket,
                    access_key=access_key,
                    secret_key=secret_key,
                    **kwargs,
                )
            ),
            log_bucket_lifecycle=copy.deepcopy(
                s3_bucket_metadata.get_bucket_lifecycle(
                    log_bucket,
                    access_key=access_key,
                    secret_key=secret_key,
                    **kwargs,
                )
            ),
        )

    def _restore_portal_server_access_logging_state(
        self,
        account: S3Account,
        snapshot: _PortalServerAccessLoggingSnapshot,
    ) -> None:
        access_key, secret_key = self._account_credentials(account)
        kwargs = self._s3_client_kwargs(account)
        failures: list[str] = []
        for source_bucket, logging_config in snapshot.source_logging.items():
            try:
                s3_bucket_metadata.put_bucket_logging(
                    source_bucket,
                    logging_config=copy.deepcopy(logging_config),
                    access_key=access_key,
                    secret_key=secret_key,
                    **kwargs,
                )
            except Exception as exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to restore Server Access Logging on Portal bucket %s: %s",
                    source_bucket,
                    exc,
                )
                failures.append(f"logging:{source_bucket}")

        if snapshot.log_bucket_existed:
            try:
                self._restore_portal_server_access_log_bucket_policy(
                    account,
                    snapshot,
                    access_key=access_key,
                    secret_key=secret_key,
                    client_kwargs=kwargs,
                )
            except Exception as exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to restore policy on Portal access log bucket %s: %s",
                    snapshot.log_bucket,
                    exc,
                )
                failures.append(f"policy:{snapshot.log_bucket}")
            try:
                self._restore_portal_server_access_log_bucket_lifecycle(
                    snapshot,
                    access_key=access_key,
                    secret_key=secret_key,
                    client_kwargs=kwargs,
                )
            except Exception as exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to restore lifecycle on Portal access log bucket %s: %s",
                    snapshot.log_bucket,
                    exc,
                )
                failures.append(f"lifecycle:{snapshot.log_bucket}")
        else:
            try:
                self._delete_portal_server_access_log_compensation_bucket(
                    snapshot,
                    access_key=access_key,
                    secret_key=secret_key,
                    client_kwargs=kwargs,
                )
            except Exception as exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to delete newly created Portal access log bucket %s: %s",
                    snapshot.log_bucket,
                    exc,
                )
                failures.append(f"bucket:{snapshot.log_bucket}")

        if failures:
            raise PortalOperationError(
                "Unable to restore Portal Server Access Logging resources: "
                + ", ".join(failures)
            )

    def _restore_portal_server_access_log_bucket_policy(
        self,
        account: S3Account,
        snapshot: _PortalServerAccessLoggingSnapshot,
        *,
        access_key: str,
        secret_key: str,
        client_kwargs: dict,
    ) -> None:
        if snapshot.log_bucket_policy is None:
            s3_bucket_access.delete_bucket_policy(
                snapshot.log_bucket,
                access_key=access_key,
                secret_key=secret_key,
                **client_kwargs,
            )
            return
        if "raw" in snapshot.log_bucket_policy:
            self._portal_server_access_client(account).put_bucket_policy(
                Bucket=snapshot.log_bucket,
                Policy=str(snapshot.log_bucket_policy["raw"]),
            )
            return
        s3_bucket_access.put_bucket_policy(
            snapshot.log_bucket,
            policy=copy.deepcopy(snapshot.log_bucket_policy),
            access_key=access_key,
            secret_key=secret_key,
            **client_kwargs,
        )

    @staticmethod
    def _restore_portal_server_access_log_bucket_lifecycle(
        snapshot: _PortalServerAccessLoggingSnapshot,
        *,
        access_key: str,
        secret_key: str,
        client_kwargs: dict,
    ) -> None:
        if snapshot.log_bucket_lifecycle:
            s3_bucket_metadata.put_bucket_lifecycle(
                snapshot.log_bucket,
                rules=copy.deepcopy(snapshot.log_bucket_lifecycle),
                access_key=access_key,
                secret_key=secret_key,
                **client_kwargs,
            )
            return
        s3_bucket_metadata.delete_bucket_lifecycle(
            snapshot.log_bucket,
            access_key=access_key,
            secret_key=secret_key,
            **client_kwargs,
        )

    @staticmethod
    def _delete_portal_server_access_log_compensation_bucket(
        snapshot: _PortalServerAccessLoggingSnapshot,
        *,
        access_key: str,
        secret_key: str,
        client_kwargs: dict,
    ) -> None:
        try:
            s3_deletion.delete_empty_bucket(
                snapshot.log_bucket,
                access_key=access_key,
                secret_key=secret_key,
                **client_kwargs,
            )
        except s3_deletion.BucketNotEmptyError:
            s3_deletion.delete_bucket(
                snapshot.log_bucket,
                force=True,
                access_key=access_key,
                secret_key=secret_key,
                **client_kwargs,
            )

    def _portal_server_access_log_lifecycle_rules(self, portal_settings: PortalSettings) -> list[dict]:
        return [
            {
                "ID": PORTAL_SERVER_ACCESS_LOGGING_RETENTION_RULE_ID,
                "Status": "Enabled",
                "Prefix": SERVER_ACCESS_LOGGING_PREFIX_ROOT,
                "Expiration": {"Days": portal_settings.server_access_log_retention_days},
            }
        ]

    def _put_portal_server_access_log_lifecycle(
        self,
        account: S3Account,
        log_bucket: str,
        portal_settings: PortalSettings,
    ) -> None:
        access_key, secret_key = self._account_credentials(account)
        s3_bucket_metadata.put_bucket_lifecycle(
            log_bucket,
            rules=self._portal_server_access_log_lifecycle_rules(portal_settings),
            access_key=access_key,
            secret_key=secret_key,
            **self._s3_client_kwargs(account),
        )

    def _ensure_portal_server_access_log_bucket(
        self,
        account: S3Account,
        *,
        portal_settings: Optional[PortalSettings] = None,
    ) -> str:
        log_bucket = self._portal_server_access_log_bucket_name(account)
        client = self._portal_server_access_client(account)
        created = False
        try:
            client.head_bucket(Bucket=log_bucket)
        except ClientError as exc:
            code = aws_error_code(exc, lowercase=True)
            if code not in {"404", "notfound", "nosuchbucket"}:
                raise PortalOperationError(f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}") from exc
            access_key, secret_key = self._account_credentials(account)
            s3_client.create_bucket(
                log_bucket,
                access_key=access_key,
                secret_key=secret_key,
                **self._s3_client_kwargs(account),
            )
            created = True
        except BotoCoreError as exc:
            raise PortalOperationError(f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}") from exc
        if created:
            self._put_portal_server_access_log_lifecycle(
                account,
                log_bucket,
                portal_settings or self.get_effective_portal_settings(account),
            )
        return log_bucket

    def _portal_server_access_log_policy(
        self,
        account: S3Account,
        log_bucket: str,
        existing_policy: Optional[dict],
        *,
        remote_manager_principals: tuple[str, ...] = (),
    ) -> dict:
        if existing_policy is None:
            policy = {"Version": "2012-10-17", "Statement": []}
            statements = []
        else:
            if (
                not isinstance(existing_policy, dict)
                or "raw" in existing_policy
                or not isinstance(existing_policy.get("Statement"), (dict, list))
            ):
                raise PortalOperationError(
                    f"Unable to read existing bucket policy statements on Portal access log bucket '{log_bucket}'."
                )
            policy = copy.deepcopy(existing_policy)
            statements = policy["Statement"]
            if not isinstance(statements, list):
                statements = [statements]
            if any(not isinstance(statement, dict) for statement in statements):
                raise PortalOperationError(
                    f"Unable to read existing bucket policy statements on Portal access log bucket '{log_bucket}'."
                )
        managed_sids = {
            PORTAL_SERVER_ACCESS_LOGGING_SID,
            PORTAL_SERVER_ACCESS_LOGGING_MANAGER_DENY_SID,
        }
        filtered = [
            stmt
            for stmt in statements
            if not (isinstance(stmt, dict) and stmt.get("Sid") in managed_sids)
        ]
        log_bucket_arn = self._bucket_arns(log_bucket, account)[0]
        tenant = account.rgw_tenant
        source_arn = f"arn:aws:s3::{tenant}:*" if tenant else "arn:aws:s3:::*"
        filtered.append(
            {
                "Sid": PORTAL_SERVER_ACCESS_LOGGING_SID,
                "Effect": "Allow",
                "Principal": {"Service": "logging.s3.amazonaws.com"},
                "Action": "s3:PutObject",
                "Resource": f"{log_bucket_arn}/{SERVER_ACCESS_LOGGING_PREFIX_ROOT}*",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": self._portal_server_access_source_account_id(account)},
                    "ArnLike": {"aws:SourceArn": source_arn},
                },
            }
        )
        manager_principals = sorted({
            *self._portal_manager_principal_arns(account),
            *remote_manager_principals,
        })
        if manager_principals:
            filtered.append(
                {
                    "Sid": PORTAL_SERVER_ACCESS_LOGGING_MANAGER_DENY_SID,
                    "Effect": "Deny",
                    "Principal": {"AWS": manager_principals},
                    "Action": "s3:*",
                    "Resource": self._bucket_arns(log_bucket, account),
                }
            )
        policy["Statement"] = filtered
        if "Version" not in policy:
            policy["Version"] = "2012-10-17"
        return policy

    def _ensure_portal_server_access_log_bucket_policy(self, account: S3Account, log_bucket: str) -> None:
        access_key, secret_key = self._account_credentials(account)
        kwargs = self._s3_client_kwargs(account)
        existing_policy = s3_bucket_access.get_bucket_policy(
            log_bucket,
            access_key=access_key,
            secret_key=secret_key,
            **kwargs,
        )
        # A role transaction may have changed several local grants while
        # their remote group memberships are being reconciled one at a time.
        # Do not remove the technical-bucket Deny from an identity that still
        # receives account-wide access through the managed manager group.
        iam = self._get_iam_service(account)
        remote_manager_principals: set[str] = set()
        if iam.get_group_inline_policy(self._manager_group_name, self._manager_group_policy_name) is not None:
            for member in iam.list_group_users(self._manager_group_name):
                remote_manager_principals.update(
                    self._portal_iam_principal_arns(account, member.name, member.arn)
                )
        policy = self._portal_server_access_log_policy(
            account, log_bucket, existing_policy,
            remote_manager_principals=tuple(remote_manager_principals),
        )
        s3_bucket_access.put_bucket_policy(
            log_bucket,
            policy=policy,
            access_key=access_key,
            secret_key=secret_key,
            **kwargs,
        )

    def _sync_portal_server_access_log_bucket_policy_if_present(self, account: S3Account) -> None:
        log_bucket = self._portal_server_access_log_bucket_name(account)
        client = self._portal_server_access_client(account)
        try:
            client.head_bucket(Bucket=log_bucket)
        except ClientError as exc:
            code = aws_error_code(exc, lowercase=True)
            if code in {"404", "notfound", "nosuchbucket"}:
                return
            raise PortalOperationError(f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}") from exc
        except BotoCoreError as exc:
            raise PortalOperationError(f"Unable to inspect Portal access log bucket '{log_bucket}': {exc}") from exc
        self._ensure_portal_server_access_log_bucket_policy(account, log_bucket)

    def _put_portal_server_access_logging(self, account: S3Account, source_bucket: str, log_bucket: str) -> None:
        if source_bucket == log_bucket:
            return
        access_key, secret_key = self._account_credentials(account)
        s3_bucket_metadata.put_bucket_logging(
            source_bucket,
            logging_config={
                "TargetBucket": log_bucket,
                "TargetPrefix": self._portal_server_access_log_source_prefix(source_bucket),
            },
            access_key=access_key,
            secret_key=secret_key,
            **self._s3_client_kwargs(account),
        )

    def _delete_managed_portal_server_access_logging(self, account: S3Account, source_bucket: str) -> bool:
        access_key, secret_key = self._account_credentials(account)
        kwargs = self._s3_client_kwargs(account)
        log_bucket = self._portal_server_access_log_bucket_name(account)
        current = s3_bucket_metadata.get_bucket_logging(
            source_bucket,
            access_key=access_key,
            secret_key=secret_key,
            **kwargs,
        )
        if not current:
            return False
        target_bucket = str(current.get("target_bucket") or "")
        target_prefix = str(current.get("target_prefix") or "")
        if target_bucket != log_bucket or not target_prefix.startswith(SERVER_ACCESS_LOGGING_PREFIX_ROOT):
            logger.info(
                "Skipping unmanaged Portal Server Access Logging config on %s: target=%s prefix=%s",
                source_bucket,
                target_bucket,
                target_prefix,
            )
            return False
        s3_bucket_metadata.put_bucket_logging(
            source_bucket,
            logging_config=None,
            access_key=access_key,
            secret_key=secret_key,
            **kwargs,
        )
        return True

    def sync_storage_space_server_access_logging(
        self,
        account: S3Account,
        source_bucket: str,
        *,
        portal_settings: Optional[PortalSettings] = None,
    ) -> None:
        effective = portal_settings or self.get_effective_portal_settings(account)
        if not effective.server_access_logging_enabled:
            return
        log_bucket = self._ensure_portal_server_access_log_bucket(account, portal_settings=effective)
        self._ensure_portal_server_access_log_bucket_policy(account, log_bucket)
        self._put_portal_server_access_logging(account, source_bucket, log_bucket)

    def _apply_portal_server_access_logging_reconcile(
        self,
        account: S3Account,
        *,
        portal_settings: PortalSettings,
        source_buckets: list[str],
    ) -> dict[str, int]:
        summary = {"enabled": 0, "disabled": 0, "skipped": 0}
        if not source_buckets:
            return summary
        if portal_settings.server_access_logging_enabled:
            log_bucket = self._ensure_portal_server_access_log_bucket(
                account,
                portal_settings=portal_settings,
            )
            self._ensure_portal_server_access_log_bucket_policy(account, log_bucket)
            for source_bucket in source_buckets:
                if source_bucket == log_bucket:
                    summary["skipped"] += 1
                    continue
                self._put_portal_server_access_logging(account, source_bucket, log_bucket)
                summary["enabled"] += 1
            return summary
        for source_bucket in source_buckets:
            if self._delete_managed_portal_server_access_logging(account, source_bucket):
                summary["disabled"] += 1
            else:
                summary["skipped"] += 1
        return summary

    def reconcile_portal_server_access_logging(
        self,
        account: S3Account,
        *,
        portal_settings: Optional[PortalSettings] = None,
    ) -> dict[str, int]:
        effective = portal_settings or self.get_effective_portal_settings(account)
        snapshot = self._capture_portal_server_access_logging_state(account)
        if snapshot is None:
            return {"enabled": 0, "disabled": 0, "skipped": 0}
        try:
            return self._apply_portal_server_access_logging_reconcile(
                account,
                portal_settings=effective,
                source_buckets=list(snapshot.source_logging),
            )
        except Exception as exc:
            try:
                self._restore_portal_server_access_logging_state(account, snapshot)
            except Exception as rollback_exc:  # pragma: no cover - defensive remote failure
                raise PortalOperationError(
                    "Unable to reconcile Portal Server Access Logging. "
                    "Remote rollback also failed."
                ) from exc
            raise

    def reconcile_all_portal_server_access_logging(self, base_settings: PortalSettings) -> dict[str, int]:
        account_ids = [
            account_id
            for account_id in self.db.scalars(
                select(PortalStorageSpaceMetadata.account_id).distinct()
            ).all()
            if account_id is not None
        ]
        summary = {"accounts": 0, "enabled": 0, "disabled": 0, "skipped": 0}
        if not account_ids:
            return summary
        accounts = self.db.scalars(
            select(S3Account).where(S3Account.id.in_(account_ids))
        ).all()
        failures: list[tuple[str, Exception]] = []
        for account in accounts:
            effective = self.get_effective_portal_settings(account, base_settings=base_settings)
            try:
                result = self.reconcile_portal_server_access_logging(account, portal_settings=effective)
            except Exception as exc:
                failures.append((str(account.name or account.id), exc))
                continue
            summary["accounts"] += 1
            summary["enabled"] += result["enabled"]
            summary["disabled"] += result["disabled"]
            summary["skipped"] += result["skipped"]
        if failures:
            raise PortalServerAccessLoggingReconcileError(failures) from failures[0][1]
        return summary
