# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import Field, field_validator, model_validator

from app.core.domain_enums import KeyRotationPhase
from app.models.base import ApiModel


class KeyRotationType(str, Enum):
    ENDPOINT_ADMIN = "endpoint_admin"
    ENDPOINT_SUPERVISION = "endpoint_supervision"
    ENDPOINT_RUNTIME = "endpoint_runtime"
    ACCOUNT = "account"
    S3_USER = "s3_user"
    CEPH_ADMIN = "ceph_admin"
    MANAGED_PRIVATE_ACCESS = "managed_private_access"


KeyRotationTargetType = Literal["endpoint", "account", "s3_user", "managed_private_access"]
KeyRotationResultStatus = Literal["rotated", "failed", "skipped"]


class KeyRotationRequest(ApiModel):
    endpoint_ids: list[int] = Field(default_factory=list, min_length=1)
    key_types: list[KeyRotationType] = Field(default_factory=list, min_length=1)
    deactivate_only: bool = False

    @model_validator(mode="after")
    def validate_retirement_mode(self):
        if self.deactivate_only and any(kind in self.key_types for kind in (
            KeyRotationType.ENDPOINT_RUNTIME, KeyRotationType.ENDPOINT_SUPERVISION
        )):
            raise ValueError("Managed technical identities require delete mode.")
        return self

    @field_validator("endpoint_ids")
    @classmethod
    def normalize_endpoint_ids(cls, value: list[int]) -> list[int]:
        normalized: list[int] = []
        for item in value:
            endpoint_id = int(item)
            if endpoint_id <= 0:
                raise ValueError("endpoint_ids must only contain positive integers")
            if endpoint_id not in normalized:
                normalized.append(endpoint_id)
        return normalized

    @field_validator("key_types")
    @classmethod
    def normalize_key_types(cls, value: list[KeyRotationType]) -> list[KeyRotationType]:
        normalized: list[KeyRotationType] = []
        for item in value:
            if item not in normalized:
                normalized.append(item)
        return normalized


class KeyRotationResultItem(ApiModel):
    endpoint_id: int
    endpoint_name: str
    key_type: KeyRotationType
    target_type: KeyRotationTargetType
    target_id: Optional[str]
    target_label: Optional[str]
    status: KeyRotationResultStatus
    message: Optional[str]
    rotation_pending: bool
    rotation_phase: Optional[KeyRotationPhase]
    old_access_key: Optional[str]
    new_access_key: Optional[str]


class KeyRotationSummary(ApiModel):
    total: int
    rotated: int
    failed: int
    skipped: int
    deleted_old_keys: int
    disabled_old_keys: int


class KeyRotationResponse(ApiModel):
    mode: Literal["delete_old_keys", "deactivate_old_keys"]
    summary: KeyRotationSummary
    results: list[KeyRotationResultItem]
