# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Remote credential provisioning for managed private access."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.orm import Session

from app.db import ManagedPrivateAccess
from app.models.managed_private_access import ManagedIAMPrivateAccessRequest
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessConflict,
    ManagedPrivateAccessError,
)
from app.services.managed_private_access_state_service import (
    ManagedPrivateAccessStateService,
)
from app.services.rgw_iam import RGWIAMService
from app.services.s3_user_key_management_service import S3UserKeyManagementService


_T = TypeVar("_T")


class ManagedPrivateAccessCredentialService:
    """Create remote credentials while checkpointing compensatable state."""

    def __init__(
        self,
        db: Session,
        *,
        state: ManagedPrivateAccessStateService | None = None,
    ) -> None:
        self.db = db
        self.state = state or ManagedPrivateAccessStateService(db)

    @staticmethod
    def _run_remote_mutation(
        operation: Callable[[], _T],
        checkpoint: Callable[[_T], None],
        rollback: Callable[[_T], None],
    ) -> _T:
        """Undo a successful remote mutation if its durable checkpoint fails."""
        result = operation()
        try:
            checkpoint(result)
        except Exception as checkpoint_error:
            try:
                rollback(result)
            except Exception as rollback_error:
                try:
                    checkpoint(result)
                except Exception:
                    try:
                        rollback(result)
                    except Exception as retry_rollback_error:
                        raise ManagedPrivateAccessError(
                            "A remote resource could not be checkpointed or removed after provisioning failed"
                        ) from retry_rollback_error
                    raise checkpoint_error
                raise ManagedPrivateAccessError(
                    "A remote resource could not be removed immediately. Cleanup was recorded for retry."
                ) from rollback_error
            raise
        return result

    def provision_iam(
        self,
        provisioning: ManagedPrivateAccess,
        iam: RGWIAMService,
        payload: ManagedIAMPrivateAccessRequest,
        *,
        username: str,
    ) -> tuple[str, str]:
        if iam.get_user(username) is not None:
            self.state.mark_failed(provisioning, "deterministic_remote_principal_exists")
            raise ManagedPrivateAccessConflict(
                "The deterministic IAM user already exists and is not linked to a known provisioning"
            )

        self._run_remote_mutation(
            lambda: iam.create_user(username, create_key=False),
            lambda _result: self.state.checkpoint(
                provisioning,
                created_remote_principal=True,
            ),
            lambda _result: iam.delete_user(username),
        )

        for group_name in payload.groups:
            self._run_remote_mutation(
                lambda group_name=group_name: iam.add_user_to_group(group_name, username),
                lambda _result, group_name=group_name: self.state.append_list_value(
                    provisioning,
                    "iam_groups",
                    group_name,
                ),
                lambda _result, group_name=group_name: iam.remove_user_from_group(
                    group_name,
                    username,
                ),
            )
        for policy_arn in payload.managed_policies:
            self._run_remote_mutation(
                lambda policy_arn=policy_arn: iam.attach_user_policy(username, policy_arn),
                lambda _result, policy_arn=policy_arn: self.state.append_list_value(
                    provisioning,
                    "iam_managed_policies",
                    policy_arn,
                ),
                lambda _result, policy_arn=policy_arn: iam.detach_user_policy(
                    username,
                    policy_arn,
                ),
            )
        for inline in payload.inline_policies:
            self._run_remote_mutation(
                lambda inline=inline: iam.put_user_inline_policy(
                    username,
                    inline.name,
                    inline.document,
                ),
                lambda _result, inline=inline: self.state.append_list_value(
                    provisioning,
                    "iam_inline_policy_names",
                    inline.name,
                ),
                lambda _result, inline=inline: iam.delete_user_inline_policy(
                    username,
                    inline.name,
                ),
            )

        key = self._run_remote_mutation(
            lambda: iam.create_access_key(username),
            lambda created_key: self.state.checkpoint(
                provisioning,
                access_key_id=created_key.access_key_id,
                created_access_key=True,
            ),
            lambda created_key: iam.delete_access_key(
                username,
                created_key.access_key_id,
            ),
        )
        if not key.access_key_id or not key.secret_access_key:
            raise ManagedPrivateAccessError(
                "RGW IAM did not return complete access credentials"
            )
        return key.access_key_id, key.secret_access_key

    def provision_rgw_user(
        self,
        provisioning: ManagedPrivateAccess,
        *,
        source_id: int,
    ) -> tuple[str, str]:
        keys = S3UserKeyManagementService(self.db)
        key = self._run_remote_mutation(
            lambda: keys.create_access_key_entry(source_id),
            lambda created_key: self.state.checkpoint(
                provisioning,
                access_key_id=created_key.access_key_id,
                created_access_key=True,
            ),
            lambda created_key: keys.delete_key(source_id, created_key.access_key_id),
        )
        return key.access_key_id, key.secret_access_key
