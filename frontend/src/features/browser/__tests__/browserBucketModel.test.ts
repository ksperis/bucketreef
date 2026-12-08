import { describe, expect, it } from "vitest";
import { ApiError } from "../../../api/client";
import {
  buildBrowserBucketPresentation,
  extractBucketListError,
  normalizeBrowserListingIssue,
  splitBucketPanelBuckets,
} from "../browserBucketModel";

const text = (message: string, values?: Record<string, string | number>) =>
  message.replace(/\{(\w+)\}/g, (_match, key: string) =>
    String(values?.[key] ?? `{${key}}`),
  );

describe("browserBucketModel", () => {
  it("pins the active bucket even when it is missing from the loaded page", () => {
    const result = splitBucketPanelBuckets("bucket-9", [{ name: "bucket-1" }, { name: "bucket-2" }]);

    expect(result.currentBucket).toEqual({ name: "bucket-9", creation_date: null });
    expect(result.otherBuckets.map((bucket) => bucket.name)).toEqual(["bucket-1", "bucket-2"]);
  });

  it("projects bucket catalogue state into selector and sidebar presentation", () => {
    const result = buildBrowserBucketPresentation({
      activeBucketName: "beta",
      bucketItems: [
        { name: "alpha", display_name: "Alpha data" },
        { name: "beta", display_name: "Beta data" },
      ],
      bucketTotalCount: 2,
      hasExecutionContext: true,
      loadingBuckets: false,
      lockedBucketName: "",
      selectorWorkspaceNoun: "bucket",
      selectorWorkspaceNounPlural: "buckets",
      text,
      usePortalWorkspaceLabels: false,
    });

    expect(result.buttonLabel).toBe("Beta data");
    expect(result.buttonActionLabel).toBe("Select bucket");
    expect(result.currentBucket?.name).toBe("beta");
    expect(result.selectorNeedsAttention).toBe(false);
    expect(result.sidebarRows.map((bucket) => bucket.name)).toEqual(["alpha", "beta"]);
  });

  it.each([
    ["bucket", "buckets", false],
    ["storage space", "storage spaces", true],
  ] as const)("uses a short visible selector label for %s", (noun, plural, portal) => {
    const result = buildBrowserBucketPresentation({
      activeBucketName: "",
      bucketItems: [{ name: "research" }],
      bucketTotalCount: 1,
      hasExecutionContext: true,
      loadingBuckets: false,
      lockedBucketName: "",
      selectorWorkspaceNoun: noun,
      selectorWorkspaceNounPlural: plural,
      text,
      usePortalWorkspaceLabels: portal,
    });

    expect(result.buttonLabel).toBe("Select");
    expect(result.buttonActionLabel).toBe(`Select ${noun}`);
    expect(result.selectorNeedsAttention).toBe(true);
  });

  it("prefers the locked label over storage-space metadata", () => {
    const result = buildBrowserBucketPresentation({
      activeBucketName: "technical-name",
      bucketItems: [
        {
          name: "technical-name",
          display_name: "Research Data",
          workspace_label: "Storage Space",
        },
      ],
      bucketTotalCount: 1,
      hasExecutionContext: true,
      loadingBuckets: false,
      lockedBucketLabel: "Locked Research Data",
      lockedBucketName: "technical-name",
      selectorWorkspaceNoun: "storage space",
      selectorWorkspaceNounPlural: "storage spaces",
      text,
      usePortalWorkspaceLabels: true,
    });

    expect(result.displayNameByName.get("technical-name")).toBe(
      "Locked Research Data",
    );
    expect(result.buttonLabel).toBe("Locked Research Data");
    expect(result.buttonActionLabel).toBe("Selected storage space");
  });

  it("normalizes access denied listing errors", () => {
    const issue = normalizeBrowserListingIssue(
      new ApiError("Request failed", {
        response: { status: 403, data: { detail: "Forbidden by policy" }, headers: {} },
      }),
      "Fallback message",
    );

    expect(issue).toEqual({
      kind: "access_denied",
      title: "Listing is not available for this bucket.",
      description:
        "The current credentials cannot list objects or folders in this bucket.",
      technicalDetail: "Forbidden by policy",
    });
  });

  it("normalizes non-access listing failures as request errors", () => {
    const issue = normalizeBrowserListingIssue(
      new Error("Network Error"),
      "Fallback message",
    );

    expect(issue).toEqual({
      kind: "request_failed",
      title: "Unable to load objects for this bucket.",
      description: "Retry in a moment.",
      technicalDetail: "Fallback message",
    });
  });

  it("rephrases bucket-list access denial using the active vocabulary", () => {
    const error = new ApiError("Request failed", {
      response: {
        status: 403,
        data: { detail: "Policy rejected the catalogue request" },
        headers: {},
      },
    });

    expect(extractBucketListError(error, false)).toContain(
      "not allowed to list buckets",
    );
    expect(extractBucketListError(error, true)).toContain(
      "not allowed to list Storage Spaces",
    );
  });

  it("does not infer bucket-list authorization from error wording", () => {
    const error = new ApiError("Request failed", {
      response: {
        status: 500,
        data: { detail: "AccessDenied while calling ListBuckets" },
        headers: {},
      },
    });

    expect(extractBucketListError(error, false)).toBe(
      "AccessDenied while calling ListBuckets",
    );
    expect(normalizeBrowserListingIssue(error, "Fallback message").kind).toBe(
      "request_failed",
    );
  });

  it("preserves unrelated bucket-list errors", () => {
    expect(extractBucketListError(new Error("Network unavailable"), false)).toBe(
      "Network unavailable",
    );
  });
});
