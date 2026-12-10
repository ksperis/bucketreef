import { describe, expect, it } from "vitest";
import { buckets } from "./buckets";
import { demoBrowserCorsRule, demoBrowserCorsStatus, enableDemoBrowserCors } from "./cors";
import { currentUser, type DemoRequest } from "./http";
import { readModels } from "./readModels";
import { bucketView, createSeed, newBucket } from "./state";

describe("demo bucket CORS", () => {
  it("enables direct transfers for all seeded and newly created buckets", () => {
    const state = createSeed();
    for (const bucket of [...state.buckets, newBucket("new-demo-bucket", state.accounts[0])]) {
      expect(demoBrowserCorsStatus(bucket.config.cors, location.origin).enabled).toBe(true);
      expect(bucketView(bucket).features?.cors?.state).toBe("enabled");
    }
  });

  it("preserves existing rules and adds the demo origin once during migration", () => {
    const existing = { rules: [{ AllowedOrigins: ["https://other.example"], AllowedMethods: ["GET"] }] };
    const migrated = enableDemoBrowserCors(existing);
    expect(migrated.rules).toEqual([...existing.rules, demoBrowserCorsRule()]);
    expect(enableDemoBrowserCors(migrated)).toEqual(migrated);
    expect(demoBrowserCorsStatus(migrated, "https://other.example").enabled).toBe(false);
    expect(demoBrowserCorsStatus(migrated, location.origin).enabled).toBe(true);
  });

  it("preserves Browser CORS configuration while allowing local demo transfers", async () => {
    const state = createSeed();
    const url = new URL(`/api/browser/buckets/helios-documents/cors?context_id=conn-303&origin=${encodeURIComponent(location.origin)}`, location.origin);
    const request: DemoRequest = { state, url, path: url.pathname.slice(4), method: "GET", body: {}, request: new Request(url), persona: "browser-user", user: currentUser(state, "browser-user") };
    expect(readModels(request)).toBeUndefined();
    expect(await buckets(request)!.json()).toMatchObject({ enabled: true, rules: [{ allowed_origins: [location.origin], allowed_methods: ["GET", "PUT", "POST", "DELETE", "HEAD"], expose_headers: expect.arrayContaining(["ETag"]) }] });
    const bucket = state.buckets.find(item => item.name === "helios-documents")!;
    bucket.config.cors = { rules: [] };
    expect(await buckets(request)!.json()).toEqual({ enabled: true, rules: [] });
    url.searchParams.set("origin", "https://other.example");
    expect(await buckets(request)!.json()).toEqual({ enabled: false, rules: [] });
  });
});
