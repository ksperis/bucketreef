/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { S3UserAccessKey } from "../api/s3Users";
import type { S3UserAccessGrant } from "../api/accountAccess";
import type { UserFeatureOverrides } from "../api/featureOverrides";
import { mergeFeatureOverrides, userFeatureKeys } from "../api/featureOverrides";
import type { TagColorKey, TagDefinitionSummary, TagScope } from "../api/tags";
import type { DemoS3User } from "./state";
import { DemoError, done, json, required, requireRgwUserManagerAccess, validateFeatureOverrideKeys, type DemoRequest } from "./http";
import { demoS3UserView } from "./s3Users";

const editableFields = [
  "name",
  "description",
  "email",
  "quota_max_objects",
  "max_buckets",
  "feature_overrides",
] as const satisfies ReadonlyArray<keyof DemoS3User>;

function updateAssociations(c: DemoRequest, user: DemoS3User): void {
  const grant = (link: Record<string, unknown>): S3UserAccessGrant => ({
    allow_manager_browser_data_access: link.allow_manager_browser_data_access === true,
    manager_access: requireRgwUserManagerAccess(link),
    browser_mode: link.browser_mode === "personal_key" || link.browser_mode === "shared_key" ? link.browser_mode : null,
  });
  if (Array.isArray(c.body.user_links)) {
    for (const candidate of c.state.users) {
      candidate.s3_user_links = (candidate.s3_user_links ?? []).filter(link => link.s3_user_id !== user.id);
    }
    const links = new Map<number, S3UserAccessGrant>();
    for (const raw of c.body.user_links) {
      if (!raw || typeof raw !== "object") throw new DemoError(422, "Invalid RGW user association");
      const link = raw as Record<string, unknown>;
      const userId = Number(link.user_id);
      required(c.state.users.find(candidate => candidate.id === userId), "Linked UI user not found");
      links.set(userId, grant(link));
    }
    for (const [userId, access] of links) {
      const candidate = required(c.state.users.find(item => item.id === userId));
      candidate.s3_user_links = [
        ...(candidate.s3_user_links ?? []),
        { s3_user_id: user.id, ...access },
      ];
    }
  }

  if (Array.isArray(c.body.group_links)) {
    for (const group of c.state.groups) {
      group.s3_user_links = group.s3_user_links.filter(link => link.s3_user_id !== user.id);
    }
    const links = new Map<number, S3UserAccessGrant>();
    for (const raw of c.body.group_links) {
      if (!raw || typeof raw !== "object") throw new DemoError(422, "Invalid RGW group association");
      const link = raw as Record<string, unknown>;
      const groupId = Number(link.group_id);
      required(c.state.groups.find(candidate => candidate.id === groupId), "Linked UI group not found");
      links.set(groupId, grant(link));
    }
    for (const [groupId, access] of links) {
      const group = required(c.state.groups.find(candidate => candidate.id === groupId));
      group.s3_user_links.push({
        s3_user_id: user.id,
        ...access,
      });
    }
  }
}

function updateTags(c: DemoRequest, user: DemoS3User): void {
  if (!Array.isArray(c.body.tags)) return;
  user.tags = c.body.tags.map((raw) => {
    if (!raw || typeof raw !== "object") throw new DemoError(422, "Invalid RGW user tag");
    const tag = raw as Record<string, unknown>;
    if (typeof tag.label !== "string" || typeof tag.color_key !== "string" || typeof tag.scope !== "string") {
      throw new DemoError(422, "Invalid RGW user tag");
    }
    const existing = user.tags.find(candidate => candidate.label === tag.label && candidate.scope === tag.scope);
    return {
      id: existing?.id ?? c.state.nextId++,
      label: tag.label,
      color_key: tag.color_key as TagColorKey,
      scope: tag.scope as TagScope,
    } satisfies TagDefinitionSummary;
  });
}

function updateQuota(user: DemoS3User, body: Record<string, unknown>): void {
  if (!("quota_max_size_bytes" in body)) return;
  if (body.quota_max_size_bytes === null) {
    user.quota_max_size_bytes = null;
    return;
  }
  if (typeof body.quota_max_size_bytes !== "number" || !Number.isInteger(body.quota_max_size_bytes) || body.quota_max_size_bytes < 0) {
    throw new DemoError(422, "Invalid RGW user quota");
  }
  user.quota_max_size_bytes = body.quota_max_size_bytes;
}

function updateUser(c: DemoRequest, user: DemoS3User): Response {
  for (const field of editableFields) {
    if (field === "feature_overrides") continue;
    if (field in c.body) Object.assign(user, { [field]: c.body[field] });
  }
  if ("feature_overrides" in c.body) {
    validateFeatureOverrideKeys(c.body.feature_overrides, userFeatureKeys);
    user.feature_overrides = mergeFeatureOverrides(
      user.feature_overrides,
      c.body.feature_overrides as UserFeatureOverrides | undefined,
    );
  }
  updateQuota(user, c.body);
  updateTags(c, user);
  updateAssociations(c, user);
  return json(demoS3UserView(c.state, user));
}

function customKey(c: DemoRequest, user: DemoS3User): Response {
  const sequence = c.state.nextId++;
  const createdAt = new Date().toISOString();
  const accessKeyId = `BRDEMOCUSTOM${user.id}${sequence}`;
  const stored: S3UserAccessKey = {
    access_key_id: accessKeyId,
    status: "Active",
    created_at: createdAt,
    is_ui_managed: false,
    is_active: true,
    is_private_access_managed: false,
    managed_connection_id: null,
    name: null,
    notes: null,
    expires_at: null,
    expiration_state: null,
    expiration_enforced_at: null,
    expiration_last_attempt_at: null,
    expiration_last_error: null,
  };
  user.keys.push(stored);
  return json({
    access_key_id: accessKeyId,
    secret_access_key: `DEMO_ONLY_SECRET_${user.id}_${sequence}`,
    created_at: createdAt,
    name: null,
    notes: null,
    expires_at: null,
    expiration_state: null,
    expiration_enforced_at: null,
    expiration_last_attempt_at: null,
    expiration_last_error: null,
  }, 201);
}

function rotateInterfaceKey(c: DemoRequest, user: DemoS3User): Response {
  const key = required(user.keys.find(candidate => candidate.is_ui_managed), "Demo interface key not found");
  key.access_key_id = `BRDEMO${user.id}R${c.state.nextId++}`;
  key.created_at = new Date().toISOString();
  key.status = "Active";
  key.is_active = true;
  return json(demoS3UserView(c.state, user));
}

export function adminS3Users(c: DemoRequest): Response | undefined {
  const detail = c.path.match(/^\/admin\/s3-users\/(\d+)$/);
  if (detail) {
    const user = required(c.state.s3Users.find(candidate => candidate.id === Number(detail[1])), "RGW user not found");
    if (c.method === "GET") return json(demoS3UserView(c.state, user));
    if (c.method === "PATCH") return updateUser(c, user);
  }

  const rotate = c.path.match(/^\/admin\/s3-users\/(\d+)\/rotate-keys$/);
  if (rotate && c.method === "POST") {
    const user = required(c.state.s3Users.find(candidate => candidate.id === Number(rotate[1])), "RGW user not found");
    return rotateInterfaceKey(c, user);
  }

  const keys = c.path.match(/^\/admin\/s3-users\/(\d+)\/keys$/);
  if (keys) {
    const user = required(c.state.s3Users.find(candidate => candidate.id === Number(keys[1])), "RGW user not found");
    if (c.method === "GET") return json(user.keys);
    if (c.method === "POST") return customKey(c, user);
  }

  const key = c.path.match(/^\/admin\/s3-users\/(\d+)\/keys\/([^/]+)(?:\/(status))?$/);
  if (key) {
    const user = required(c.state.s3Users.find(candidate => candidate.id === Number(key[1])), "RGW user not found");
    const accessKeyId = decodeURIComponent(key[2]);
    const stored = required(user.keys.find(candidate => candidate.access_key_id === accessKeyId), "RGW access key not found");
    if (stored.is_ui_managed) throw new DemoError(409, "Rotate the demo interface key instead");
    if (key[3] === "status" && c.method === "PUT") {
      stored.is_active = c.body.active === true;
      stored.status = stored.is_active ? "Active" : "Inactive";
      return json(stored);
    }
    if (!key[3] && c.method === "DELETE") {
      user.keys = user.keys.filter(candidate => candidate !== stored);
      return done();
    }
  }
  return undefined;
}
