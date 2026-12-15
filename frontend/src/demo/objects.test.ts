/* Copyright (c) 2026 Laurent Barbe. Licensed under the Apache License, Version 2.0. */
import { describe, expect, it } from "vitest";
import { buckets } from "./buckets";
import { objectListing, objects } from "./objects";
import { createSeed, newBucket, putObject, settings } from "./state";
import { currentUser, type DemoRequest } from "./http";

function fixture() {
  const state = createSeed();
  const account = state.accounts[0];
  account.user_links.push({
    user_id: currentUser(state, "admin").id, user_email: "admin@example.test",
    user_full_name: null, user_avatar: null,
    manager_role: null, portal_role: null, allow_manager_browser_data_access: false, browser_mode: "personal_iam",
  });
  const bucket = newBucket("browser-fixture", account);
  state.buckets = [bucket];
  const request = (body: Record<string, unknown>, action = "copy"): DemoRequest => ({ state, body, method: "POST", path: `/browser/buckets/${bucket.name}/${action}`, url: new URL(`https://demo.test/?context_id=${account.id}`), request: new Request("https://demo.test"), persona: "admin", user: currentUser(state, "admin") });
  return { state, bucket, request };
}

describe("demo Browser evolutions", () => {
  it("preserves exact keys, current-only moves", async () => {
    const { bucket, request } = fixture();
    putObject(bucket, " étude//x.txt ", new Blob(["older"]), false);
    const source = putObject(bucket, " étude//x.txt ", new Blob(["current"]), false);
    const older = source.versions[1].version_id;
    const payload = { source_bucket: bucket.name, source_key: source.key, destination_key: " étude//y.txt ", move: true };
    const result = await objects(request(payload));
    expect(await result!.json()).toMatchObject({ message: "ok" });
    expect(source.versions[0].deleted).toBe(true);
    expect(source.versions.some(version => version.version_id === older)).toBe(true);
    expect(bucket.objects.find(object => object.key === payload.destination_key)?.versions[0].size).toBe(7);
  });
  it("pages combined listings and includes empty markers only for operation manifests", () => {
    const { bucket } = fixture();
    for (const key of ["docs/", "docs/empty/", "docs/a.csv", "docs/b.txt"]) putObject(bucket, key, new Blob(key.endsWith("/") ? [] : ["data"]), false);
    const list = (query: string) => objectListing(bucket, new URL(`https://demo.test/?prefix=docs%2F&${query}`));
    const normal = list("recursive=true&item_type=file");
    expect(normal.objects.map(object => object.key)).toEqual(["docs/a.csv", "docs/b.txt"]);
    expect(list("recursive=true&include_folder_markers=true&item_type=file").objects).toHaveLength(4);
    const first = list("max_keys=1");
    expect(first.prefixes).toEqual(["docs/empty/"]); expect(first.objects).toEqual([]);
    expect(list(`max_keys=1&continuation_token=${first.next_continuation_token}`).objects[0].key).toBe("docs/a.csv");
  });
  it("preserves the Browser workspace on simulated direct-upload presigns", async () => {
    const { state, request } = fixture();
    const demoRequest = request({ key: "report.txt", operation: "put_object", content_type: "text/plain" }, "presign");
    demoRequest.persona = "manager";
    demoRequest.user = currentUser(state, "manager");
    demoRequest.request = new Request(demoRequest.url, { headers: { "X-S3-Workspace": "manager-browser" } });

    state.accounts[0].user_links.find(link => link.user_id === demoRequest.user.id)!.allow_manager_browser_data_access = true;
    const previous = settings.general.browser_manager_enabled;
    settings.general.browser_manager_enabled = true;
    try {
      const response = await objects(demoRequest);

      expect(await response!.json()).toMatchObject({
        method: "PUT",
        headers: { "Content-Type": "text/plain", "X-S3-Workspace": "manager-browser" },
      });
    } finally {
      settings.general.browser_manager_enabled = previous;
    }
  });
});

describe("demo Manager object preview", () => {
  it("serves the Manager bucket object-listing contract", async () => {
    const state = createSeed();
    const path = "/manager/buckets/alpine-documents/objects";
    const url = new URL(`https://demo.test/api${path}?context_id=104`);
    const response = buckets({
      state,
      body: {},
      method: "GET",
      path,
      url,
      request: new Request(url),
      persona: "manager",
      user: currentUser(state, "manager"),
    });

    expect(response).toBeDefined();
    expect(await response!.json()).toMatchObject({
      prefix: "",
      objects: expect.arrayContaining([
        expect.objectContaining({ key: "README.txt" }),
        expect.objectContaining({ key: "quarterly-report.csv" }),
      ]),
      prefixes: ["exports/"],
      is_truncated: false,
      next_continuation_token: null,
    });
  });
});
