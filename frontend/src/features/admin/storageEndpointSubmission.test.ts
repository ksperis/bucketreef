/* Copyright (c) 2026 Laurent Barbe. Licensed under the Apache License, Version 2.0. */
import { describe, expect, it } from "vitest";
import { buildStorageServiceIdentity } from "../../test/storageEndpoints";
import { createEmptyForm } from "./storageEndpointFormModel";
import { buildStorageEndpointSubmission } from "./storageEndpointSubmission";

describe("feature-dependent Ceph service credentials", () => {
  it("accepts missing Supervision with every collector disabled", () => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: "external",
      admin_access_key: "ADMIN", admin_secret_key: "ADMIN-SECRET",
      runtime_access_key: "RUNTIME", runtime_secret_key: "RUNTIME-SECRET" });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;
    expect(buildStorageEndpointSubmission(form, false).errors).toBeUndefined();
    form.supervision_access_key = "SUPERVISION";
    form.supervision_secret_key = "SUPERVISION-SECRET";
    expect(buildStorageEndpointSubmission(form, false).payload).toMatchObject({
      runtime_access_key: "RUNTIME", supervision_access_key: "SUPERVISION",
    });
  });

  it("enables the signed S3 healthcheck when external Supervision credentials are supplied", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph",
      endpoint_url: "https://ceph.example.test",
      service_identity_mode: "external",
      runtime_access_key: "RUNTIME",
      runtime_secret_key: "RUNTIME-SECRET",
      supervision_access_key: "SUPERVISION",
      supervision_secret_key: "SUPERVISION-SECRET",
    });
    form.features.healthcheck.enabled = false;
    form.features.healthcheck.mode = "http";

    const result = buildStorageEndpointSubmission(form, false);

    expect(result.errors).toBeUndefined();
    expect(result.payload?.features?.healthcheck).toMatchObject({ enabled: true, mode: "s3" });
  });

  it("keeps the signed S3 healthcheck enabled when editing with stored external Supervision credentials", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph",
      endpoint_url: "https://ceph.example.test",
      service_identity_mode: "external",
      has_runtime_secret: true,
      has_supervision_secret: true,
    });
    form.features.healthcheck.enabled = false;
    form.features.healthcheck.mode = "http";

    const result = buildStorageEndpointSubmission(form, true);

    expect(result.errors).toBeUndefined();
    expect(result.payload?.features?.healthcheck).toMatchObject({ enabled: true, mode: "s3" });
  });

  it.each(["managed", "external"] as const)("saves Ceph Admin alone in %s mode", mode => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: mode,
      ceph_admin_allowed: true, ceph_admin_access_key: "CEPH", ceph_admin_secret_key: "CEPH-SECRET" });
    const result = buildStorageEndpointSubmission(form, false);
    expect(result.errors).toBeUndefined();
    expect(result.payload).toMatchObject({ service_identity_mode: mode, ceph_admin_allowed: true });
  });

  it.each(["metrics", "usage", "healthcheck"] as const)("requires external Supervision for %s", feature => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: "external" });
    form.features[feature].enabled = true;
    if (feature === "healthcheck") form.features.healthcheck.mode = "s3";
    const result = buildStorageEndpointSubmission(form, false);
    expect(result.errors).toHaveProperty("supervision_access_key");
    expect(result.errors).not.toHaveProperty("runtime_access_key");
  });

  it.each(["admin", "runtime", "supervision", "ceph_admin"] as const)("rejects a partial optional %s pair", kind => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: "external" });
    form[`${kind}_access_key`] = "PARTIAL";
    expect(buildStorageEndpointSubmission(form, false).errors).toHaveProperty(`${kind}_secret_key`);
  });

  it("requires replacements for configured managed identities even with their features disabled", () => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: "external" });
    const result = buildStorageEndpointSubmission(form, true, [
      buildStorageServiceIdentity("runtime", { credentials_configured: true }),
      buildStorageServiceIdentity("supervision", { credentials_configured: true }),
    ]);
    expect(result.errors).toHaveProperty("runtime_access_key");
    expect(result.errors).toHaveProperty("supervision_access_key");
  });

  it("keeps all write-only stored pairs during an external metadata edit", () => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", service_identity_mode: "external",
      has_admin_secret: true, has_runtime_secret: true, has_supervision_secret: true });
    const result = buildStorageEndpointSubmission(form, true);
    expect(result.errors).toBeUndefined();
    expect(result.payload).not.toHaveProperty("admin_access_key");
    expect(result.payload).not.toHaveProperty("admin_secret_key");
    expect(result.payload).not.toHaveProperty("runtime_access_key");
    expect(result.payload).not.toHaveProperty("supervision_access_key");

    form.admin_access_key = "REPLACEMENT";
    expect(buildStorageEndpointSubmission(form, true).errors).toHaveProperty("admin_secret_key");
  });
  it("saves a manual Ceph Admin pair independently of managed Runtime/Supervision", () => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", ceph_admin_allowed: true,
      admin_access_key: "ADMIN", admin_secret_key: "ADMIN-SK", ceph_admin_access_key: "CEPH-AK", ceph_admin_secret_key: "CEPH-SK" });
    expect(buildStorageEndpointSubmission(form, false).payload).toMatchObject({
      service_identity_mode: "managed", ceph_admin_allowed: true, ceph_admin_access_key: "CEPH-AK", ceph_admin_secret_key: "CEPH-SK",
    });
    form.ceph_admin_secret_key = "";
    expect(buildStorageEndpointSubmission(form, false).errors).toHaveProperty("ceph_admin_secret_key");
  });

  it("preserves the stored Ceph Admin pair while disabling authorization", () => {
    const form = createEmptyForm();
    Object.assign(form, { name: "Ceph", endpoint_url: "https://ceph.example.test", has_ceph_admin_secret: true,
      has_admin_secret: true });
    const result = buildStorageEndpointSubmission(form, true);
    expect(result.payload).toHaveProperty("ceph_admin_allowed", false);
    expect(result.payload).not.toHaveProperty("ceph_admin_access_key");
    expect(result.payload).not.toHaveProperty("ceph_admin_secret_key");
    form.ceph_admin_secret_key = "REPLACEMENT";
    expect(buildStorageEndpointSubmission(form, true).errors).toHaveProperty("ceph_admin_access_key");
  });

  it("requires the complete RGW topology when the multisite member is declared", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph multisite",
      endpoint_url: "https://ceph-multisite.example.test",
      service_identity_mode: "external",
      topology: "multisite",
      realm_id: "realm-a",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const missingZonegroup = buildStorageEndpointSubmission(form, false);
    expect(missingZonegroup.errors).toHaveProperty("zonegroup_id");
    expect(missingZonegroup.errors).toHaveProperty("zone_id");

    form.zonegroup_id = "zonegroup-a";
    const missingZone = buildStorageEndpointSubmission(form, false);
    expect(missingZone.errors).toHaveProperty("zone_id");

    form.zone_id = "zone-a";
    expect(buildStorageEndpointSubmission(form, false).errors).toBeUndefined();
  });

  it("rejects a multisite declaration that carries only the zone ID", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph zone-only multisite",
      endpoint_url: "https://ceph-zone-only.example.test",
      service_identity_mode: "external",
      topology: "multisite",
      zone_id: "zone-a",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const result = buildStorageEndpointSubmission(form, false);
    // The backend persists a zone alone as a standalone zone, which would
    // silently drop the declared multisite topology.
    expect(result.errors).toHaveProperty("realm_id");
    expect(result.errors).toHaveProperty("zonegroup_id");
    expect(result.errors).not.toHaveProperty("zone_id");
  });

  it("accepts a standalone Ceph zone registered with its zone ID alone", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph standalone zone",
      endpoint_url: "https://ceph-standalone.example.test",
      service_identity_mode: "external",
      topology: "standalone",
      zone_id: "zone-a",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const standalone = buildStorageEndpointSubmission(form, false);
    expect(standalone.errors).toBeUndefined();
    expect(standalone.payload).toMatchObject({
      realm_id: null, zonegroup_id: null, zone_id: "zone-a",
    });

    form.zone_id = " ";
    expect(buildStorageEndpointSubmission(form, false).errors).toHaveProperty("zone_id");
  });

  it("ignores leftover topology identities when no topology is declared", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph plain",
      endpoint_url: "https://ceph-plain.example.test",
      service_identity_mode: "external",
      topology: "none",
      realm_id: "realm-a",
      zonegroup_id: "zonegroup-a",
      zone_id: "zone-a",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const plain = buildStorageEndpointSubmission(form, false);
    expect(plain.errors).toBeUndefined();
    expect(plain.payload).toMatchObject({ realm_id: null, zonegroup_id: null, zone_id: null });
  });

  it("rejects a Ceph zonegroup and zone without a realm ID", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph partial topology",
      endpoint_url: "https://ceph-partial.example.test",
      service_identity_mode: "external",
      topology: "multisite",
      zonegroup_id: "zonegroup-a",
      zone_id: "zone-a",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const partial = buildStorageEndpointSubmission(form, false);
    expect(partial.errors).toHaveProperty("realm_id");
  });

  it("normalizes the declared RGW topology and clears it when none is declared", () => {
    const form = createEmptyForm();
    Object.assign(form, {
      name: "Ceph multisite",
      endpoint_url: "https://ceph-multisite.example.test",
      service_identity_mode: "external",
      topology: "multisite",
      realm_id: "  realm-a  ",
      zonegroup_id: "  zonegroup-a  ",
      zone_id: "  zone-a  ",
    });
    form.features.metrics.enabled = false;
    form.features.usage.enabled = false;
    form.features.healthcheck.enabled = false;

    const ceph = buildStorageEndpointSubmission(form, false);
    expect(ceph.errors).toBeUndefined();
    expect(ceph.payload).toMatchObject({
      realm_id: "realm-a",
      zonegroup_id: "zonegroup-a",
      zone_id: "zone-a",
    });

    form.topology = "none";
    const disabled = buildStorageEndpointSubmission(form, false);
    expect(disabled.errors).toBeUndefined();
    expect(disabled.payload).toMatchObject({ realm_id: null, zonegroup_id: null, zone_id: null });

    form.topology = "multisite";
    form.provider = "other";
    const other = buildStorageEndpointSubmission(form, false);
    expect(other.payload).toMatchObject({ realm_id: null, zonegroup_id: null, zone_id: null });
  });

});
