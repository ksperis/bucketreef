# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
import yaml


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
QUICKSTART = REPOSITORY_ROOT / "deploy/bundle/bucketreef-quickstart"
CONFIG_KEYS = (
    "BUCKETREEF_BIND_ADDRESS",
    "BUCKETREEF_BACKEND_PORT",
    "BUCKETREEF_FRONTEND_PORT",
    "PUBLIC_ORIGIN",
    "WEBAUTHN_ORIGIN",
    "WEBAUTHN_RP_ID",
    "CORS_ORIGINS",
    "ALLOWED_HOSTS",
)
SECRET_KEYS = (
    "UI_JWT_KEYS",
    "API_JWT_KEYS",
    "CREDENTIAL_KEYS",
    "INTERNAL_CRON_TOKEN",
)


_TEST_PORTS = iter(range(49152, 65536))


def _unused_test_port() -> int:
    for port in _TEST_PORTS:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("No unused TCP port is available for the QuickStart contract tests")


def _parse_env(path: Path) -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )


@pytest.fixture
def quickstart_runtime(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    workdir = tmp_path / "workspace"
    bin_dir = tmp_path / "bin"
    state_dir = tmp_path / "state"
    volume_source = tmp_path / "volume"
    for directory in (workdir, bin_dir, state_dir, volume_source):
        directory.mkdir()
    shutil.copy2(QUICKSTART, workdir / "quickstart")
    (workdir / "quickstart").chmod(0o755)
    (workdir / "VERSION").write_text("1.2.3\n")
    (workdir / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (volume_source / "app.db").write_bytes(b"sqlite fixture")

    docker = bin_dir / "docker"
    docker.write_text(
        r"""#!/usr/bin/env python3
import json, os, sys, tarfile
from pathlib import Path

args = sys.argv[1:]
env = os.environ
with open(env["FAKE_DOCKER_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
state_path = Path(env["FAKE_DOCKER_STATE"])
if state_path.exists():
    state = json.loads(state_path.read_text())
else:
    state = dict(project=env.get("FAKE_PROJECT", "bucketreef"),
                 directory=env["FAKE_CONTAINER_DIR"],
                 volume=env.get("FAKE_HAS_VOLUME", "1") == "1",
                 containers=env.get("FAKE_HAS_VOLUME", "1") == "1",
                 running=True, identifier="")

def save():
    state_path.write_text(json.dumps(state))

def argument(name):
    return args[args.index(name) + 1]

def project_matches():
    return f'label=com.docker.compose.project={state["project"]}' in args

volume_name = state["project"] + "_backend-data"
if args[0] == "info":
    if "--format" in args:
        print("fake-engine")
elif args[0] == "ps":
    if state["containers"] and project_matches():
        print(state["directory"] + "|")
elif args[:2] == ["volume", "ls"]:
    if state["volume"] and (project_matches() or f"name={volume_name}" in args):
        print(volume_name)
elif args[:2] == ["volume", "inspect"]:
    if not state["volume"] or args[-1] != volume_name:
        sys.exit(1)
    if "CreatedAt" in argument("--format"):
        print("2026-01-01T00:00:00Z")
    else:
        print(state["identifier"])
elif args[:2] == ["volume", "create"]:
    state.update(project=args[-1].removesuffix("_backend-data"), volume=True,
                 identifier=next(arg.split("=", 1)[1] for arg in args
                                 if arg.startswith("io.bucketreef.quickstart.installation=")))
    save()
elif args[:2] == ["volume", "rm"]:
    state.update(volume=False, identifier="")
    save()
elif args[0] == "run":
    source = Path(env["FAKE_VOLUME_SOURCE"])
    for arg in args:
        if arg.endswith(":/backup"):
            if env.get("FAKE_BACKUP_FAILURE") == "1":
                sys.exit(1)
            with tarfile.open(Path(arg.removesuffix(":/backup")) / "backend-data.tar", "w") as archive:
                archive.add(source, arcname=".")
            break
        if arg.endswith(":/backup:ro"):
            with tarfile.open(Path(arg.removesuffix(":/backup:ro")) / "backend-data.tar") as archive:
                archive.extractall(source)
            break
    else:
        sys.exit(1)
elif args[0] == "compose":
    if args[1] == "version":
        sys.exit(0)
    if env.get("CHECK_CALLER_OVERRIDES") == "1":
        assert not env.get("UI_JWT_KEYS") and not env.get("CREDENTIAL_KEYS")
        assert not env.get("BUCKETREEF_FRONTEND_PORT")
        assert env["BUCKETREEF_TAG"] == "1.2.3"
    tag = env["BUCKETREEF_TAG"]
    if "pull" in args and env.get("FAKE_PULL_FAILURE") == "1":
        sys.exit(1)
    if "up" in args:
        state.update(project=argument("--project-name"), directory=str(Path.cwd()),
                     volume=True, containers=True, running=True)
        save()
        if tag == env.get("FAKE_FAIL_TAG"):
            (Path(env["FAKE_VOLUME_SOURCE"]) / "app.db").write_bytes(b"failed migration")
    elif "stop" in args and "rm" not in args:
        state.update(running=False)
        save()
    elif "rm" in args:
        state.update(containers=False, running=False)
        save()
    elif "ps" in args:
        if "--status" in args and "--quiet" in args:
            service = args[-1]
            if service in ("backend", "frontend", "scheduler"):
                if state["running"] and env.get(f"FAKE_{service.upper()}_RUNNING", "1") == "1" and tag != env.get("FAKE_FAIL_TAG"):
                    print(service + "-id")
            elif state["running"]:
                print("backend-id")
        else:
            print("NAME STATUS\nbackend Up (healthy)\nfrontend Up (healthy)")
    elif "app.scripts.issue_first_admin_bootstrap" in args:
        mode = env.get("FAKE_BOOTSTRAP_MODE", "issue")
        if mode == "issue":
            print("Bootstrap URL: http://demo.local/setup/first-admin#token=secret")
            print("Expires at: 2030-01-01T00:00:00+00:00")
        elif mode == "existing":
            print("The database already contains users", file=sys.stderr)
            sys.exit(1)
        else:
            print("bootstrap failure", file=sys.stderr)
            sys.exit(1)
else:
    sys.exit(1)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)

    curl = bin_dir / "curl"
    curl.write_text(
        """#!/bin/sh
set -eu
url=''
for argument in "$@"; do url="$argument"; done
case "${FAKE_CURL_MODE:-healthy}" in
  unavailable) exit 22 ;;
  frontend-down)
    case "$url" in */setup/first-admin) exit 22 ;; esac
    ;;
esac
case "$url" in
  */api/auth/bootstrap/first-admin/status)
    printf '%s' '{"available":true}'
    ;;
esac
""",
        encoding="utf-8",
    )
    curl.chmod(0o755)

    openssl = bin_dir / "openssl"
    openssl.write_text(
        """#!/bin/sh
set -eu
if [ "$1" = dgst ]; then exec "$FAKE_REAL_OPENSSL" "$@"; fi
counter_file="$FAKE_OPENSSL_COUNTER"
counter=0
[ ! -f "$counter_file" ] || counter="$(sed -n '1p' "$counter_file")"
counter=$((counter + 1))
printf '%s\n' "$counter" > "$counter_file"
printf '%096d\n' "$counter"
""",
        encoding="utf-8",
    )
    openssl.chmod(0o755)

    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_DOCKER_LOG": str(state_dir / "docker.log"),
        "FAKE_DOCKER_STATE": str(state_dir / "docker-state.json"),
        "FAKE_CONTAINER_DIR": str(workdir),
        "FAKE_OPENSSL_COUNTER": str(state_dir / "openssl-counter"),
        "FAKE_REAL_OPENSSL": shutil.which("openssl"),
        "FAKE_VOLUME_SOURCE": str(volume_source),
        "QUICKSTART_HEALTH_TIMEOUT_SECONDS": "1",
    }
    return workdir, environment, state_dir / "docker.log"


def _write_environment(workdir: Path, **overrides: str) -> dict[str, str]:
    values = {
        "APP_ENV": "development",
        "UI_JWT_KEYS": '["old-ui"]',
        "API_JWT_KEYS": '["old-api"]',
        "CREDENTIAL_KEYS": '["old-credential"]',
        "INTERNAL_CRON_TOKEN": "old-cron",
        "BUCKETREEF_BIND_ADDRESS": "127.0.0.1",
        "BUCKETREEF_BACKEND_PORT": str(_unused_test_port()),
        "BUCKETREEF_FRONTEND_PORT": str(_unused_test_port()),
        "PUBLIC_ORIGIN": "http://demo.local",
        "WEBAUTHN_ORIGIN": "http://demo.local",
        "WEBAUTHN_RP_ID": "demo.local",
        "CORS_ORIGINS": '["http://demo.local"]',
        "ALLOWED_HOSTS": '["demo.local", "backend"]',
    }
    values.update(overrides)
    path = workdir / ".env"
    path.write_text(
        "".join(f"{key}={value}\n" for key, value in values.items()),
        encoding="utf-8",
    )
    path.chmod(0o600)
    return values


def _run(
    workdir: Path,
    environment: dict[str, str],
    *arguments: str,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(workdir / "quickstart"), *arguments],
        cwd=workdir,
        env=environment,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("service", ["BACKEND", "FRONTEND", "SCHEDULER"])
def test_start_uses_bundle_and_refuses_token_when_a_service_stops(quickstart_runtime, service):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)
    environment[f"FAKE_{service}_RUNNING"] = "0"

    result = _run(workdir, environment)

    assert result.returncode == 1
    assert "Backend, frontend or scheduler stopped before becoming ready" in result.stderr
    log = docker_log.read_text(encoding="utf-8")
    assert "up --detach --no-build backend frontend scheduler" in log
    assert "--profile operations" not in log
    assert "logs --tail 80 backend frontend scheduler" in log
    assert "issue_first_admin_bootstrap" not in log


def test_start_times_out_before_issuing_token(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)
    environment["FAKE_CURL_MODE"] = "unavailable"

    result = _run(workdir, environment)

    assert result.returncode == 1
    assert "did not become ready within 1 seconds" in result.stderr
    assert "issue_first_admin_bootstrap" not in docker_log.read_text(encoding="utf-8")


def test_rerun_is_idempotent_and_uses_public_origin_for_login(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir, PUBLIC_ORIGIN="https://bucketreef.example")
    environment["FAKE_BOOTSTRAP_MODE"] = "existing"

    result = _run(workdir, environment)

    assert result.returncode == 0
    assert "Sign in at https://bucketreef.example/login" in result.stdout
    assert "up --detach --no-build backend frontend scheduler" in docker_log.read_text(encoding="utf-8")


def test_status_reports_services_and_bootstrap_separately(quickstart_runtime):
    workdir, environment, _docker_log = quickstart_runtime
    _write_environment(workdir)

    result = _run(workdir, environment, "status")

    assert result.returncode == 0
    assert "Backend health: healthy" in result.stdout
    assert "Frontend health: healthy" in result.stdout
    assert "Scheduler: running" in result.stdout
    assert "First-administrator bootstrap: issued and available" in result.stdout


def test_status_reports_scheduler_failure_even_when_http_services_are_healthy(quickstart_runtime):
    workdir, environment, _docker_log = quickstart_runtime
    _write_environment(workdir)
    environment["FAKE_SCHEDULER_RUNNING"] = "0"

    result = _run(workdir, environment, "status")

    assert result.returncode == 0
    assert "Backend health: healthy" in result.stdout
    assert "Frontend health: healthy" in result.stdout
    assert "Scheduler: unavailable; scheduled operations will not run." in result.stdout


def test_logs_include_the_scheduler(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)

    result = _run(workdir, environment, "logs")

    assert result.returncode == 0
    assert "logs --tail 80 backend frontend scheduler" in docker_log.read_text()


def test_stop_is_idempotent_and_preserves_data(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)

    first = _run(workdir, environment, "stop")
    second = _run(workdir, environment, "stop")

    assert first.returncode == second.returncode == 0
    assert "Data and secrets were preserved" in first.stdout
    assert docker_log.read_text(encoding="utf-8").count(" stop") == 2


def test_reset_refuses_incorrect_confirmation_without_touching_volume(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)

    result = _run(workdir, environment, "reset", input_text="NO\n")

    assert result.returncode == 1
    assert "Reset cancelled" in result.stderr
    log = docker_log.read_text(encoding="utf-8")
    assert "volume rm" not in log
    assert " stop" not in log


def test_reset_preserves_network_config_rotates_secrets_and_verifies_backup(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    previous = _write_environment(workdir)

    result = _run(
        workdir,
        environment,
        "reset",
        input_text="RESET BUCKETREEF\n",
    )

    assert result.returncode == 0, result.stderr
    current = _parse_env(workdir / ".env")
    assert {key: current[key] for key in CONFIG_KEYS} == {
        key: previous[key] for key in CONFIG_KEYS
    }
    assert all(current[key] != previous[key] for key in SECRET_KEYS)
    assert len({current[key] for key in SECRET_KEYS}) == len(SECRET_KEYS)
    assert (workdir / ".env").stat().st_mode & 0o777 == 0o600

    backups = list((workdir / ".bucketreef-backups").iterdir())
    assert len(backups) == 1
    backup = backups[0]
    assert _parse_env(backup / ".env") == previous
    assert (backup / "backend-data.tar").stat().st_size > 0
    assert (backup / "backend-data.manifest").stat().st_size > 0
    assert (backup / "backend-data.sha256").stat().st_size > 0
    assert backup.stat().st_mode & 0o777 == 0o700
    log = docker_log.read_text(encoding="utf-8")
    assert "volume rm bucketreef_backend-data" in log
    assert "down --volumes" not in log


def test_compose_defaults_are_safe_and_services_have_healthchecks():
    for filename in ("compose.yaml", "deploy/bundle/compose.yaml"):
        payload = yaml.safe_load((REPOSITORY_ROOT / filename).read_text(encoding="utf-8"))
        services = payload["services"]

        assert "profiles" not in services["scheduler"]
        assert services["backend"]["ports"] == [
            "${BUCKETREEF_BIND_ADDRESS:-127.0.0.1}:${BUCKETREEF_BACKEND_PORT:-8000}:8000"
        ]
        assert services["frontend"]["ports"] == [
            "${BUCKETREEF_BIND_ADDRESS:-127.0.0.1}:${BUCKETREEF_FRONTEND_PORT:-8080}:8080"
        ]
        assert services["frontend"]["environment"]["CSP_CONNECT_SRC"] == (
            "${CSP_CONNECT_SRC:-'self'}"
        )
        assert services["frontend"]["environment"][
            "BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE"
        ] == "${BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE:-5g}"
        assert services["backend"]["healthcheck"]
        assert services["frontend"]["healthcheck"]
        assert services["backend"]["healthcheck"]["timeout"] == "${BUCKETREEF_HEALTHCHECK_TIMEOUT:-5s}"
        assert services["frontend"]["healthcheck"]["timeout"] == "${BUCKETREEF_HEALTHCHECK_TIMEOUT:-5s}"


def test_quickstart_runtime_material_is_ignored():
    gitignore = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env.*" in gitignore
    assert ".bucketreef-backups/" in gitignore


def test_existing_volume_without_keys_is_never_initialized(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    environment["FAKE_PROJECT"] = "bucketreef-quickstart"
    result = _run(workdir, environment)
    assert result.returncode == 1
    assert "resources already exist" in result.stderr
    assert not (workdir / ".env").exists()
    assert "up --detach" not in docker_log.read_text()


def test_new_install_generates_secrets_once_and_preserves_version(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    environment["FAKE_HAS_VOLUME"] = "0"
    result = _run(workdir, environment)
    assert result.returncode == 0, result.stderr
    previous = (workdir / ".env").read_bytes()
    assert len(set(_parse_env(workdir / ".env")[key] for key in SECRET_KEYS)) == 4
    assert _parse_env(workdir / ".env")["COMPOSE_PROJECT_NAME"] == "bucketreef-quickstart"
    assert _parse_env(workdir / ".env")["BUCKETREEF_TAG"] == "1.2.3"
    assert (workdir / ".env").stat().st_mode & 0o777 == 0o600
    assert _run(workdir, environment).returncode == 0
    assert (workdir / ".env").read_bytes() == previous
    assert "1.2.3" in _run(workdir, environment, "version").stdout
    assert "--build" not in docker_log.read_text()


def _candidate(workdir: Path, version: str = "1.2.4") -> Path:
    candidate = workdir.parent / "candidate"
    candidate.mkdir()
    shutil.copy2(QUICKSTART, candidate / "quickstart")
    (candidate / "VERSION").write_text(version + "\n")
    (candidate / "compose.yaml").write_text("services: {}\n")
    return candidate


def _upgrade(workdir, environment, candidate, legacy=None):
    legacy = legacy or workdir.parent / "legacy"
    return _run(candidate, environment, "__install", str(workdir), str(legacy), "true")


def test_upgrade_preserves_existing_project_environment_and_volume(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    previous = _write_environment(workdir)
    result = _upgrade(workdir, environment, _candidate(workdir))
    assert result.returncode == 0, result.stderr
    assert (workdir / "VERSION").read_text() == "1.2.4\n"
    current = _parse_env(workdir / ".env")
    assert {key: current[key] for key in previous} == previous
    assert current["COMPOSE_PROJECT_NAME"] == "bucketreef"
    assert current["BUCKETREEF_QUICKSTART_VOLUME_ID"].startswith("fake-engine/")
    backup = next((workdir.parent / ".bucketreef-upgrades").iterdir())
    assert (backup / "previous-bundle" / "VERSION").read_text() == "1.2.3\n"
    assert _parse_env(backup / ".env") == previous
    assert (backup / "backend-data.tar").stat().st_size > 0
    assert "volume rm" not in docker_log.read_text()
    assert _run(workdir, environment, "start").returncode == 0


def test_upgrade_of_dedicated_installation_preserves_environment_except_image_tag(quickstart_runtime):
    workdir, environment, _ = quickstart_runtime
    environment["FAKE_HAS_VOLUME"] = "0"
    assert _run(workdir, environment).returncode == 0
    previous = _parse_env(workdir / ".env")
    result = _upgrade(workdir, environment, _candidate(workdir))
    assert result.returncode == 0, result.stderr
    assert _parse_env(workdir / ".env") == {**previous, "BUCKETREEF_TAG": "1.2.4"}
    assert _run(workdir, environment, "start").returncode == 0


def test_upgrade_of_legacy_quickstart_preserves_project_and_configuration(quickstart_runtime):
    workdir, environment, _ = quickstart_runtime
    legacy = workdir.parent / "legacy"
    workdir.rename(legacy)
    previous = _write_environment(legacy)
    (legacy / ".env").rename(legacy / ".env.quickstart")
    (legacy / "compose.yaml").rename(legacy / "docker-compose.yml")
    environment.update(FAKE_PROJECT="bucketreef-quickstart", FAKE_CONTAINER_DIR=str(legacy))
    result = _upgrade(workdir, environment, _candidate(workdir), legacy)
    assert result.returncode == 0, result.stderr
    current = _parse_env(workdir / ".env")
    assert {key: current[key] for key in previous} == previous
    assert current["COMPOSE_PROJECT_NAME"] == "bucketreef-quickstart"
    assert _run(workdir, environment, "start").returncode == 0


def test_update_of_uninitialized_bundle_ignores_foreign_compose_project(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    environment["FAKE_CONTAINER_DIR"] = "/foreign/compose"
    result = _upgrade(workdir, environment, _candidate(workdir))
    assert result.returncode == 0, result.stderr
    assert (workdir / "VERSION").read_text() == "1.2.4\n"
    assert not (workdir / ".env").exists()
    assert " stop" not in docker_log.read_text()
    assert "volume rm" not in docker_log.read_text()


def test_upgrade_refuses_foreign_project_even_with_local_environment(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)
    environment["FAKE_CONTAINER_DIR"] = "/foreign/compose"
    result = _upgrade(workdir, environment, _candidate(workdir))
    assert result.returncode != 0
    assert "belongs to another installation" in result.stderr
    assert " stop" not in docker_log.read_text()
    assert (workdir / "VERSION").read_text() == "1.2.3\n"


@pytest.mark.parametrize("failure", ["FAKE_PULL_FAILURE", "FAKE_BACKUP_FAILURE", "FAKE_FAIL_TAG"])
def test_failed_upgrade_preserves_or_restores_old_release_and_data(quickstart_runtime, failure):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)
    previous = (workdir / ".env").read_bytes()
    environment[failure] = "1.2.4" if failure == "FAKE_FAIL_TAG" else "1"
    result = _upgrade(workdir, environment, _candidate(workdir))
    assert result.returncode != 0
    assert (workdir / "VERSION").read_text() == "1.2.3\n", result.stderr
    assert (workdir / ".env").read_bytes() == previous
    assert (Path(environment["FAKE_VOLUME_SOURCE"]) / "app.db").read_bytes() == b"sqlite fixture"
    assert not workdir.with_name(workdir.name + ".lock").exists(), result.stderr
    if failure in {"FAKE_BACKUP_FAILURE", "FAKE_FAIL_TAG"}:
        assert "Previous release 1.2.3 restarted" in result.stderr
    if failure == "FAKE_FAIL_TAG":
        assert ":/backup:ro" in docker_log.read_text()
    elif failure == "FAKE_PULL_FAILURE":
        assert " stop" not in docker_log.read_text()


def test_command_uses_bundle_directory_from_any_cwd(quickstart_runtime, tmp_path):
    workdir, environment, _docker_log = quickstart_runtime
    _write_environment(workdir)
    result = subprocess.run([str(workdir / "quickstart"), "status"], cwd=tmp_path, env=environment, text=True, capture_output=True)
    assert result.returncode == 0
    assert "Backend health: healthy" in result.stdout


def test_caller_environment_cannot_replace_installed_keys_ports_or_version(quickstart_runtime):
    workdir, environment, _docker_log = quickstart_runtime
    _write_environment(workdir)
    previous = (workdir / ".env").read_bytes()
    environment.update({
        "CHECK_CALLER_OVERRIDES": "1", "UI_JWT_KEYS": '["unrelated"]',
        "CREDENTIAL_KEYS": '["unrelated"]', "BUCKETREEF_FRONTEND_PORT": "9999",
        "BUCKETREEF_TAG": "9.9.9",
    })
    result = _run(workdir, environment)
    assert result.returncode == 0, result.stderr
    assert (workdir / ".env").read_bytes() == previous


def test_port_conflict_prevents_start(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", 0))
        except PermissionError:
            pytest.skip("Local TCP listeners are not permitted in this test environment")
        listener.listen()
        _write_environment(workdir, BUCKETREEF_BACKEND_PORT=str(listener.getsockname()[1]))
        environment["FAKE_BACKEND_RUNNING"] = "0"
        result = _run(workdir, environment)
    assert result.returncode == 1
    assert "already occupied" in result.stderr
    assert "up --detach" not in docker_log.read_text()


def test_failed_backup_prevents_volume_removal_and_key_rotation(quickstart_runtime):
    workdir, environment, docker_log = quickstart_runtime
    _write_environment(workdir)
    previous = (workdir / ".env").read_bytes()
    environment["FAKE_BACKUP_FAILURE"] = "1"
    result = _run(workdir, environment, "reset", input_text="RESET BUCKETREEF\n")
    assert result.returncode != 0
    assert (workdir / ".env").read_bytes() == previous
    assert "volume rm" not in docker_log.read_text()


def test_kind_checksum_uses_busybox_compatible_check_flag():
    gitlab_ci = (REPOSITORY_ROOT / "ops/ci/install-kube-tools.sh").read_text(encoding="utf-8")

    assert "sha256sum -c" in gitlab_ci
    assert "sha256sum --check" not in gitlab_ci


def test_kind_smoke_routes_the_api_through_the_dind_service():
    import sys
    sys.path.insert(0, str(REPOSITORY_ROOT / "ops/ci"))
    from plan import select
    from render_gitlab import render
    gitlab_ci = render({**select("qualify", []), "sha": "a" * 40})
    smoke_job = gitlab_ci["helm-kind-onboarding-smoke"]
    smoke_script = (
        REPOSITORY_ROOT / "ops" / "ci" / "kind-onboarding-smoke.sh"
    ).read_text(encoding="utf-8")

    assert smoke_job["variables"]["KIND_API_HOST"] == "docker"
    assert smoke_job["variables"]["KIND_SMOKE_PRUNE_SOURCE_IMAGES"] == "true"
    assert 'apiServerAddress: "0.0.0.0"' in smoke_script
    assert 'certSANs:' in smoke_script
    assert '--server="https://${KIND_API_HOST}:${api_port}"' in smoke_script
    assert '"${KIND_SMOKE_PRUNE_SOURCE_IMAGES:-false}" == "true"' in smoke_script
    assert 'docker image rm "$image" >/dev/null' in smoke_script
    assert smoke_script.index('kind create cluster --name "$CLUSTER_NAME"') < smoke_script.index(
        'prepare_kind_image "$BACKEND_IMAGE"'
    )
    assert smoke_script.index('kind create cluster --name "$CLUSTER_NAME"') < smoke_script.index(
        'python3 ops/ci/installation_evidence.py kind-preload'
    )
