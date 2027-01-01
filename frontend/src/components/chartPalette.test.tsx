/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { renderHook } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it } from "vitest";

import { CLIENT_STORAGE_KEYS, removeClientStorage, writeClientStorage } from "../utils/clientStorage";
import { CHART_READING_PALETTE, useChartPalette } from "./chartPalette";
import { ThemeProvider } from "./theme";

function channelLuminance(value: number): number {
  const channel = value / 255;
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
}

function relativeLuminance(hex: string): number {
  const match = /^#([\da-f]{2})([\da-f]{2})([\da-f]{2})$/i.exec(hex);
  expect(match, `unexpected hex color ${hex}`).toBeTruthy();
  const [red, green, blue] = match!.slice(1).map((part) => parseInt(part, 16));
  return 0.2126 * channelLuminance(red) + 0.7152 * channelLuminance(green) + 0.0722 * channelLuminance(blue);
}

function contrastRatio(foreground: string, background: string): number {
  const first = relativeLuminance(foreground);
  const second = relativeLuminance(background);
  const [lighter, darker] = first >= second ? [first, second] : [second, first];
  return (lighter + 0.05) / (darker + 0.05);
}

describe("chart reading palette", () => {
  afterEach(() => {
    removeClientStorage(CLIENT_STORAGE_KEYS.theme);
    document.documentElement.classList.remove("dark");
  });

  it("keeps axis labels at 4.5:1 on both chart surfaces in each theme", () => {
    // Charts sit on the muted page surface or on a card surface.
    expect(contrastRatio(CHART_READING_PALETTE.light.axis, "#f8fafc")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(CHART_READING_PALETTE.light.axis, "#ffffff")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(CHART_READING_PALETTE.dark.axis, "#151a22")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(CHART_READING_PALETTE.dark.axis, "#11161d")).toBeGreaterThanOrEqual(4.5);
  });

  it("mirrors the light and dark UI theme tokens", () => {
    const css = readFileSync(resolve(process.cwd(), "src/index.css"), "utf8");
    const lightBlock = /:root\s*\{([\s\S]*?)\}/.exec(css)?.[1] ?? "";
    const darkBlock = /:root\.dark\s*\{([\s\S]*?)\}/.exec(css)?.[1] ?? "";
    const token = (block: string, name: string) =>
      new RegExp(`${name}:\\s*([^;]+);`).exec(block)?.[1]?.trim().replace(/\s+/g, " ");

    expect(CHART_READING_PALETTE.light.axis).toBe(token(lightBlock, "--ui-text-muted"));
    expect(CHART_READING_PALETTE.light.grid).toBe(token(lightBlock, "--ui-border"));
    expect(CHART_READING_PALETTE.dark.axis).toBe(token(darkBlock, "--ui-text-muted"));
    expect(CHART_READING_PALETTE.dark.grid).toBe(token(darkBlock, "--ui-border"));
  });

  it("returns the light palette on detached surfaces and without a theme provider", () => {
    const { result } = renderHook(() => useChartPalette());
    expect(result.current).toEqual(CHART_READING_PALETTE.light);
  });

  it("follows the active theme", () => {
    writeClientStorage(CLIENT_STORAGE_KEYS.theme, "dark");
    const wrapper = ({ children }: { children: ReactNode }) => <ThemeProvider>{children}</ThemeProvider>;
    const { result } = renderHook(() => useChartPalette(), { wrapper });
    expect(result.current).toEqual(CHART_READING_PALETTE.dark);
  });
});