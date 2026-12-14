# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy.orm import Session

from app.db import User
from app.models.bucket import Bucket, ManagerBucketListItem
from app.services import app_settings_service
from app.services.access_context_contracts import ManagerActor
from app.services.portal_access_service import resolve_portal_account_access
from app.services.portal_service import PortalService
from app.services.manager_managed_buckets import managed_bucket_sources
from app.services.s3_execution_context import S3ExecutionContext


def build_manager_bucket_listing(
    db: Session,
    actor: ManagerActor,
    context: S3ExecutionContext,
    buckets: list[Bucket],
) -> list[ManagerBucketListItem]:
    names = _portal_space_names(db, actor, context, buckets)
    sources = managed_bucket_sources(db, context, {bucket.name for bucket in buckets})
    return [
        ManagerBucketListItem(**bucket.model_dump(exclude={"management_source"}), portal_space_name=names.get(bucket.name), management_source=sources.get(bucket.name))
        for bucket in buckets
    ]


def _portal_space_names(
    db: Session,
    actor: ManagerActor,
    context: S3ExecutionContext,
    buckets: list[Bucket],
) -> dict[str, str]:
    if not buckets or not isinstance(actor, User) or context.context_kind != "account" or context.id is None:
        return {}
    if not app_settings_service.load_app_settings_for_db(db).general.portal_enabled:
        return {}
    try:
        access = resolve_portal_account_access(db, actor, context.id)
    except ValueError:
        return {}
    return PortalService(db).list_visible_storage_space_names(actor, access, {bucket.name for bucket in buckets})
