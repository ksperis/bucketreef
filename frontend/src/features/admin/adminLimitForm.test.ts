import { adminNumericLimitChanges } from "./adminLimitForm";

describe("adminNumericLimitChanges", () => {
  it("omits unchanged limits and emits only changed fields", () => {
    const baseline = { max_buckets: "10", max_users: "20" };
    expect(adminNumericLimitChanges(baseline, baseline, ["max_buckets", "max_users"]))
      .toEqual({});
    expect(adminNumericLimitChanges(
      { ...baseline, max_buckets: "12" },
      baseline,
      ["max_buckets", "max_users"],
    )).toEqual({ max_buckets: 12 });
  });

  it("preserves explicit clears as null", () => {
    const baseline = { max_buckets: "10", max_users: "20" };
    expect(adminNumericLimitChanges(
      { ...baseline, max_users: "" },
      baseline,
      ["max_buckets", "max_users"],
    )).toEqual({ max_users: null });
  });
});
