/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { buildCephAdminBucket } from "../../test/cephAdmin";
import BucketOpsTable, { type BucketOpsTableColumn } from "./BucketOpsTable";
import { BucketOpsNameCell } from "./BucketOpsTableCells";

const columns: BucketOpsTableColumn[] = [
  {
    id: "select",
    label: "",
    header: <input aria-label="Select all" type="checkbox" />,
    render: (bucket) => (
      <input aria-label={`Select ${bucket.name}`} type="checkbox" />
    ),
  },
  {
    id: "name",
    label: "Name",
    field: "name",
    render: (bucket) => bucket.name,
  },
  {
    id: "used_bytes",
    label: "Used",
    field: "used_bytes",
    expensive: true,
    render: (bucket) => bucket.used_bytes,
  },
];

const bucket = buildCephAdminBucket("archive", {
  tenant: "tenant-a",
  used_bytes: 42,
});

describe("BucketOpsTable", () => {
  it("marks identity columns for responsive pinning and preserves loading and sorting", () => {
    const onSort = vi.fn();
    const { container } = render(
      <BucketOpsTable
        columns={columns}
        detailLoadingColumnIds={new Set(["used_bytes"])}
        items={[bucket]}
        loadingDetails
        onSort={onSort}
        showAdvancedFilter
        sort={{ field: "name", direction: "asc" }}
        status="ready"
        usageFeatureEnabled
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Name/ }));

    expect(onSort).toHaveBeenCalledWith("name");
    expect(screen.getByRole("columnheader", { name: "Select all" })).toHaveClass(
      "bucket-ops-table-select",
    );
    expect(screen.getByText("archive").closest("td")).toHaveClass(
      "bucket-ops-table-name",
    );
    expect(screen.getByRole("columnheader", { name: "Used" })).toHaveClass(
      "animate-pulse",
    );
    expect(screen.getByText("42").closest("td")).toHaveClass(
      "animate-pulse",
      "bg-amber-100/70",
    );
    expect(container.firstElementChild).toHaveClass("overflow-x-hidden");
    expect(screen.getByRole("region", { name: "Bucket list" })).toHaveAttribute("tabindex", "-1");
  });

  it("disables statistics sorting when usage data is unavailable", () => {
    render(
      <BucketOpsTable
        columns={columns}
        detailLoadingColumnIds={new Set()}
        items={[bucket]}
        loadingDetails={false}
        onSort={vi.fn()}
        showAdvancedFilter={false}
        sort={{ field: "name", direction: "asc" }}
        status="ready"
        usageFeatureEnabled={false}
      />,
    );

    expect(
      within(screen.getByRole("columnheader", { name: "Used" })).queryByRole(
        "button",
      ),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Bucket list" })).toHaveAttribute("tabindex", "0");
  });

  it("uses the shared responsive card contract when requested", () => {
    render(
      <BucketOpsTable
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Act.",
            render: () => <button type="button">Actions</button>,
          },
        ]}
        detailLoadingColumnIds={new Set()}
        items={[bucket]}
        loadingDetails={false}
        onSort={vi.fn()}
        responsiveCards
        showAdvancedFilter={false}
        sort={{ field: "name", direction: "asc" }}
        status="ready"
        usageFeatureEnabled
      />,
    );

    expect(screen.getByRole("table")).toHaveClass(
      "responsive-data-table",
      "bucket-ops-table-responsive",
    );
    expect(screen.getByRole("checkbox", { name: "Select archive" }).closest("td")).toHaveAttribute(
      "data-mobile-select",
      "true",
    );
    expect(screen.getByText("archive").closest("td")).toHaveAttribute(
      "data-mobile-primary",
      "true",
    );
    expect(screen.getByText("42").closest("td")).toHaveAttribute("data-label", "Used");
    expect(screen.getByRole("button", { name: "Actions" }).closest("td")).toHaveAttribute(
      "data-mobile-actions",
      "true",
    );
  });

  it("marks the viewed row independently from checkbox selection", () => {
    render(
      <BucketOpsTable
        columns={columns}
        detailLoadingColumnIds={new Set()}
        items={[bucket]}
        loadingDetails={false}
        onSort={vi.fn()}
        showAdvancedFilter={false}
        sort={{ field: "name", direction: "asc" }}
        status="ready"
        usageFeatureEnabled
        isViewed={(item) => item.name === "archive"}
      />,
    );

    const row = screen.getByText("archive").closest("tr");
    expect(row).toHaveAttribute("data-viewed", "true");
    expect(row).toHaveClass("ui-current-item");
    expect(screen.getByRole("checkbox", { name: "Select archive" })).not.toBeChecked();
  });

  it("opens configuration from neutral row content while preserving selection", () => {
    const onConfigure = vi.fn();
    const onSecondary = vi.fn();
    render(
      <BucketOpsTable
        columns={[
          columns[0],
          { ...columns[1], render: (item) => <BucketOpsNameCell bucket={item} onConfigure={onConfigure} useExplicitBucketName={false} /> },
          columns[2],
          { id: "actions", label: "Actions", render: () => <button type="button" onClick={onSecondary}>More</button> },
        ]}
        detailLoadingColumnIds={new Set()}
        items={[bucket]}
        loadingDetails={false}
        onSort={vi.fn()}
        responsiveCards
        showAdvancedFilter={false}
        sort={{ field: "name", direction: "asc" }}
        status="ready"
        usageFeatureEnabled
      />,
    );

    fireEvent.click(screen.getByText("42"));
    expect(onConfigure).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select archive" }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(onConfigure).toHaveBeenCalledTimes(1);
    expect(onSecondary).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["loading", "Loading buckets..."],
    ["error", "Unable to load buckets."],
    ["empty", "No buckets."],
  ] as const)("renders the %s table status", (status, message) => {
    render(
      <BucketOpsTable
        columns={columns}
        detailLoadingColumnIds={new Set()}
        items={[]}
        loadingDetails={false}
        onSort={vi.fn()}
        showAdvancedFilter={false}
        sort={{ field: "name", direction: "asc" }}
        status={status}
        usageFeatureEnabled
      />,
    );

    expect(screen.getByText(message)).toHaveAttribute("colspan", "3");
  });
});
