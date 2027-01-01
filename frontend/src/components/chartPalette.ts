/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useOptionalTheme } from "./theme";

/**
 * Reading palette shared by the charts: axis lines and tick labels, and grid
 * lines. The values mirror the `--ui-text-muted` and `--ui-border` tokens of
 * each theme so every chart stays readable in light and dark. They stay away
 * from the primary scale, which the branding accent can replace at runtime.
 */
export const CHART_READING_PALETTE = {
  light: {
    /** Mirrors `--ui-text-muted` on the light theme. */
    axis: "#51617c",
    /** Mirrors `--ui-border` on the light theme. */
    grid: "#dbe3ee",
  },
  dark: {
    /** Mirrors `--ui-text-muted` on the dark theme. */
    axis: "#9aa8bd",
    /** Mirrors `--ui-border` on the dark theme. */
    grid: "rgba(148, 163, 184, 0.22)",
  },
} as const;

type ChartReadingPalette = {
  /** Axis line and tick labels; 4.5:1 or better on the chart surfaces. */
  axis: string;
  /** Grid lines, kept below the labels. */
  grid: string;
};

/** Returns the chart reading palette of the active UI theme. */
export function useChartPalette(): ChartReadingPalette {
  const theme = useOptionalTheme() ?? "light";
  return CHART_READING_PALETTE[theme];
}