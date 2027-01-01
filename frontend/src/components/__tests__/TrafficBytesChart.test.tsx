/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CLIENT_STORAGE_KEYS, removeClientStorage, writeClientStorage } from "../../utils/clientStorage";
import { CHART_READING_PALETTE } from "../chartPalette";
import { ThemeProvider } from "../theme";
import TrafficBytesChart from "../TrafficBytesChart";

const rechartsCalls = vi.hoisted(() => [] as Array<{ component: string; props: Record<string, unknown> }>);

vi.mock("recharts", () => {
  const record = (component: string) => (props: Record<string, unknown>) => {
    rechartsCalls.push({ component, props });
    return null;
  };
  const Passthrough = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  return {
    Bar: record("Bar"),
    BarChart: Passthrough,
    CartesianGrid: record("CartesianGrid"),
    Legend: record("Legend"),
    ResponsiveContainer: Passthrough,
    Tooltip: () => null,
    XAxis: record("XAxis"),
    YAxis: record("YAxis"),
  };
});

const series = [
  { timestamp: "2026-11-16T00:00:00Z", bytes_in: 1024, bytes_out: 2048, ops: 3, success_ops: 3 },
  { timestamp: "2026-11-17T00:00:00Z", bytes_in: 2048, bytes_out: 1024, ops: 4, success_ops: 4 },
];

function renderChart() {
  return render(
    <ThemeProvider>
      <TrafficBytesChart window="week" series={series} start="2026-11-16T00:00:00Z" end="2026-11-17T00:00:00Z" />
    </ThemeProvider>,
  );
}

describe("TrafficBytesChart", () => {
  afterEach(() => {
    rechartsCalls.length = 0;
    removeClientStorage(CLIENT_STORAGE_KEYS.theme);
    document.documentElement.classList.remove("dark");
  });

  it("draws axes and grid from the light reading palette and keeps the series colors", () => {
    renderChart();

    const strokeOf = (component: string) => rechartsCalls.find((call) => call.component === component)?.props.stroke;
    expect(strokeOf("XAxis")).toBe(CHART_READING_PALETTE.light.axis);
    expect(strokeOf("YAxis")).toBe(CHART_READING_PALETTE.light.axis);
    expect(strokeOf("CartesianGrid")).toBe(CHART_READING_PALETTE.light.grid);

    const fills = rechartsCalls.filter((call) => call.component === "Bar").map((call) => call.props.fill);
    expect(fills).toEqual(["#0EA5E9", "#4F46E5"]);
  });

  it("follows the dark theme", () => {
    writeClientStorage(CLIENT_STORAGE_KEYS.theme, "dark");
    renderChart();

    const strokeOf = (component: string) => rechartsCalls.find((call) => call.component === component)?.props.stroke;
    expect(strokeOf("XAxis")).toBe(CHART_READING_PALETTE.dark.axis);
    expect(strokeOf("YAxis")).toBe(CHART_READING_PALETTE.dark.axis);
    expect(strokeOf("CartesianGrid")).toBe(CHART_READING_PALETTE.dark.grid);
  });
});