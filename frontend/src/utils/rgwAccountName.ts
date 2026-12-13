/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { hasUnpairedSurrogate } from "./unicode";

export function rgwAccountNameFormatError(value: string): string | undefined {
  if (value.includes("$")) return "Account name must not contain '$'.";
  if (value.includes(":")) return "Account name must not contain ':'.";
  if (hasUnpairedSurrogate(value)) return "Account name must be valid UTF-8.";
  return undefined;
}
