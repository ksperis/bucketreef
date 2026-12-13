import { quotaSizeBytes } from "../../utils/quotaUnits";
import { adminQuotaChanged, adminQuotaChanges, buildAdminQuotaSizeEditorValue } from "./adminQuotaForm";

describe("buildAdminQuotaSizeEditorValue", () => {
  it("keeps missing and whole GiB quota values in GiB", () => {
    expect(buildAdminQuotaSizeEditorValue()).toEqual({ value: "", unit: "GiB" });
    expect(buildAdminQuotaSizeEditorValue(null)).toEqual({ value: "", unit: "GiB" });
    expect(buildAdminQuotaSizeEditorValue(4 * 1024 ** 3)).toEqual({ value: "4", unit: "GiB" });
  });

  it("presents fractional GiB quota values as MiB", () => {
    expect(buildAdminQuotaSizeEditorValue(512 * 1024 ** 2)).toEqual({ value: "512", unit: "MiB" });
  });

  it.each([0, 512 * 1024 ** 2 + 1024, 1024, 1024 ** 4 + 1024])("keeps an exact GiB value when converting it to whole MiB would change the limit: %s", value => {
    const editor = buildAdminQuotaSizeEditorValue(value);
    expect(editor).toEqual({ value: String(value / 1024 ** 3), unit: "GiB" });
    expect(quotaSizeBytes(editor.value, editor.unit)).toBe(value);
  });
});

describe("adminQuotaChanges", () => {
  const baseline = {
    quota_max_size_value: "1",
    quota_max_size_unit: "GiB" as const,
    quota_max_objects: "100",
  };

  it("omits unchanged quota dimensions", () => {
    expect(adminQuotaChanges(baseline, baseline)).toEqual({});
    expect(adminQuotaChanged(baseline, baseline)).toBe(false);
  });

  it("emits only the storage dimension when its value or unit changes", () => {
    expect(adminQuotaChanges({ ...baseline, quota_max_size_value: "2" }, baseline))
      .toEqual({ quota_max_size_bytes: 2 * 1024 ** 3 });
    expect(adminQuotaChanges({ ...baseline, quota_max_size_unit: "MiB" }, baseline))
      .toEqual({ quota_max_size_bytes: 1024 ** 2 });
  });

  it("emits only the object dimension when its value changes", () => {
    expect(adminQuotaChanges({ ...baseline, quota_max_objects: "200" }, baseline))
      .toEqual({ quota_max_objects: 200 });
  });

  it("preserves explicit clears and ignores unit changes for an empty storage quota", () => {
    expect(adminQuotaChanges({ ...baseline, quota_max_size_value: "" }, baseline))
      .toEqual({ quota_max_size_bytes: null });
    expect(adminQuotaChanges({ ...baseline, quota_max_objects: "" }, baseline))
      .toEqual({ quota_max_objects: null });
    const empty = { ...baseline, quota_max_size_value: "" };
    expect(adminQuotaChanges({ ...empty, quota_max_size_unit: "MiB" }, empty)).toEqual({});
    expect(adminQuotaChanged({ ...empty, quota_max_size_unit: "MiB" }, empty)).toBe(false);
  });
});
