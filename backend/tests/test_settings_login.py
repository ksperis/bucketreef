# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from types import SimpleNamespace

from app.db import StorageEndpoint
from app.core.domain_enums import StorageProvider
from tests.storage_endpoint_features import persisted_endpoint_features


def test_login_settings_endpoints_are_sorted_by_name_case_insensitive(client, db_session, monkeypatch):
    db_session.add_all(
        [
            StorageEndpoint(
                name="Zulu",
                endpoint_url="https://zulu.example.test",
                provider=StorageProvider.CEPH.value,
                features=persisted_endpoint_features(),
                is_default=True,
                is_editable=True,
            ),
            StorageEndpoint(
                name="alpha",
                endpoint_url="https://alpha.example.test",
                provider=StorageProvider.CEPH.value,
                features=persisted_endpoint_features(),
                is_default=False,
                is_editable=True,
            ),
            StorageEndpoint(
                name="Beta",
                endpoint_url="https://beta.example.test",
                provider=StorageProvider.CEPH.value,
                features=persisted_endpoint_features(),
                is_default=False,
                is_editable=True,
            ),
        ]
    )
    db_session.commit()

    monkeypatch.setattr(
        "app.routers.settings.load_app_settings_for_db",
        lambda _db: SimpleNamespace(
            general=SimpleNamespace(
                allow_login_access_keys=False,
                allow_login_endpoint_list=True,
                allow_login_custom_endpoint=False,
                allow_public_password_reset_request=False,
            ),
            branding=SimpleNamespace(login_logo_url=None),
        ),
    )

    response = client.get("/api/settings/login")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [endpoint["name"] for endpoint in payload["endpoints"]] == ["alpha", "Beta", "Zulu"]
    assert payload["endpoints"][0]["is_default"] is False


def test_login_settings_expose_the_public_password_reset_switch(client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.settings.load_app_settings_for_db",
        lambda _db: SimpleNamespace(
            general=SimpleNamespace(
                allow_login_access_keys=False,
                allow_login_endpoint_list=False,
                allow_login_custom_endpoint=False,
                allow_public_password_reset_request=True,
            ),
            branding=SimpleNamespace(login_logo_url=None),
        ),
    )

    response = client.get("/api/settings/login")

    assert response.status_code == 200, response.text
    assert response.json()["allow_password_reset_request"] is True


def test_login_settings_uses_configured_endpoint_when_catalog_is_empty(client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.settings.load_app_settings_for_db",
        lambda _db: SimpleNamespace(
            general=SimpleNamespace(
                allow_login_access_keys=True,
                allow_login_endpoint_list=False,
                allow_login_custom_endpoint=True,
                allow_public_password_reset_request=False,
            ),
            branding=SimpleNamespace(login_logo_url=None),
        ),
    )
    monkeypatch.setattr(
        "app.routers.settings.configured_s3_endpoint",
        lambda: "https://configured.example.test",
    )

    response = client.get("/api/settings/login")

    assert response.status_code == 200, response.text
    assert response.json()["default_endpoint_url"] == "https://configured.example.test"
