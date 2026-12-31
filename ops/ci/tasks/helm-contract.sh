#!/bin/sh
set -eu
: "${CI_REGISTRY_IMAGE:=registry.invalid/bucketreef}"
: "${CI_COMMIT_SHA:=0000000000000000000000000000000000000000}"
helm lint deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth
if helm template bucketreef deploy/helm/bucketreef --set backend.existingSecret=bucketreef-auth --set networkPolicy.strict=false > /tmp/bucketreef-invalid.yaml 2>/tmp/bucketreef-invalid.err; then echo "expected missing trusted proxy CIDRs to fail"; exit 1; fi
grep -q 'backend.trustedProxyCidrs is required' /tmp/bucketreef-invalid.err
if helm template bucketreef deploy/helm/bucketreef --set backend.existingSecret=bucketreef-auth --set-json 'backend.trustedProxyCidrs=["10.42.0.0/16"]' > /tmp/bucketreef-network-invalid.yaml 2>/tmp/bucketreef-network-invalid.err; then echo "expected missing strict NetworkPolicy selectors to fail"; exit 1; fi
grep -q 'networkPolicy.ingressController.namespaceSelector.matchLabels is required' /tmp/bucketreef-network-invalid.err
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth > /tmp/bucketreef-rendered.yaml
test -s /tmp/bucketreef-rendered.yaml
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.tls=null --set ingress.externalTlsTermination=true > /tmp/bucketreef-external-tls.yaml
test -s /tmp/bucketreef-external-tls.yaml
if grep -q '^  tls:' /tmp/bucketreef-external-tls.yaml; then echo "external TLS termination must not require an Ingress TLS block"; exit 1; fi
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.tls=null > /tmp/bucketreef-missing-tls.yaml 2>/tmp/bucketreef-missing-tls.err; then echo "expected missing ingress TLS configuration to fail"; exit 1; fi
grep -q 'unless ingress.externalTlsTermination=true' /tmp/bucketreef-missing-tls.err
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=true > /tmp/bucketreef-worker-ingress.yaml
awk '
  /path: \/api\/browser\/direct-transfer-worker$/ { worker = 1; next }
  worker && /name:.*-frontend$/ { found = 1; exit }
  worker && /path:/ { exit }
  END { exit !found }
' /tmp/bucketreef-worker-ingress.yaml
# Gateway API exposure renders an HTTPRoute instead of an Ingress and keeps
# the same routing contract as the Ingress.
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false --set gatewayApi.enabled=true --set gatewayApi.tlsTerminated=true --set-json 'gatewayApi.parentRefs=[{"name":"external","namespace":"gateway-system","sectionName":"https"}]' > /tmp/bucketreef-gateway.yaml
test -s /tmp/bucketreef-gateway.yaml
grep -q 'kind: HTTPRoute' /tmp/bucketreef-gateway.yaml
if grep -q 'kind: Ingress' /tmp/bucketreef-gateway.yaml; then echo "gateway mode must not render an Ingress"; exit 1; fi
grep -A2 'parentRefs:' /tmp/bucketreef-gateway.yaml | grep -q 'name: external'
grep -A3 'parentRefs:' /tmp/bucketreef-gateway.yaml | grep -q 'namespace: gateway-system'
grep -A4 'parentRefs:' /tmp/bucketreef-gateway.yaml | grep -q 'sectionName: https'
grep -A1 'hostnames:' /tmp/bucketreef-gateway.yaml | grep -q '"bucketreef.local"'
awk '
  /value: \/api\/browser\/direct-transfer-worker$/ { worker = 1; next }
  worker && /name:.*-frontend$/ { found = 1; exit }
  worker && /value: \/api$/ { exit }
  END { exit !found }
' /tmp/bucketreef-gateway.yaml
awk '
  /value: \/api$/ { api = 1; next }
  api && /name:.*-backend$/ { found = 1; exit }
  api && /value: \/$/ { exit }
  END { exit !found }
' /tmp/bucketreef-gateway.yaml
awk '
  /value: \/$/ { root = 1; next }
  root && /name:.*-frontend$/ { found = 1; exit }
  END { exit !found }
' /tmp/bucketreef-gateway.yaml
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set gatewayApi.enabled=true --set gatewayApi.tlsTerminated=true --set-json 'gatewayApi.parentRefs=[{"name":"external"}]' > /tmp/bucketreef-gateway-both.yaml 2>/tmp/bucketreef-gateway-both.err; then echo "expected mutually exclusive ingress/gateway exposure to fail"; exit 1; fi
grep -q 'mutually exclusive' /tmp/bucketreef-gateway-both.err
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false --set gatewayApi.enabled=true --set-json 'gatewayApi.parentRefs=[{"name":"external"}]' > /tmp/bucketreef-gateway-tls.yaml 2>/tmp/bucketreef-gateway-tls.err; then echo "expected missing gatewayApi.tlsTerminated attestation to fail"; exit 1; fi
grep -q 'gatewayApi.tlsTerminated must be explicitly true or false' /tmp/bucketreef-gateway-tls.err
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false --set gatewayApi.enabled=true --set gatewayApi.tlsTerminated=true > /tmp/bucketreef-gateway-parents.yaml 2>/tmp/bucketreef-gateway-parents.err; then echo "expected empty gatewayApi.parentRefs to fail"; exit 1; fi
grep -q 'gatewayApi.parentRefs must reference at least one existing Gateway' /tmp/bucketreef-gateway-parents.err
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false --set gatewayApi.enabled=true --set gatewayApi.tlsTerminated=true --set-string gatewayApi.parentRefs=external > /tmp/bucketreef-gateway-parents-string.yaml 2>/tmp/bucketreef-gateway-parents-string.err; then echo "expected non-list gatewayApi.parentRefs to fail"; exit 1; fi
grep -q 'gatewayApi.parentRefs must be a list' /tmp/bucketreef-gateway-parents-string.err
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false > /tmp/bucketreef-no-boundary.yaml 2>/tmp/bucketreef-no-boundary.err; then echo "expected missing HTTP boundary to fail"; exit 1; fi
grep -q 'ingress.enabled=true or gatewayApi.enabled=true is required' /tmp/bucketreef-no-boundary.err
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set ingress.enabled=false --set gatewayApi.enabled=true --set gatewayApi.tlsTerminated=true --set gatewayApi.host=gw.example.com --set-json 'gatewayApi.parentRefs=[{"name":"external"}]' --set costCronJob.enabled=true > /tmp/bucketreef-gateway-host.yaml
grep -A1 'hostnames:' /tmp/bucketreef-gateway-host.yaml | grep -q '"gw.example.com"'
grep -A1 'name: INTERNAL_CRON_HOST' /tmp/bucketreef-gateway-host.yaml | grep -q 'value: "gw.example.com"'
grep -q 'name: TRUSTED_PROXY_CIDRS' /tmp/bucketreef-rendered.yaml
grep -A1 'name: DEPLOYMENT_PROFILE' /tmp/bucketreef-rendered.yaml | grep -q 'value: "full"'
grep -Fq '[\"10.244.0.0/16\"]' /tmp/bucketreef-rendered.yaml
chart_version=$(awk '/^appVersion:/ {gsub(/"/, "", $2); print $2}' deploy/helm/bucketreef/Chart.yaml)
grep -q "ghcr.io/ksperis/bucketreef-backend:$chart_version" /tmp/bucketreef-rendered.yaml
grep -q "ghcr.io/ksperis/bucketreef-frontend:$chart_version" /tmp/bucketreef-rendered.yaml

grep -q 'kind: NetworkPolicy' /tmp/bucketreef-rendered.yaml
grep -q 'readOnlyRootFilesystem: true' /tmp/bucketreef-rendered.yaml
grep -q 'automountServiceAccountToken: false' /tmp/bucketreef-rendered.yaml

helm template bucketreef-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-admin.yaml --set backend.existingSecret=bucketreef-auth --set healthcheckCronJob.enabled=true > /tmp/bucketreef-admin.yaml
grep -A1 'name: INTERNAL_CRON_HOST' /tmp/bucketreef-admin.yaml | grep -q 'value: "bucketreef.local"'
grep -A1 'name: DEPLOYMENT_PROFILE' /tmp/bucketreef-admin.yaml | grep -q 'value: "admin"'
grep -A1 'name: SCHEDULED_JOBS_ENABLED' /tmp/bucketreef-admin.yaml | grep -q 'value: "true"'
grep -A1 'name: WEBHOOK_WORKER_ENABLED' /tmp/bucketreef-admin.yaml | grep -q 'value: "true"'
grep -q 'kind: CronJob' /tmp/bucketreef-admin.yaml

helm template bucketreef-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-admin.yaml --set-json 'runtimeSurfaces=["admin","storage_ops"]' --set backend.existingSecret=bucketreef-auth --set healthcheckCronJob.enabled=true > /tmp/bucketreef-admin-ceph-disabled.yaml
grep -A1 'name: DEPLOYMENT_PROFILE' /tmp/bucketreef-admin-ceph-disabled.yaml | grep -q 'value: "admin"'
grep -A1 'name: SCHEDULED_JOBS_ENABLED' /tmp/bucketreef-admin-ceph-disabled.yaml | grep -q 'value: "true"'
grep -A1 'name: WEBHOOK_WORKER_ENABLED' /tmp/bucketreef-admin-ceph-disabled.yaml | grep -q 'value: "true"'
grep -q 'kind: CronJob' /tmp/bucketreef-admin-ceph-disabled.yaml

helm template bucketreef-user deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-user.yaml --set backend.existingSecret=bucketreef-auth > /tmp/bucketreef-user.yaml
grep -A1 'name: DEPLOYMENT_PROFILE' /tmp/bucketreef-user.yaml | grep -q 'value: "user"'
grep -A1 'name: SCHEDULED_JOBS_ENABLED' /tmp/bucketreef-user.yaml | grep -q 'value: "false"'
grep -A1 'name: WEBHOOK_WORKER_ENABLED' /tmp/bucketreef-user.yaml | grep -q 'value: "false"'
if grep -q 'kind: CronJob' /tmp/bucketreef-user.yaml; then echo "user profile must not render scheduled jobs"; exit 1; fi
if helm template bucketreef-user deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-user.yaml --set backend.existingSecret=bucketreef-auth --set healthcheckCronJob.enabled=true > /tmp/bucketreef-user-jobs-invalid.yaml 2>/tmp/bucketreef-user-jobs-invalid.err; then echo "expected user profile with jobs enabled to fail"; exit 1; fi
grep -q 'CronJobs require SCHEDULED_JOBS_ENABLED=true' /tmp/bucketreef-user-jobs-invalid.err
helm template bucketreef-user deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-user.yaml --set backend.existingSecret=bucketreef-auth --set-json 'runtimeSurfaces=["manager","portal","browser","organization"]' > /tmp/bucketreef-user-organization.yaml
grep -A1 'name: RUNTIME_SURFACES' /tmp/bucketreef-user-organization.yaml | grep -Fq '\"organization\"'
if helm template bucketreef-user deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-user.yaml --set backend.existingSecret=bucketreef-auth --set-json 'runtimeSurfaces=["manager","portal","browser","organization","admin"]' > /tmp/bucketreef-user-admin-invalid.yaml 2>/tmp/bucketreef-user-admin-invalid.err; then echo "user profile must not mount Admin alongside Organization"; exit 1; fi
grep -q 'The user profile requires browser, manager and portal and permits organization' /tmp/bucketreef-user-admin-invalid.err

helm template bucketreef-ceph-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set deploymentProfile=full --set-json 'runtimeSurfaces=["ceph_admin"]' --set-string backend.env.SCHEDULED_JOBS_ENABLED=false --set-string backend.env.WEBHOOK_WORKER_ENABLED=false --set-string backend.env.BUCKET_MIGRATION_WORKER_ENABLED=false --set backend.existingSecret=bucketreef-ceph-admin-auth > /tmp/bucketreef-ceph-admin.yaml
grep -A1 'name: DEPLOYMENT_PROFILE' /tmp/bucketreef-ceph-admin.yaml | grep -q 'value: "full"'
grep -A1 'name: SCHEDULED_JOBS_ENABLED' /tmp/bucketreef-ceph-admin.yaml | grep -q 'value: "false"'
grep -A1 'name: WEBHOOK_WORKER_ENABLED' /tmp/bucketreef-ceph-admin.yaml | grep -q 'value: "false"'
if grep -q 'kind: CronJob' /tmp/bucketreef-ceph-admin.yaml; then echo "Ceph Admin-only runtime must not render scheduled jobs"; exit 1; fi
if helm template bucketreef-ceph-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set deploymentProfile=full --set-json 'runtimeSurfaces=["ceph_admin"]' --set-string backend.env.SCHEDULED_JOBS_ENABLED=false --set-string backend.env.WEBHOOK_WORKER_ENABLED=false --set-string backend.env.BUCKET_MIGRATION_WORKER_ENABLED=false --set backend.existingSecret=bucketreef-ceph-admin-auth --set healthcheckCronJob.enabled=true > /tmp/bucketreef-ceph-admin-jobs-invalid.yaml 2>/tmp/bucketreef-ceph-admin-jobs-invalid.err; then echo "expected Ceph Admin-only runtime with jobs enabled to fail"; exit 1; fi
grep -q 'CronJobs require SCHEDULED_JOBS_ENABLED=true' /tmp/bucketreef-ceph-admin-jobs-invalid.err

helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set backend.replicas=2 --set backend.persistence.enabled=false > /tmp/bucketreef-multi-backend.yaml
test -s /tmp/bucketreef-multi-backend.yaml
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set-string image.backend.repository="$CI_REGISTRY_IMAGE/backend" --set-string image.backend.tag="$CI_COMMIT_SHA" --set-string image.frontend.repository="$CI_REGISTRY_IMAGE/frontend" --set-string image.frontend.tag="$CI_COMMIT_SHA" > /tmp/bucketreef-commit-images.yaml
grep -q "$CI_REGISTRY_IMAGE/backend:$CI_COMMIT_SHA" /tmp/bucketreef-commit-images.yaml
grep -q "$CI_REGISTRY_IMAGE/frontend:$CI_COMMIT_SHA" /tmp/bucketreef-commit-images.yaml

for profile in admin-no-ceph-admin ceph-admin-high-security; do
  if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set deploymentProfile="$profile" > /tmp/bucketreef-old-profile.yaml 2>/tmp/bucketreef-old-profile.err; then
    echo "expected removed profile to fail"; exit 1
  fi
  grep -q 'deploymentProfile must be one of: full, admin, user' /tmp/bucketreef-old-profile.err
done
if helm template bucketreef-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set deploymentProfile=admin --set-string backend.env.FEATURE_MANAGER_ENABLED=true > /tmp/bucketreef-admin-override.yaml 2>/tmp/bucketreef-admin-override.err; then
  echo "expected forbidden admin surface override to fail"; exit 1
fi
grep -q 'FEATURE_MANAGER_ENABLED must be migrated to runtimeSurfaces or deploymentConfiguration' /tmp/bucketreef-admin-override.err
if helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set-string backend.env.SCHEDULED_JOBS_ENABLED=false --set-string 'backend.extraEnv[0].name=SCHEDULED_JOBS_ENABLED' --set-string 'backend.extraEnv[0].value=true' > /tmp/bucketreef-extra-env.yaml 2>/tmp/bucketreef-extra-env.err; then
  echo "expected duplicate runtime variable to fail"; exit 1
fi
grep -q 'must use its dedicated configuration, not backend.extraEnv' /tmp/bucketreef-extra-env.err
if grep -q 'name: INTERNAL_CRON_TOKEN' /tmp/bucketreef-ceph-admin.yaml; then echo "disabled jobs must not consume scheduler secret"; exit 1; fi
# Environment names in each backend container must be unique.
for manifest in /tmp/bucketreef-rendered.yaml /tmp/bucketreef-admin.yaml /tmp/bucketreef-admin-ceph-disabled.yaml /tmp/bucketreef-user.yaml /tmp/bucketreef-ceph-admin.yaml; do
  names=$(sed -n '/          env:/,/          volumeMounts:/p' "$manifest" | sed -n 's/^            - name: //p')
  test "$(printf '%s\n' "$names" | sort | uniq -d | wc -l | tr -d ' ')" = "0"
done


helm template bucketreef-admin deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-admin.yaml --set backend.existingSecret=bucketreef-auth --set deploymentConfiguration.enabled=true --set-string deploymentConfiguration.revision=3 --set deploymentConfiguration.manifestConfigMap=bucketreef-config-3 --set deploymentConfiguration.credentialSecret=bucketreef-rgw > /tmp/bucketreef-provision.yaml
grep -q 'kind: Job' /tmp/bucketreef-provision.yaml
grep -q 'name: bucketreef-admin-configure-3' /tmp/bucketreef-provision.yaml
grep -q 'secretName: "bucketreef-rgw"' /tmp/bucketreef-provision.yaml
if helm template bucketreef-user deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml -f deploy/helm/bucketreef/values-user.yaml --set backend.existingSecret=bucketreef-auth --set deploymentConfiguration.enabled=true --set-string deploymentConfiguration.revision=3 --set deploymentConfiguration.manifestConfigMap=bucketreef-config-3 > /tmp/bucketreef-user-provision.yaml 2>/tmp/bucketreef-user-provision.err; then
  echo "the user release must not provision installation configuration"; exit 1
fi
grep -q 'deploymentConfiguration must run in the admin or full release' /tmp/bucketreef-user-provision.err

# The eight built-in CronJobs all run the shared internal cron launcher from
# the backend image instead of embedding their own implementation.
helm template bucketreef deploy/helm/bucketreef -f ops/ci/helm-secure-values.yaml --set backend.existingSecret=bucketreef-auth --set costCronJob.enabled=true --set healthcheckCronJob.enabled=true --set quotaMonitorCronJob.enabled=true --set usageHistoryCronJob.enabled=true --set bucketUsageStatsCronJob.enabled=true --set notificationRetentionCronJob.enabled=true --set authSessionRetentionCronJob.enabled=true --set accessKeyExpirationCronJob.enabled=true > /tmp/bucketreef-cronjobs.yaml
test "$(grep -c 'app\.internal_cron' /tmp/bucketreef-cronjobs.yaml)" = 8
if grep -q "python - <<'PY'" /tmp/bucketreef-cronjobs.yaml; then echo "CronJobs must not embed their own implementation"; exit 1; fi
grep -q 'args: \["cost"\]' /tmp/bucketreef-cronjobs.yaml
grep -q 'args: \["access-key-expiration"\]' /tmp/bucketreef-cronjobs.yaml
grep -A1 'name: INTERNAL_CRON_API_BASE' /tmp/bucketreef-cronjobs.yaml | grep -q 'value: "http://[^"]*-backend:[0-9]*/api"'
grep -A1 'name: INTERNAL_CRON_HOST' /tmp/bucketreef-cronjobs.yaml | grep -q 'value: "bucketreef.local"'
grep -A3 'name: INTERNAL_CRON_TOKEN' /tmp/bucketreef-cronjobs.yaml | grep -q 'secretKeyRef'
grep -A1 'name: COST_DAY_OFFSET' /tmp/bucketreef-cronjobs.yaml | grep -q 'value: "1"'
test "$(grep -c 'concurrencyPolicy: Forbid' /tmp/bucketreef-cronjobs.yaml)" = 8
grep -q 'schedule: "0 2 \* \* \*"' /tmp/bucketreef-cronjobs.yaml
