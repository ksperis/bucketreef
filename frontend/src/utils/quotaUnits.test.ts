import {
  MAX_QUOTA_BYTES, QUOTA_SIZE_UNIT_BYTES, QUOTA_SIZE_UNITS, compareQuotaBytes, quotaBytesToUnitValue,
  quotaValueToBytes, sumQuotaBytes,
} from "./quotaUnits";

describe("quota size units", () => {
  it("defines the canonical API units", () => {
    expect(QUOTA_SIZE_UNITS).toEqual(["MiB", "GiB", "TiB"]);
  });

  it("maps each canonical unit to its byte factor", () => {
    expect(QUOTA_SIZE_UNIT_BYTES).toEqual({
      MiB: 1024 ** 2,
      GiB: 1024 ** 3,
      TiB: 1024 ** 4,
    });
  });
});

describe("quotaValueToBytes", () => {
  it("converts whole and fractional quantities to exact decimal byte strings", () => {
    expect(quotaValueToBytes("3", "GiB")).toBe("3221225472");
    expect(quotaValueToBytes("2.5", "GiB")).toBe("2684354560");
    expect(quotaValueToBytes("0.5", "MiB")).toBe("524288");
    expect(quotaValueToBytes(" 3 ", "GiB")).toBe("3221225472");
  });

  it("truncates sub-unit fractions instead of rounding through a float", () => {
    // 1.4999999999 GiB is 1610612735.89... bytes: exact truncation keeps it
    // below the 1.5 GiB boundary a Number conversion would round to.
    expect(quotaValueToBytes("1.4999999999", "GiB")).toBe("1610612735");
    expect(quotaValueToBytes("0.0000001", "MiB")).toBeNull();
  });

  it("rejects non-decimal, non-positive and out-of-range quantities", () => {
    for (const value of ["", " ", "abc", "-1", "1e3", "1.2.3", "٣"]) {
      expect(quotaValueToBytes(value, "GiB")).toBeNull();
    }
    expect(quotaValueToBytes("0", "GiB")).toBeNull();
    expect(quotaValueToBytes("0.0", "GiB")).toBeNull();
    // The SQL BIGINT bound stays enforced on the client exactly as on the server.
    expect(quotaValueToBytes("8388608", "TiB")).toBeNull();
    expect(quotaValueToBytes("9223372036854775808", "MiB")).toBeNull();
  });
});

describe("quota byte string arithmetic", () => {
  it("orders quantities exactly beyond the float-safe integer range", () => {
    // Number("9007199254740993") collapses to the same value as 2**53.
    expect(compareQuotaBytes("9007199254740993", "9007199254740992")).toBe(1);
    expect(compareQuotaBytes("9007199254740992", "9007199254740993")).toBe(-1);
    expect(compareQuotaBytes("100", "100")).toBe(0);
    // Lexicographic comparison would rank "99" above "100".
    expect(compareQuotaBytes("99", "100")).toBe(-1);
    // available_bytes can go negative while an allocation over-assigns.
    expect(compareQuotaBytes("-5", "0")).toBe(-1);
  });

  it("sums quantities exactly beyond the float-safe integer range", () => {
    // Number arithmetic would collapse 2**53 + 1 + 1 back to 2**53.
    expect(sumQuotaBytes(["9007199254740993", "1"])).toBe("9007199254740994");
    expect(sumQuotaBytes([])).toBe("0");
    // The operands are exact decimal literals: String(2 ** 62) would itself
    // round-trip to "4611686018427388000", the shortest form of that float.
    expect(sumQuotaBytes(["4611686018427387904", "4611686018427387904", "1"]))
      .toBe("9223372036854775809");
  });
});

describe("quotaBytesToUnitValue", () => {
  it("expands byte quantities into finite decimal unit values", () => {
    expect(quotaBytesToUnitValue("2097152", "MiB")).toBe("2");
    expect(quotaBytesToUnitValue("1572864", "MiB")).toBe("1.5");
    expect(quotaBytesToUnitValue("1", "GiB")).toBe("0.000000000931322574615478515625");
  });

  it("round-trips exactly at the float boundary and the SQL BIGINT bound", () => {
    for (const bytes of ["9007199254740993", String(MAX_QUOTA_BYTES), "1048577", "1"]) {
      for (const unit of QUOTA_SIZE_UNITS) {
        expect(quotaValueToBytes(quotaBytesToUnitValue(bytes, unit), unit)).toBe(bytes);
      }
    }
  });

  it("round-trips the largest TiB quantity exactly", () => {
    // 2**63 - 1 bytes is 8388607 TiB plus (2**40 - 1)/2**40, whose exact
    // decimal expansion is (10**40 - 5**40)/10**40 — forty digits, no rounding.
    const fraction = (10n ** 40n - 5n ** 40n).toString().padStart(40, "0");
    expect(quotaBytesToUnitValue(String(MAX_QUOTA_BYTES), "TiB")).toBe(`8388607.${fraction}`);
    expect(quotaValueToBytes(quotaBytesToUnitValue(String(MAX_QUOTA_BYTES), "TiB"), "TiB"))
      .toBe(String(MAX_QUOTA_BYTES));
  });
});
