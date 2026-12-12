import { quotaSizeBytes } from "../../utils/quotaUnits";
import { buildAdminQuotaSizeEditorValue } from "./adminQuotaForm";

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
