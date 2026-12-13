import { describe, expect, it } from "vitest";

import { hasUnpairedSurrogate } from "./unicode";

describe("hasUnpairedSurrogate", () => {
  it.each([
    ["ASCII", "bucket", false],
    ["a valid surrogate pair", "account 😀", false],
    ["an unpaired high surrogate", "invalid\ud800", true],
    ["an unpaired low surrogate", "invalid\udc00", true],
    ["a high surrogate followed by a non-low surrogate", "\ud800x", true],
    ["a reversed surrogate pair", "\udc00\ud800", true],
  ])("detects %s", (_description, value, expected) => {
    expect(hasUnpairedSurrogate(value)).toBe(expected);
  });
});
