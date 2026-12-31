# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import logging
from contextlib import asynccontextmanager

from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from botocore.exceptions import ClientError
from sqlalchemy.exc import DatabaseError

from app.core.config import API_PREFIX, get_settings
from app.core.database import SessionLocal, engine, is_sqlite_malformed_database_error
from app.core.logging_security import configure_secure_logging
from app.core.runtime_surfaces import ceph_admin_only_runtime, runtime_surface_enabled
from app.services.database_initialization import init_db
from app.core.sensitive_data import sanitize_error_detail, sanitized_error_log_detail
from app.routers import (
    auth,
    auth_api_tokens,
    auth_local,
    browser as user_browser,
    settings as public_settings,
    users,
)
from app.routers import portal
from app.routers import portal_requests
from app.routers import execution_contexts
from app.routers import openstack
from app.routers.admin import openstack as admin_openstack
from app.services.keystone_client import OpenStackError
from app.routers import connections as user_connections
from app.routers.admin import s3_accounts as admin_s3_accounts
from app.routers.admin import audit as admin_audit
from app.routers.admin import access_audit as admin_access_audit
from app.routers.admin import stats as admin_stats
from app.routers.admin import cost as admin_cost
from app.routers.admin import usage_history as admin_usage_history
from app.routers.admin import usage_stats as admin_usage_stats
from app.routers.admin import users as admin_users
from app.routers.admin import groups as admin_groups
from app.routers.admin import organizations as admin_organizations
from app.routers import organizations
from app.routers.admin import s3_users as admin_s3_users
from app.routers.admin import s3_connections as admin_s3_connections
from app.routers.admin import tag_definitions as admin_tag_definitions
from app.routers.admin import storage_endpoints as admin_storage_endpoints
from app.routers.admin import settings as admin_settings
from app.routers.admin import key_rotation as admin_key_rotation
from app.routers.admin import onboarding as admin_onboarding
from app.routers.admin import healthchecks as admin_healthchecks
from app.routers.admin import portal_requests as admin_portal_requests
from app.routers.admin import identity_security as admin_identity_security
from app.routers.admin import navigation as admin_navigation
from app.routers.admin import production_readiness as admin_production_readiness
from app.routers.admin import webhooks as admin_webhooks
from app.routers.ceph_admin import endpoints as ceph_admin_endpoints
from app.routers.ceph_admin import accounts as ceph_admin_accounts
from app.routers.ceph_admin import account_profiles as ceph_admin_account_profiles
from app.routers.ceph_admin import users as ceph_admin_users
from app.routers.ceph_admin import user_profiles as ceph_admin_user_profiles
from app.routers.ceph_admin import buckets as ceph_admin_buckets
from app.routers.ceph_admin import bucket_ui_tags as ceph_admin_bucket_ui_tags
from app.routers.ceph_admin import integrity as ceph_admin_integrity
from app.routers.ceph_admin import purge as ceph_admin_purge
from app.routers.ceph_admin import usage_stats as ceph_admin_usage_stats
from app.routers.ceph_admin import metrics as ceph_admin_metrics
from app.routers.ceph_admin import admin_ops as ceph_admin_admin_ops
from app.routers.ceph_admin import multisite as ceph_admin_multisite
from app.routers.storage_ops import summary as storage_ops_summary
from app.routers.storage_ops import buckets as storage_ops_buckets
from app.routers.storage_ops import bucket_ui_tags as storage_ops_bucket_ui_tags
from app.routers.storage_ops import integrity as storage_ops_integrity
from app.routers.storage_ops import purge as storage_ops_purge
from app.routers.storage_ops import usage_stats as storage_ops_usage_stats
from app.routers.internal import cost_collect as internal_cost
from app.routers.internal import bucket_usage_stats as internal_bucket_usage_stats
from app.routers.internal import healthchecks as internal_healthchecks
from app.routers.internal import history_retention as internal_history_retention
from app.routers.internal import quota_monitor as internal_quota_monitor
from app.routers.internal import usage_history as internal_usage_history
from app.routers.internal import user_notifications as internal_user_notifications
from app.routers.internal import access_key_expirations as internal_access_key_expirations
from app.routers.internal import auth_sessions as internal_auth_sessions
from app.routers.manager import activity as manager_activity
from app.routers.manager import buckets as manager_buckets
from app.routers.manager import context as manager_context
from app.routers.manager import cost as manager_cost
from app.routers.manager import ceph_keys as manager_ceph_keys
from app.routers.manager import private_access as manager_private_access
from app.routers.manager import feature_rules as manager_feature_rules
from app.routers.manager import iam_groups, iam_roles, iam_users
from app.routers.manager import iam_overview
from app.routers.manager import objects as manager_objects
from app.routers.manager import iam_policies as manager_iam_policies
from app.routers.manager import topics as manager_topics
from app.routers.manager import stats as manager_stats
from app.routers.manager import migrations as manager_migrations
from app.routers.manager import integrity as manager_integrity
from app.routers.manager import purge as manager_purge
from app.routers.manager import usage_stats as manager_usage_stats
from app.services.bucket_migration.worker import get_bucket_migration_worker
from app.services.webhook_service import webhook_dispatcher_enabled
from app.services.webhook_worker import get_webhook_delivery_worker
from app.services.app_settings_service import load_app_settings_for_db
from app.services.deployment_check_models import DeploymentCheckFinding
from app.services.deployment_checks import run_deployment_checks, startup_blocking_findings
from app.routers.dependencies import (
    require_browser_enabled,
    require_ceph_admin_enabled,
    require_managed_rgw_users_enabled,
    require_manager_context_enabled,
    require_manager_enabled,
    require_openstack_enabled,
    require_portal_enabled,
    require_private_s3_connections_enabled,
    require_shared_s3_connections_enabled,
    require_storage_ops_enabled,
)
from app.routers.dependencies_internal.execution_surface import (
    ExecutionSurface,
    declare_execution_surface,
)
from app.utils.aws_errors import aws_error_code

settings = get_settings()

configure_secure_logging(level=settings.log_level)
for noisy_logger in ("boto3", "botocore", "s3transfer", "urllib3"):
    logging.getLogger(noisy_logger).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _raise_for_startup_blockers(findings: list[DeploymentCheckFinding]) -> None:
    blockers = startup_blocking_findings(findings)
    if blockers:
        codes = ", ".join(finding.code for finding in blockers)
        raise RuntimeError(
            "Startup blocked by deployment security checks: "
            f"{codes}. See https://docs.bucketreef.ksperis.com/admin/en/operations/production-checks/."
        )


def _run_pre_database_startup_checks() -> None:
    findings = run_deployment_checks(
        settings,
        app_settings=None,
        include_manual=False,
        phase="pre-database",
    )
    _raise_for_startup_blockers(findings)


def _run_startup_deployment_checks() -> None:
    with SessionLocal() as db:
        app_settings = load_app_settings_for_db(db)
        findings = run_deployment_checks(
            settings,
            app_settings=app_settings,
            db=db,
            include_manual=False,
        )

    _raise_for_startup_blockers(findings)

    for finding in findings:
        if finding.result != "fail":
            continue
        message = "%s [%s]: %s (%s)"
        args = (finding.label, finding.code, finding.message, finding.documentation_url)
        if finding.severity in {"blocker", "critical"}:
            logger.error(message, *args)
        else:
            logger.warning(message, *args)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _run_pre_database_startup_checks()
    init_db(engine, SessionLocal)
    _run_startup_deployment_checks()
    worker = None
    webhook_worker = None
    if settings.bucket_migration_worker_enabled:
        worker = get_bucket_migration_worker(SessionLocal)
        worker.start()
    if webhook_dispatcher_enabled(settings):
        webhook_worker = get_webhook_delivery_worker(SessionLocal)
        webhook_worker.start()
    try:
        yield
    finally:
        if worker:
            worker.stop()
        if webhook_worker:
            webhook_worker.stop()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=[
        "Accept",
        "Content-Type",
        "X-BucketReef-Bootstrap-Token",
        "X-CSRF-Token",
        "X-Request-ID",
        "X-S3-Workspace",
    ],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    has_ui_auth_cookie = any(
        request.cookies.get(name)
        for name in (
            settings.access_token_cookie_name,
            settings.refresh_token_cookie_name,
            settings.pre_auth_cookie_name,
        )
    )
    if has_ui_auth_cookie and request.headers.get("authorization"):
        response = JSONResponse(
            status_code=400,
            content={"detail": "Cookie and Bearer authentication cannot be combined"},
        )
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = settings.content_security_policy
    response.headers["X-Frame-Options"] = "DENY"
    if settings.app_env == "production":
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    if request.url.path.startswith(f"{API_PREFIX}/auth") or request.url.path == f"{API_PREFIX}/browser/direct-transfer-policy":
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/health")
def health_check():
    return {"status": "ok"}


# API routers
app.include_router(auth.router, prefix=API_PREFIX)

@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    route_path = getattr(request.scope.get("route"), "path", "")
    if route_path.endswith(("/invitations", "/invitations/accept", "/invitation/resend", "/invitation/revoke")):
        return JSONResponse(
            status_code=422, content={"detail": {"code": "invitation_invalid_request"}},
            headers={"Cache-Control": "no-store"},
        )
    if route_path.endswith(("/password-reset", "/password-reset/request", "/password-reset/accept", "/password-reset/revoke")):
        return JSONResponse(
            status_code=422, content={"detail": {"code": "password_reset_invalid_request"}},
            headers={"Cache-Control": "no-store"},
        )
    if request.url.path.startswith(f"{API_PREFIX}/me/openstack") or request.url.path.startswith(f"{API_PREFIX}/admin/openstack-clouds"):
        errors = [{key: error[key] for key in ("loc", "msg", "type") if key in error} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors}, headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, exc)

@app.exception_handler(OpenStackError)
async def openstack_error_handler(request: Request, exc: OpenStackError):
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}, headers={"Cache-Control": "no-store"})

app.include_router(users.router, prefix=API_PREFIX)
app.include_router(public_settings.router, prefix=API_PREFIX)
if runtime_surface_enabled(settings, "admin"):
    app.include_router(auth_api_tokens.router, prefix=f"{API_PREFIX}/auth", tags=["auth"])
if runtime_surface_enabled(settings, "admin") or ceph_admin_only_runtime(settings):
    app.include_router(auth_local.bootstrap_router, prefix=f"{API_PREFIX}/auth", tags=["auth"])
if runtime_surface_enabled(settings, "organization"):
    app.include_router(organizations.router, prefix=API_PREFIX)
if any(runtime_surface_enabled(settings, surface) for surface in ("manager", "portal", "browser", "organization")):
    app.include_router(execution_contexts.workspace_access_router, prefix=API_PREFIX)
if any(
    runtime_surface_enabled(settings, surface)
    for surface in ("manager", "portal", "browser")
):
    app.include_router(execution_contexts.router, prefix=API_PREFIX)
    app.include_router(user_connections.managed_access_router, prefix=API_PREFIX)
    app.include_router(
        user_connections.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_private_s3_connections_enabled)],
    )
    app.include_router(
        openstack.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_openstack_enabled)],
    )
if runtime_surface_enabled(settings, "admin"):
    app.include_router(admin_access_audit.router, prefix=API_PREFIX)
    app.include_router(admin_s3_accounts.router, prefix=API_PREFIX)
    app.include_router(
        admin_s3_users.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_managed_rgw_users_enabled)],
    )
    app.include_router(
        admin_s3_connections.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_shared_s3_connections_enabled)],
    )
    app.include_router(admin_tag_definitions.router, prefix=API_PREFIX)
    app.include_router(admin_audit.router, prefix=API_PREFIX)
    app.include_router(admin_stats.router, prefix=API_PREFIX)
    app.include_router(admin_cost.router, prefix=API_PREFIX)
    app.include_router(admin_usage_history.router, prefix=API_PREFIX)
    app.include_router(admin_usage_stats.router, prefix=API_PREFIX)
    app.include_router(admin_users.router, prefix=API_PREFIX)
    app.include_router(admin_groups.router, prefix=API_PREFIX)
    app.include_router(admin_organizations.router, prefix=API_PREFIX)
    app.include_router(admin_storage_endpoints.router, prefix=API_PREFIX)
    app.include_router(admin_settings.router, prefix=API_PREFIX)
    app.include_router(
        admin_openstack.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_openstack_enabled)],
    )
    app.include_router(admin_key_rotation.router, prefix=API_PREFIX)
    app.include_router(admin_onboarding.router, prefix=API_PREFIX)
    app.include_router(admin_healthchecks.router, prefix=API_PREFIX)
    app.include_router(admin_portal_requests.router, prefix=API_PREFIX)
    app.include_router(admin_identity_security.router, prefix=API_PREFIX)
    app.include_router(admin_navigation.router, prefix=API_PREFIX)
    app.include_router(admin_production_readiness.router, prefix=API_PREFIX)
    app.include_router(admin_webhooks.router, prefix=API_PREFIX)
if runtime_surface_enabled(settings, "ceph_admin"):
    app.include_router(ceph_admin_multisite.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_endpoints.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_accounts.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(
        ceph_admin_account_profiles.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_ceph_admin_enabled)],
    )
    app.include_router(ceph_admin_users.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(
        ceph_admin_user_profiles.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_ceph_admin_enabled)],
    )
    app.include_router(ceph_admin_buckets.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_bucket_ui_tags.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_integrity.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_purge.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_usage_stats.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_metrics.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])
    app.include_router(ceph_admin_admin_ops.router, prefix=API_PREFIX, dependencies=[Depends(require_ceph_admin_enabled)])

if runtime_surface_enabled(settings, "storage_ops"):
    storage_ops_dependencies = [
        Depends(declare_execution_surface(ExecutionSurface.MANAGER, storage_ops=True)),
        Depends(require_storage_ops_enabled),
    ]
    app.include_router(storage_ops_summary.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
    app.include_router(storage_ops_buckets.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
    app.include_router(storage_ops_bucket_ui_tags.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
    app.include_router(storage_ops_integrity.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
    app.include_router(storage_ops_purge.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
    app.include_router(storage_ops_usage_stats.router, prefix=API_PREFIX, dependencies=storage_ops_dependencies)
if settings.scheduled_jobs_enabled:
    app.include_router(internal_access_key_expirations.router, prefix=API_PREFIX)
    app.include_router(internal_auth_sessions.router, prefix=API_PREFIX)
    app.include_router(internal_cost.router, prefix=API_PREFIX)
    app.include_router(internal_bucket_usage_stats.router, prefix=API_PREFIX)
    app.include_router(internal_healthchecks.router, prefix=API_PREFIX)
    app.include_router(internal_history_retention.router, prefix=API_PREFIX)
    app.include_router(internal_quota_monitor.router, prefix=API_PREFIX)
    app.include_router(internal_usage_history.router, prefix=API_PREFIX)
    app.include_router(internal_user_notifications.router, prefix=API_PREFIX)
if runtime_surface_enabled(settings, "manager"):
    manager_surface_dependency = Depends(declare_execution_surface(ExecutionSurface.MANAGER))
    app.include_router(
        manager_context.router,
        prefix=API_PREFIX,
        dependencies=[
            manager_surface_dependency,
            Depends(require_manager_context_enabled),
        ],
    )
    app.include_router(
        manager_private_access.router,
        prefix=API_PREFIX,
        dependencies=[
            manager_surface_dependency,
            Depends(require_manager_enabled),
            Depends(require_private_s3_connections_enabled),
        ],
    )
    for manager_router in (
        manager_activity.router,
        manager_ceph_keys.router,
        manager_buckets.router,
        manager_feature_rules.router,
        iam_users.router,
        iam_groups.router,
        iam_roles.router,
        iam_overview.router,
        manager_objects.router,
        manager_iam_policies.router,
        manager_topics.router,
        manager_stats.router,
        manager_cost.router,
        manager_migrations.router,
        manager_integrity.router,
        manager_purge.router,
        manager_usage_stats.router,
    ):
        app.include_router(
            manager_router,
            prefix=API_PREFIX,
            dependencies=[
                manager_surface_dependency,
                Depends(require_manager_enabled),
            ],
        )

if runtime_surface_enabled(settings, "browser"):
    app.include_router(
        user_browser.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_browser_enabled)],
    )

if runtime_surface_enabled(settings, "portal"):
    app.include_router(
        portal.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_portal_enabled)],
    )
    app.include_router(
        portal_requests.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_portal_enabled)],
    )


@app.exception_handler(StarletteHTTPException)
async def log_http_exceptions(request: Request, exc: StarletteHTTPException):
    response_detail = sanitize_error_detail(exc.detail) if exc.status_code >= 500 else exc.detail
    if exc.status_code >= 500:
        cause = exc.__cause__
        while cause and not isinstance(cause, ClientError):
            cause = cause.__cause__
        error_code = None
        if isinstance(cause, ClientError):
            error_code = aws_error_code(cause)
        if error_code == "AccessDenied":
            logger.error(
                "Request %s %s responded with %s: %s",
                request.method,
                request.url.path,
                exc.status_code,
                sanitized_error_log_detail(response_detail),
            )
        else:
            logger.error(
                "Request %s %s responded with %s: %s (cause=%s)",
                request.method,
                request.url.path,
                exc.status_code,
                sanitized_error_log_detail(response_detail),
                type(exc.__cause__ or exc).__name__,
            )
    if response_detail != exc.detail:
        exc = StarletteHTTPException(status_code=exc.status_code, detail=response_detail, headers=exc.headers)
    return await fastapi_http_exception_handler(request, exc)


@app.exception_handler(DatabaseError)
async def handle_database_errors(request: Request, exc: DatabaseError):
    if is_sqlite_malformed_database_error(exc):
        logger.error(
            "Request %s %s failed because the SQLite database appears corrupted",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "SQLite database corruption detected. Stop the backend, back up the database files, "
                    "run `sqlite3 <db> 'PRAGMA integrity_check;'`, then restore from backup or rebuild "
                    "the database before retrying the migration."
                )
            },
        )
    logger.error(
        "Request %s %s failed with a database error",
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return JSONResponse(status_code=500, content={"detail": "Internal database error."})
