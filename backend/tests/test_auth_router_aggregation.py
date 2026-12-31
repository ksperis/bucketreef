# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from app.routers import (
    auth,
    auth_api_tokens,
    auth_ldap,
    auth_local,
    auth_mfa,
    auth_oidc,
    auth_identity_link,
    auth_password_reset,
    auth_s3,
    auth_sessions,
)


def test_auth_router_aggregates_each_authentication_domain() -> None:
    feature_routers = (
        auth_local.router,
        auth_ldap.router,
        auth_s3.router,
        auth_oidc.router,
        auth_identity_link.router,
        auth_password_reset.router,
        auth_mfa.router,
        auth_sessions.router,
    )
    included_routers = tuple(route.original_router for route in auth.router.routes)

    assert included_routers == feature_routers
    assert sum(len(router.routes) for router in feature_routers) == 42
    assert any(route.path == "/invitations/accept" for route in auth_local.router.routes)
    assert any(route.path == "/password-reset/request" for route in auth_password_reset.router.routes)


def test_admin_control_plane_auth_routes_are_kept_separate() -> None:
    assert len(auth_api_tokens.router.routes) == 3
    assert len(auth_local.bootstrap_router.routes) == 2
