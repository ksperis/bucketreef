/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { WorkspaceEndpointIncidentEntry } from "../api/healthchecks";
import WorkspaceIncidentsCard from "./WorkspaceIncidentsCard";

function incident(endpoint_id: number, endpoint_name: string, start: string, ongoing = false): WorkspaceEndpointIncidentEntry {
  return {
    endpoint_id,
    endpoint_name,
    endpoint_url: null,
    status: "down",
    start,
    end: ongoing ? null : "2026-06-05T14:00:00Z",
    duration_minutes: ongoing ? null : 60,
    check_mode: "http",
    ongoing,
    recent: true,
  };
}

describe("WorkspaceIncidentsCard", () => {
  it("prioritizes ongoing incidents and orders resolved incidents by UTC start time", () => {
    render(<WorkspaceIncidentsCard loading={false} incidents={[
      incident(1, "Middle endpoint", "2026-06-05T12:00:00"),
      incident(2, "Earliest endpoint", "2026-06-05T11:00:00Z"),
      incident(3, "Ongoing endpoint", "2026-06-05T10:00:00Z", true),
      incident(4, "Latest endpoint", "2026-06-05T13:00:00Z"),
    ]} />);

    expect(screen.getAllByText(/^(Ongoing|Latest|Middle|Earliest) endpoint$/).map((node) => node.textContent)).toEqual([
      "Ongoing endpoint",
      "Latest endpoint",
      "Middle endpoint",
      "Earliest endpoint",
    ]);
  });
});
