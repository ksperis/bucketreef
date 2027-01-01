/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { UsageHistoryTrendResponse } from "../../api/usageHistory";

import { CLIENT_STORAGE_KEYS, removeClientStorage, writeClientStorage } from "../../utils/clientStorage";
import { CHART_READING_PALETTE } from "../chartPalette";
import { ThemeProvider } from "../theme";
import UsageHistoryTrendsSection from "../UsageHistoryTrendsSection";

const rechartsCalls = vi.hoisted(() => [] as Array<{ component: string; props: Record<string, unknown> }>);

vi.mock("recharts", () => {
  const record = (component: string) => (props: Record<string, unknown>) => {
    rechartsCalls.push({ component, props });
    return null;
  };
  const Passthrough = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  return {
    Area: record("Area"),
    AreaChart: Passthrough,
    CartesianGrid: record("CartesianGrid"),
    Legend: record("Legend"),
    Line: record("Line"),
    LineChart: Passthrough,
    ResponsiveContainer: Passthrough,
    Tooltip: () => null,
    XAxis: record("XAxis"),
    YAxis: record("YAxis"),
  };
});

const trends: UsageHistoryTrendResponse = {
  window: "week",
  granularity: "daily",
  available: true,
  unavailable_reason: null,
  points: [
    {
      period_start: "2026-11-16T00:00:00Z",
      used_bytes: 1024,
      used_objects: 10,
      bucket_count: 2,
      max_usage_ratio_pct: null,
      subjects_count: 1,
      samples_count: 1,
      collected_at: null,
    },
    {
      period_start: "2026-11-17T00:00:00Z",
      used_bytes: 2048,
      used_objects: 12,
      bucket_count: 3,
      max_usage_ratio_pct: null,
      subjects_count: 1,
      samples_count: 1,
      collected_at: null,
    },
  ],
  summary: {
    total_records: 2,
    points_count: 2,
    subjects_count: 1,
    latest_used_bytes: 2048,
    latest_used_objects: 12,
    latest_bucket_count: 3,
    latest_collected_at: null,
    max_usage_ratio_pct: null,
  },
};

function renderSection() {
  return render(
    <ThemeProvider>
      <UsageHistoryTrendsSection trends={trends} window="week" onWindowChange={() => undefined} />
    </ThemeProvider>,
  );
}

function strokesOf(component: string) {
  return rechartsCalls.filter((call) => call.component === component).map((call) => call.props.stroke);
}

describe("UsageHistoryTrendsSection", () => {
  afterEach(() => {
    rechartsCalls.length = 0;
    removeClientStorage(CLIENT_STORAGE_KEYS.theme);
    document.documentElement.classList.remove("dark");
  });

  it("draws both charts from the light reading palette and keeps the series colors", () => {
    renderSection();

    expect(strokesOf("XAxis")).toEqual([CHART_READING_PALETTE.light.axis, CHART_READING_PALETTE.light.axis]);
    expect(strokesOf("YAxis")).toEqual([CHART_READING_PALETTE.light.axis, CHART_READING_PALETTE.light.axis]);
    expect(strokesOf("CartesianGrid")).toEqual([CHART_READING_PALETTE.light.grid, CHART_READING_PALETTE.light.grid]);

    const area = rechartsCalls.find((call) => call.component === "Area");
    expect(area?.props.stroke).toBe("#4F46E5");
    expect(area?.props.fill).toBe("#4F46E5");
    expect(strokesOf("Line")).toEqual(["#0EA5E9", "#14B8A6"]);
  });

  it("follows the dark theme", () => {
    writeClientStorage(CLIENT_STORAGE_KEYS.theme, "dark");
    renderSection();

    expect(strokesOf("XAxis")).toEqual([CHART_READING_PALETTE.dark.axis, CHART_READING_PALETTE.dark.axis]);
    expect(strokesOf("CartesianGrid")).toEqual([CHART_READING_PALETTE.dark.grid, CHART_READING_PALETTE.dark.grid]);
  });
});