#!/bin/sh
# Install the pinned Docker CLI used by the standalone Ceph harness.
#
# The functional job runs on python:3.12-slim (the backend test requirements
# need glibc wheels) and drives the GitLab DinD service through DOCKER_HOST.
# The client tarball is pinned by digest so every qualification runs the same
# Docker client against the same daemon API.
set -eu

DOCKER_CLI_VERSION=27.5.1
DOCKER_CLI_SHA256=4f798b3ee1e0140eab5bf30b0edc4e84f4cdb53255a429dc3bbae9524845d640

case "$(uname -m)" in
  x86_64) DOCKER_CLI_ARCH=x86_64 ;;
  *)
    echo "No pinned Docker CLI tarball for architecture $(uname -m); extend ops/ci/ceph/install-docker-cli.sh." >&2
    exit 1
    ;;
esac

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

curl -fsSL --retry 3 -o "$TMP_DIR/docker.tgz" \
  "https://download.docker.com/linux/static/stable/${DOCKER_CLI_ARCH}/docker-${DOCKER_CLI_VERSION}.tgz"
echo "${DOCKER_CLI_SHA256}  ${TMP_DIR}/docker.tgz" | sha256sum -c -
tar -xzf "$TMP_DIR/docker.tgz" -C "$TMP_DIR" docker/docker
install -m 0755 "$TMP_DIR/docker/docker" /usr/local/bin/docker
docker --version