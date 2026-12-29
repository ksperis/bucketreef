/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { StorageEndpoint, StorageEndpointPayload } from "../../api/storageEndpoints";
import {
  applyFeatureConstraints, awsIamEndpointForRegion, awsS3EndpointForRegion,
  awsStsEndpointForRegion, buildFeaturesPayload, normalizeAwsRegion, parseCoordinateInput,
  resolveStorageEndpointCredentialPair, serviceIdentityRequirements, type FormState,
} from "./storageEndpointFormModel";

export type EndpointFieldErrors = Partial<Record<keyof FormState, string>>;
type Submission = { payload: StorageEndpointPayload; errors?: never } | { payload?: never; errors: EndpointFieldErrors };

/** Keep validation and atomic credential replacement semantics together. */
export function buildStorageEndpointSubmission(form: FormState, editing: boolean, storedIdentities?: StorageEndpoint["service_identities"]): Submission {
  const errors: EndpointFieldErrors = {};
  const aws = form.provider === "aws";
  const region = aws ? normalizeAwsRegion(form.region) : form.region.trim();
  const endpoint = aws ? awsS3EndpointForRegion(region) : form.endpoint_url.trim();
  if (!form.name.trim()) errors.name = "Endpoint name is required.";
  if (!endpoint) errors.endpoint_url = "Endpoint URL is required.";
  const topology = form.provider === "ceph" ? form.topology : "none";
  const realmId = topology === "multisite" ? form.realm_id.trim() : "";
  const zonegroupId = topology === "multisite" ? form.zonegroup_id.trim() : "";
  const zoneId = topology === "none" ? "" : form.zone_id.trim();
  if (topology === "multisite") {
    // The backend keys multisite destinations by the complete trio; a zone
    // alone would be persisted as a standalone zone and silently drop the
    // declared topology.
    if (!realmId) errors.realm_id = "Realm ID is required when the RGW multisite topology is declared.";
    if (!zonegroupId) errors.zonegroup_id = "Zonegroup ID is required when the RGW multisite topology is declared.";
    if (!zoneId) errors.zone_id = "Zone ID is required when the RGW topology is declared.";
  } else if (topology === "standalone" && !zoneId) {
    errors.zone_id = "Zone ID is required for a standalone zone.";
  }
  let latitude: number | null = null;
  let longitude: number | null = null;
  for (const [field, label, min, max] of [["latitude", "Latitude", -90, 90], ["longitude", "Longitude", -180, 180]] as const) {
    try {
      const value = parseCoordinateInput(form[field], label, min, max);
      if (field === "latitude") latitude = value;
      else longitude = value;
    } catch (error) {
      errors[field] = error instanceof Error ? error.message : "Invalid coordinates.";
    }
  }
  const constrainedFeatures = applyFeatureConstraints(aws ? {
    ...form.features,
    sts: { ...form.features.sts, endpoint: awsStsEndpointForRegion(region) },
    iam: { ...form.features.iam, endpoint: awsIamEndpointForRegion(region) },
  } : form.features, form.provider);
  const externalSupervisionConfigured = form.provider === "ceph"
    && form.service_identity_mode === "external"
    && resolveStorageEndpointCredentialPair(form, "supervision", editing).configured;
  const features = externalSupervisionConfigured ? {
    ...constrainedFeatures,
    healthcheck: { ...constrainedFeatures.healthcheck, enabled: true, mode: "s3" as const },
  } : constrainedFeatures;
  const payload: StorageEndpointPayload = {
    name: form.name.trim(), endpoint_url: endpoint, region: region || null,
    realm_id: realmId || null, zonegroup_id: zonegroupId || null, zone_id: zoneId || null,
    force_path_style: Boolean(form.force_path_style), verify_tls: Boolean(form.verify_tls),
    latitude, longitude, provider: form.provider, features: buildFeaturesPayload(features),
  };
  if (form.provider === "ceph") {
    payload.service_identity_mode = form.service_identity_mode;
    payload.ceph_admin_allowed = form.ceph_admin_allowed;
    const external = form.service_identity_mode === "external";
    const requiredIdentities = serviceIdentityRequirements(features);
    const replacementRequired = (kind: "runtime" | "supervision") => Boolean(external && storedIdentities?.some(identity =>
      identity.kind === kind && identity.mode === "managed"
      && (identity.credentials_configured || identity.rgw_uid || identity.status === "provisioning" || identity.status === "revocation_pending")
    ));
    const credentials = [
      { kind: "admin", required: requiredIdentities.runtime || (!external && requiredIdentities.supervision), label: "Admin", reason: "administration or managed identity creation is enabled" },
      { kind: "runtime", required: external && (requiredIdentities.runtime || replacementRequired("runtime")), label: "Runtime Read Ops", reason: "Admin or Accounts is enabled or a managed identity is being replaced" },
      { kind: "ceph_admin", required: form.ceph_admin_allowed, label: "Ceph Admin", reason: "Ceph Admin is allowed" },
      { kind: "supervision", required: external && (requiredIdentities.supervision || replacementRequired("supervision")), label: "Supervision", reason: "Metrics, Usage or an S3 signed healthcheck is enabled or a managed identity is being replaced" },
    ] as const;
    for (const { kind, required, label, reason } of credentials) {
      if (!external && kind !== "admin" && kind !== "ceph_admin") continue;
      const replacingManaged = (kind === "runtime" || kind === "supervision") && replacementRequired(kind);
      const pair = resolveStorageEndpointCredentialPair(form, kind, editing && !replacingManaged);
      if (pair.reuseStoredPair) continue;
      if (pair.replacementStarted && !pair.replacementComplete) {
        if (!pair.accessKey) errors[pair.accessField] = `${label} access key is required when replacing stored credentials.`;
        if (!pair.secretKey) errors[pair.secretField] = `${label} secret key is required when replacing stored credentials.`;
        continue;
      }
      if (required && !pair.accessKey) errors[pair.accessField] = `${label} access key is required when ${reason}.`;
      if (required && !pair.secretKey) errors[pair.secretField] = `${label} secret key is required when ${reason}.`;
      payload[pair.accessField] = pair.accessKey || null;
      payload[pair.secretField] = pair.secretKey || null;
    }
  }
  return Object.keys(errors).length ? { errors } : { payload };
}
