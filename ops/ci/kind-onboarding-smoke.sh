#!/usr/bin/env bash
# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
set -euo pipefail

readonly CLUSTER_NAME="bucketreef-onboarding-${CI_JOB_ID:-local}"
readonly NAMESPACE="bucketreef-smoke"
readonly RELEASE="bucketreef-smoke"
readonly PUBLIC_HOST="bucketreef.local"
readonly PUBLIC_ORIGIN="https://${PUBLIC_HOST}"
readonly FRONTEND_PORT="18080"
readonly KIND_API_HOST="${KIND_API_HOST:-}"

: "${BACKEND_IMAGE_REPOSITORY:?BACKEND_IMAGE_REPOSITORY is required}"
: "${FRONTEND_IMAGE_REPOSITORY:?FRONTEND_IMAGE_REPOSITORY is required}"
: "${IMAGE_TAG:?IMAGE_TAG is required}"

readonly BACKEND_IMAGE="${BACKEND_IMAGE_REPOSITORY}:${IMAGE_TAG}"
readonly FRONTEND_IMAGE="${FRONTEND_IMAGE_REPOSITORY}:${IMAGE_TAG}"
readonly HELM_CHART_PATH="${HELM_CHART_PATH:-deploy/helm/bucketreef}"
readonly POSTGRES_IMAGE="postgres:16-alpine"

temporary_directory="$(mktemp -d)"
frontend_forward_pid=""
phase_start=$SECONDS
mark_phase() {
  if [[ -f candidate-inventory.json ]]; then
    mkdir -p smoke-diagnostics/kind
    printf '%s\t%s\n' "$1" "$((SECONDS - phase_start))" >> smoke-diagnostics/kind/timings.tsv
  fi
  phase_start=$SECONDS
}

cleanup() {
  local status=$?
  set +e
  mark_phase exit
  if [[ -n "$frontend_forward_pid" ]]; then
    kill "$frontend_forward_pid" >/dev/null 2>&1 || true
  fi
  if [[ $status -ne 0 ]]; then
    kubectl --namespace "$NAMESPACE" get pods -o wide >&2 || true
  fi
  if [[ -f candidate-inventory.json ]]; then
    python3 ops/ci/installation_evidence.py diagnostics kind || true
  fi
  kind delete cluster --name "$CLUSTER_NAME" >/dev/null 2>&1 || true
  rm -rf "$temporary_directory"
  exit "$status"
}
trap cleanup EXIT

for command in docker kind kubectl helm curl jq openssl; do
  command -v "$command" >/dev/null 2>&1 || {
    printf 'Required command not found: %s\n' "$command" >&2
    exit 1
  }
done

load_kind_image() {
  local image="$1"
  local image_os image_arch
  image_os="$(docker image inspect "$image" --format '{{.Os}}')"
  image_arch="$(docker image inspect "$image" --format '{{.Architecture}}')"
  docker save "$image" | docker exec --privileged -i "${CLUSTER_NAME}-control-plane" \
    ctr --namespace=k8s.io images import \
      --platform "${image_os}/${image_arch}" \
      --digests \
      --snapshotter=overlayfs \
      -
  if [[ "${KIND_SMOKE_PRUNE_SOURCE_IMAGES:-false}" == "true" ]]; then
    docker image rm "$image" >/dev/null
  fi
}

prepare_kind_image() {
  local image="$1"
  local source="$2"
  if [[ "${KIND_SMOKE_USE_LOCAL_IMAGES:-false}" == "true" ]]; then
    docker image inspect "$image" >/dev/null
  else
    docker pull "$source"
    if [[ "$source" != "$image" ]]; then
      docker tag "$source" "$image"
    fi
  fi
  load_kind_image "$image"
}

configure_kind_api_access() {
  [[ -n "$KIND_API_HOST" ]] || return 0

  local api_port api_server kube_cluster
  api_server="$(
    kubectl config view --raw --minify \
      -o jsonpath='{.clusters[0].cluster.server}'
  )"
  api_port="${api_server##*:}"
  kube_cluster="$(
    kubectl config view --raw --minify \
      -o jsonpath='{.contexts[0].context.cluster}'
  )"

  if [[ ! "$api_port" =~ ^[0-9]+$ || -z "$kube_cluster" ]]; then
    printf 'Unable to resolve the Kind API endpoint from kubeconfig.\n' >&2
    exit 1
  fi

  kubectl config set-cluster "$kube_cluster" \
    --server="https://${KIND_API_HOST}:${api_port}" \
    >/dev/null
}

kind_config_args=()
if [[ -n "$KIND_API_HOST" ]]; then
  if [[ ! "$KIND_API_HOST" =~ ^[a-zA-Z0-9.-]+$ ]]; then
    printf 'Invalid KIND_API_HOST: %s\n' "$KIND_API_HOST" >&2
    exit 1
  fi
  cat >"${temporary_directory}/kind-config.yaml" <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  apiServerAddress: "0.0.0.0"
kubeadmConfigPatches:
  - |
    kind: ClusterConfiguration
    apiServer:
      certSANs:
        - "${KIND_API_HOST}"
  - |
    kind: KubeletConfiguration
    featureGates:
      # Docker-in-Docker on an unprivileged LXC does not expose /dev/kmsg.
      KubeletInUserNamespace: true
EOF
  kind_config_args=(--config "${temporary_directory}/kind-config.yaml")
fi
kind create cluster --name "$CLUSTER_NAME" --wait 120s "${kind_config_args[@]}"
configure_kind_api_access

if [[ -f candidate-inventory.json ]]; then
  # Candidate evidence pulls and verifies the exact release images. Create the
  # Kind node first so its large base image does not compete with every source
  # image for DinD storage during cluster creation.
  python3 ops/ci/installation_evidence.py kind-preload
  load_kind_image "$BACKEND_IMAGE"
  load_kind_image "$FRONTEND_IMAGE"
else
  backend_source=${BACKEND_IMAGE_DIGEST:+$BACKEND_IMAGE_REPOSITORY@$BACKEND_IMAGE_DIGEST}
  frontend_source=${FRONTEND_IMAGE_DIGEST:+$FRONTEND_IMAGE_REPOSITORY@$FRONTEND_IMAGE_DIGEST}
  prepare_kind_image "$BACKEND_IMAGE" "${backend_source:-$BACKEND_IMAGE}"
  prepare_kind_image "$FRONTEND_IMAGE" "${frontend_source:-$FRONTEND_IMAGE}"
fi
prepare_kind_image "$POSTGRES_IMAGE" "$POSTGRES_IMAGE"
mark_phase cluster-and-images

kubectl create namespace "$NAMESPACE"

ui_key="$(openssl rand -hex 48)"
api_key="$(openssl rand -hex 48)"
credential_key="$(openssl rand -hex 48)"
cron_token="$(openssl rand -hex 48)"
postgres_password="$(openssl rand -hex 24)"
admin_password="$(openssl rand -base64 24 | tr -d '\n')Aa1!"

kubectl --namespace "$NAMESPACE" create secret generic "${RELEASE}-auth" \
  --from-literal=database-url="postgresql://bucketreef:${postgres_password}@${RELEASE}-postgresql:5432/bucketreef" \
  --from-literal=ui-jwt-keys="[\"${ui_key}\"]" \
  --from-literal=api-jwt-keys="[\"${api_key}\"]" \
  --from-literal=credential-keys="[\"${credential_key}\"]" \
  --from-literal=internal-cron-token="$cron_token"

helm upgrade --install "$RELEASE" "$HELM_CHART_PATH" \
  --namespace "$NAMESPACE" \
  --set-string backend.existingSecret="${RELEASE}-auth" \
  --set-json 'backend.trustedProxyCidrs=["10.244.0.0/16"]' \
  --set networkPolicy.strict=false \
  --set-string image.backend.repository="$BACKEND_IMAGE_REPOSITORY" \
  --set-string image.backend.tag="$IMAGE_TAG" \
  --set image.backend.pullPolicy=Never \
  --set-string image.frontend.repository="$FRONTEND_IMAGE_REPOSITORY" \
  --set-string image.frontend.tag="$IMAGE_TAG" \
  --set image.frontend.pullPolicy=Never \
  --set backend.persistence.enabled=false \
  --set postgresql.enabled=true \
  --set postgresql.persistence.enabled=false \
  --set postgresql.image.pullPolicy=Never \
  --set-string postgresql.auth.password="$postgres_password" \
  --wait \
  --timeout 5m

kubectl --namespace "$NAMESPACE" rollout status deployment/${RELEASE}-postgresql --timeout=120s
kubectl --namespace "$NAMESPACE" rollout status deployment/${RELEASE}-backend --timeout=180s
kubectl --namespace "$NAMESPACE" rollout status deployment/${RELEASE}-frontend --timeout=120s
mark_phase install

bootstrap_output="$(
  kubectl --namespace "$NAMESPACE" exec deployment/${RELEASE}-backend -- \
    python -m app.scripts.issue_first_admin_bootstrap
)"
bootstrap_url="$(printf '%s\n' "$bootstrap_output" | sed -n 's/^Bootstrap URL: //p')"
bootstrap_token="${bootstrap_url#*#token=}"
[[ -n "$bootstrap_token" && "$bootstrap_token" != "$bootstrap_url" ]]
unset bootstrap_output bootstrap_url

kubectl --namespace "$NAMESPACE" port-forward \
  service/${RELEASE}-frontend "${FRONTEND_PORT}:80" \
  >"${temporary_directory}/frontend-port-forward.log" 2>&1 &
frontend_forward_pid=$!

for _attempt in $(seq 1 60); do
  if curl --fail --silent \
    --header "Host: ${PUBLIC_HOST}" \
    "http://127.0.0.1:${FRONTEND_PORT}/setup/first-admin" \
    >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl --fail --silent \
  --header "Host: ${PUBLIC_HOST}" \
  "http://127.0.0.1:${FRONTEND_PORT}/setup/first-admin" \
  >/dev/null

status_before="$(
  curl --fail --silent \
    --header "Host: ${PUBLIC_HOST}" \
    "http://127.0.0.1:${FRONTEND_PORT}/api/auth/bootstrap/first-admin/status"
)"
[[ "$(printf '%s' "$status_before" | jq -r '.available')" == "true" ]]

umask 077
printf '%s' "$(
  jq -nc \
    --arg email 'kind-bootstrap@example.com' \
    --arg name 'Kind Bootstrap Admin' \
    --arg password "$admin_password" \
    '{email: $email, full_name: $name, password: $password, password_confirmation: $password}'
)" >"${temporary_directory}/request.json"

curl --fail --silent --show-error \
  --dump-header "${temporary_directory}/response.headers" \
  --output "${temporary_directory}/response.json" \
  --header "Host: ${PUBLIC_HOST}" \
  --header "Origin: ${PUBLIC_ORIGIN}" \
  --header 'Content-Type: application/json' \
  --header "X-BucketReef-Bootstrap-Token: ${bootstrap_token}" \
  --data @"${temporary_directory}/request.json" \
  "http://127.0.0.1:${FRONTEND_PORT}/api/auth/bootstrap/first-admin"
unset bootstrap_token admin_password

[[ "$(jq -r '.status' "${temporary_directory}/response.json")" == "authenticated" ]]
grep -Eqi '^set-cookie: ui_access=' "${temporary_directory}/response.headers"
grep -Eqi '^set-cookie: refresh_token=' "${temporary_directory}/response.headers"
if grep -Eqi '^set-cookie: pre_auth=' "${temporary_directory}/response.headers"; then
  echo "Unexpected pre_auth cookie after successful first-admin bootstrap" >&2
  exit 1
fi

status_after="$(
  curl --fail --silent \
    --header "Host: ${PUBLIC_HOST}" \
    "http://127.0.0.1:${FRONTEND_PORT}/api/auth/bootstrap/first-admin/status"
)"
[[ "$(printf '%s' "$status_after" | jq -r '.available')" == "false" ]]
mark_phase onboarding

helm upgrade "$RELEASE" "$HELM_CHART_PATH" \
  --namespace "$NAMESPACE" --reuse-values --set frontend.replicas=2 \
  --wait --timeout 5m
[[ "$(helm status "$RELEASE" --namespace "$NAMESPACE" --output json | jq -r '.version')" == "2" ]]
[[ "$(kubectl --namespace "$NAMESPACE" get deployment/${RELEASE}-frontend -o jsonpath='{.status.readyReplicas}')" == "2" ]]
status_after_upgrade="$(curl --fail --silent --header "Host: ${PUBLIC_HOST}" \
  "http://127.0.0.1:${FRONTEND_PORT}/api/auth/bootstrap/first-admin/status")"
[[ "$(printf '%s' "$status_after_upgrade" | jq -r '.available')" == "false" ]]
mark_phase upgrade

printf 'Kind install, onboarding and upgrade smoke test passed.\n'
if [[ -f candidate-inventory.json ]]; then
  python3 ops/ci/installation_evidence.py verify-kind
fi
