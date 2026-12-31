import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";

import DataTableShell, {
  dataTableDefaultActionProps,
  type DataTableColumn,
} from "../list/DataTableShell";

type Row = {
  id: string;
  name: string;
  count: number;
};

const rows: Row[] = [{ id: "a", name: "Archive", count: 3 }];
const columns: Array<DataTableColumn<Row, "name" | "count">> = [
  { id: "name", label: "Name", field: "name", render: (row) => row.name },
  { id: "count", label: "Count", field: "count", align: "right", render: (row) => row.count },
];

describe("DataTableShell", () => {
  it("renders sortable rows and pagination through shared primitives", async () => {
    const user = userEvent.setup();
    const onSort = vi.fn();
    const onPageChange = vi.fn();

    render(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        primaryColumnId="name"
        sort={{ field: "name", direction: "asc", onSort }}
        pagination={{ page: 1, pageSize: 10, total: 11, onPageChange }}
      />
    );

    expect(screen.getByRole("table")).toHaveClass("ui-data-table", "!table-auto", "!w-max");
    expect(screen.getByRole("table").parentElement).toHaveClass(
      "overflow-y-hidden",
      "overflow-x-auto",
      "pb-2",
    );
    expect(screen.getByText("Archive")).toHaveClass("ui-table-primary");
    expect(screen.getByRole("columnheader", { name: "Name" })).toHaveAttribute("aria-sort", "ascending");
    expect(screen.getByRole("columnheader", { name: "Name" })).toHaveClass("ui-table-header");
    expect(screen.getByRole("columnheader", { name: "Count" })).toHaveClass("text-right");

    await user.click(screen.getByRole("button", { name: /Name/ }));
    expect(onSort).toHaveBeenCalledWith("name");

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(onPageChange).toHaveBeenCalledWith(2);
  });

  it("can preserve the fixed layout used by manager inventories", () => {
    render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            align: "right",
            mobileRole: "actions",
            render: () => <button type="button">Open</button>,
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        tableLayout="fixed"
      />
    );

    expect(screen.getByRole("table")).toHaveClass("ui-data-table", "min-w-full");
    expect(screen.getByRole("table")).not.toHaveClass("!table-auto", "!w-max");
    expect(screen.getByRole("columnheader", { name: "Actions" })).toHaveClass("w-64");
    expect(screen.getByRole("columnheader", { name: "Actions" })).not.toHaveClass("w-px");
    const actionCell = screen.getByRole("button", { name: "Open" }).closest("td");
    expect(actionCell).toHaveClass("w-64");
    expect(actionCell).not.toHaveClass("w-px");
  });

  it("can use a compact action column in fixed tables", () => {
    render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            align: "right",
            mobileRole: "actions",
            actionWidth: "compact",
            render: () => <button type="button">Open</button>,
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        tableLayout="fixed"
      />
    );

    expect(screen.getByRole("columnheader", { name: "Actions" })).toHaveClass("w-44");
    expect(screen.getByRole("columnheader", { name: "Actions" })).not.toHaveClass("w-64", "w-px");
    const actionCell = screen.getByRole("button", { name: "Open" }).closest("td");
    expect(actionCell).toHaveClass("w-44");
    expect(actionCell).not.toHaveClass("w-64", "w-px");
  });

  it("passes custom page-size options to the shared pagination controls", async () => {
    const user = userEvent.setup();
    const onPageSizeChange = vi.fn();

    render(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        pagination={{
          page: 1,
          pageSize: 200,
          total: 250,
          onPageChange: vi.fn(),
          onPageSizeChange,
          pageSizeOptions: [25, 100, 200],
        }}
      />
    );

    const pageSizeSelect = screen.getByLabelText("Page size");
    expect(screen.getByRole("option", { name: "200" })).toBeInTheDocument();
    await user.selectOptions(pageSizeSelect, "100");

    expect(onPageSizeChange).toHaveBeenCalledWith(100);
  });

  it("applies row attributes while keeping shared row styling", () => {
    render(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        rowClassName="selected-row"
        rowAttributes={(row) => ({ "aria-current": row.id === "a" ? "true" : undefined })}
      />
    );

    expect(screen.getByText("Archive").closest("tr")).toHaveClass("selected-row");
    expect(screen.getByText("Archive").closest("tr")).toHaveAttribute("aria-current", "true");
  });

  it("delegates a neutral cell click to the declared default action", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();

    render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            render: () => (
              <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>
                Open
              </button>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    const row = screen.getByText("Archive").closest("tr");
    expect(row).not.toHaveAttribute("tabindex");
    expect(row).not.toHaveAttribute("role", "button");

    await user.click(screen.getByText("3"));
    expect(onDefaultAction).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(onDefaultAction).toHaveBeenCalledTimes(2);
  });

  it("preserves secondary controls instead of triggering the row action", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();
    const onSecondaryAction = vi.fn();

    render(
      <DataTableShell
        columns={[
          {
            ...columns[0],
            render: (row) => (
              <label>
                <input type="checkbox" aria-label={`Select ${row.name}`} />
                {row.name}
              </label>
            ),
          },
          columns[1],
          {
            id: "actions",
            label: "Actions",
            render: () => (
              <div>
                <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>
                  Open
                </button>
                <button type="button" onClick={onSecondaryAction}>
                  Delete
                </button>
              </div>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    await user.click(screen.getByRole("checkbox", { name: "Select Archive" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    expect(onDefaultAction).not.toHaveBeenCalled();
    expect(onSecondaryAction).toHaveBeenCalledTimes(1);
  });

  it("does not activate disabled or unmarked row actions", async () => {
    const user = userEvent.setup();
    const onDisabledAction = vi.fn();
    const onUnmarkedAction = vi.fn();

    const { rerender } = render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            render: () => (
              <button type="button" disabled onClick={onDisabledAction} {...dataTableDefaultActionProps}>
                Open
              </button>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    await user.click(screen.getByText("3"));
    expect(onDisabledAction).not.toHaveBeenCalled();

    rerender(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            render: () => (
              <button type="button" onClick={onUnmarkedAction}>
                Open
              </button>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    await user.click(screen.getByText("3"));
    expect(onUnmarkedAction).not.toHaveBeenCalled();
  });

  it("ignores neutral clicks while text is selected, including in responsive cards", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();
    const selectionSpy = vi.spyOn(window, "getSelection").mockReturnValue({ isCollapsed: false } as Selection);

    render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            mobileRole: "actions",
            render: () => (
              <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>
                Open
              </button>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
      />
    );

    await user.click(screen.getByText("3"));
    expect(onDefaultAction).not.toHaveBeenCalled();
    selectionSpy.mockRestore();
  });

  it("delegates neutral cell clicks in responsive cards", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();

    render(
      <DataTableShell
        columns={[
          ...columns,
          {
            id: "actions",
            label: "Actions",
            mobileRole: "actions",
            render: () => (
              <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>
                Open
              </button>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
      />
    );

    await user.click(screen.getByText("3"));

    expect(screen.getByRole("table")).toHaveClass("responsive-data-table");
    expect(onDefaultAction).toHaveBeenCalledTimes(1);
  });

  it("keeps compact mobile default actions independent from the More menu and selection", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();
    const onSecondaryAction = vi.fn();
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      render(
        <MemoryRouter>
          <DataTableShell
            columns={[
              ...columns,
              { id: "select", label: "Select", render: () => <input type="checkbox" aria-label="Select Archive" /> },
              {
                id: "actions", label: "Actions", mobileRole: "actions",
                mobileActions: () => [
                  { id: "open", label: "Open", isDefault: true, onSelect: onDefaultAction },
                  { id: "secondary", label: "Secondary", onSelect: onSecondaryAction },
                ],
                render: () => <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>Open</button>,
              },
            ]}
            rows={rows}
            rowKey={(row) => row.id}
            status="ready"
            loadingMessage="Loading rows..."
            errorMessage="Unable to load rows."
            emptyMessage="No rows."
            primaryColumnId="name"
            responsiveCards
            compactMobile
          />
        </MemoryRouter>,
      );
      await user.click(screen.getByText("3"));
      expect(onDefaultAction).toHaveBeenCalledTimes(1);
      await user.click(screen.getByRole("checkbox", { name: "Select Archive" }));
      await user.click(screen.getByRole("button", { name: "More actions" }));
      expect(screen.getByRole("dialog", { name: "More actions" })).toHaveClass("modal-dialog-bottom-sheet");
      await user.click(screen.getByRole("button", { name: "Secondary" }));
      expect(screen.queryByRole("dialog", { name: "More actions" })).not.toBeInTheDocument();
      expect(onDefaultAction).toHaveBeenCalledTimes(1);
      expect(onSecondaryAction).toHaveBeenCalledTimes(1);
    } finally {
      window.matchMedia = original;
    }
  });

  it("names each row's More trigger and bottom sheet after the identity column label", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();
    const onSecondaryAction = vi.fn();
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      render(
        <MemoryRouter>
          <DataTableShell
            columns={[
              { ...columns[0], rowLabel: (row) => row.name },
              columns[1],
              {
                id: "actions", label: "Actions", mobileRole: "actions",
                mobileActions: () => [
                  { id: "open", label: "Open", isDefault: true, onSelect: onDefaultAction },
                  { id: "secondary", label: "Secondary", onSelect: onSecondaryAction },
                ],
                render: () => <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>Open</button>,
              },
            ]}
            rows={[
              { id: "a", name: "Archive", count: 3 },
              { id: "b", name: "Backup", count: 1 },
            ]}
            rowKey={(row) => row.id}
            status="ready"
            loadingMessage="Loading rows..."
            errorMessage="Unable to load rows."
            emptyMessage="No rows."
            primaryColumnId="name"
            responsiveCards
            compactMobile
          />
        </MemoryRouter>,
      );

      // The two triggers that shared the generic name become distinguishable.
      const archiveTrigger = screen.getByRole("button", { name: "More actions for Archive" });
      screen.getByRole("button", { name: "More actions for Backup" });

      await user.click(archiveTrigger);
      const sheet = screen.getByRole("dialog", { name: "More actions for Archive" });
      expect(sheet).toHaveClass("modal-dialog-bottom-sheet");

      // The sheet action runs alone and focus returns to its own trigger.
      await user.click(within(sheet).getByRole("button", { name: "Secondary" }));
      expect(onSecondaryAction).toHaveBeenCalledTimes(1);
      expect(onDefaultAction).not.toHaveBeenCalled();
      expect(archiveTrigger).toHaveFocus();

      // A neutral cell tap still runs the declared default action.
      await user.click(screen.getByText("3"));
      expect(onDefaultAction).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    } finally {
      window.matchMedia = original;
    }
  });

  it("names a single row navigation link with its action and the row label", async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      render(
        <MemoryRouter>
          <DataTableShell
            columns={[
              { ...columns[0], primary: true, rowLabel: (row) => row.name },
              {
                id: "actions", label: "Actions", mobileRole: "actions",
                mobileActions: (row) => [{ id: "open", label: "Open", to: `/rows/${row.id}` }],
                render: () => <button type="button">Open</button>,
              },
            ]}
            rows={rows}
            rowKey={(row) => row.id}
            status="ready"
            loadingMessage="Loading rows..."
            errorMessage="Unable to load rows."
            emptyMessage="No rows."
            primaryColumnId="name"
            responsiveCards
            compactMobile
          />
        </MemoryRouter>,
      );

      const link = screen.getByRole("link", { name: "Open Archive" });
      expect(link).toHaveAttribute("href", "/rows/a");
    } finally {
      window.matchMedia = original;
    }
  });

  it("keeps selection, the row action and a menu confirmation independent when rows are labeled", async () => {
    const user = userEvent.setup();
    const onDefaultAction = vi.fn();
    const onDeleteConfirmed = vi.fn();
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      function LabeledRowsDemo() {
        const [confirming, setConfirming] = useState(false);
        return (
          <>
            <DataTableShell
              columns={[
                { ...columns[0], rowLabel: (row) => row.name },
                { id: "select", label: "Select", render: () => <input type="checkbox" aria-label="Select Archive" /> },
                {
                  id: "actions", label: "Actions", mobileRole: "actions",
                  mobileActions: () => [
                    { id: "open", label: "Open", isDefault: true, onSelect: onDefaultAction },
                    { id: "delete", label: "Delete", onSelect: () => setConfirming(true) },
                  ],
                  render: () => <button type="button" onClick={onDefaultAction} {...dataTableDefaultActionProps}>Open</button>,
                },
              ]}
              rows={rows}
              rowKey={(row) => row.id}
              status="ready"
              loadingMessage="Loading rows..."
              errorMessage="Unable to load rows."
              emptyMessage="No rows."
              primaryColumnId="name"
              responsiveCards
              compactMobile
            />
            {confirming ? (
              <div role="dialog" aria-label="Delete Archive">
                <button type="button" onClick={() => { setConfirming(false); onDeleteConfirmed(); }}>
                  Confirm deletion
                </button>
              </div>
            ) : null}
          </>
        );
      }
      render(
        <MemoryRouter>
          <LabeledRowsDemo />
        </MemoryRouter>,
      );

      await user.click(screen.getByRole("button", { name: "More actions for Archive" }));
      await user.click(screen.getByRole("button", { name: "Delete" }));

      // The confirmation comes from the menu without running the row action.
      expect(screen.getByRole("dialog", { name: "Delete Archive" })).toBeInTheDocument();
      expect(onDefaultAction).not.toHaveBeenCalled();

      await user.click(screen.getByRole("button", { name: "Confirm deletion" }));
      expect(onDeleteConfirmed).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("dialog", { name: "Delete Archive" })).not.toBeInTheDocument();

      // Selection and the row default action stay independent of the menu.
      const checkbox = screen.getByRole("checkbox", { name: "Select Archive" });
      await user.click(checkbox);
      expect(checkbox).toBeChecked();
      await user.click(screen.getByText("Archive"));
      expect(onDefaultAction).toHaveBeenCalledTimes(1);
    } finally {
      window.matchMedia = original;
    }
  });

  it("renders empty state messages in the table body", () => {
    render(
      <DataTableShell
        columns={columns}
        rows={[]}
        rowKey={(row) => row.id}
        status="empty"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    expect(screen.getByText("No rows.")).toBeInTheDocument();
  });

  it("adds mobile card labels only when responsive cards are enabled", () => {
    render(
      <DataTableShell
        columns={[
          { ...columns[0], primary: true },
          columns[1],
          { id: "actions", label: "Actions", align: "right", mobileRole: "actions", render: () => <button type="button">Open</button> },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
      />
    );

    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    expect(screen.getByText("Archive").closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(screen.getByText("3").closest("td")).toHaveAttribute("data-label", "Count");
    const actionCell = screen.getByRole("button", { name: "Open" }).closest("td");
    expect(actionCell).toHaveAttribute("data-mobile-actions", "true");
    expect(actionCell).toHaveAttribute("data-table-actions", "true");
    expect(actionCell).toHaveClass("w-px", "ui-table-actions-cell");
    const actionHeader = screen.getByRole("columnheader", { name: "Actions" });
    expect(actionHeader).toHaveAttribute("data-table-actions", "true");
    expect(actionHeader).toHaveClass("w-px", "ui-table-actions-cell");
  });

  it("can keep responsive actions in the table flow without making them sticky", () => {
    render(
      <DataTableShell
        columns={[
          { ...columns[0], primary: true },
          {
            id: "actions",
            label: "Actions",
            align: "right",
            mobileRole: "actions",
            render: () => <button type="button">Open</button>,
          },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
        stickyActions={false}
      />
    );

    const actionCell = screen.getByRole("button", { name: "Open" }).closest("td");
    expect(actionCell).toHaveAttribute("data-mobile-actions", "true");
    expect(actionCell).not.toHaveAttribute("data-table-actions");
    expect(actionCell).toHaveClass("w-px", "ui-table-actions-cell");
    const actionHeader = screen.getByRole("columnheader", { name: "Actions" });
    expect(actionHeader).not.toHaveAttribute("data-table-actions");
    expect(actionHeader).toHaveClass("w-px", "ui-table-actions-cell");
  });

  it("renders custom column headers for selection controls", () => {
    render(
      <DataTableShell
        columns={[
          {
            id: "select",
            label: "Select",
            header: <input type="checkbox" aria-label="Select all rows" />,
            render: () => <input type="checkbox" aria-label="Select Archive" />,
          },
          ...columns,
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
      />
    );

    expect(screen.getByRole("checkbox", { name: "Select all rows" }).closest("th")).toHaveClass("text-left");
    expect(screen.getByRole("checkbox", { name: "Select Archive" }).closest("td")).not.toHaveAttribute("data-label");
  });

  it("renders optional expanded rows across all columns", () => {
    render(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        expandedRow={(row) => <span>Details for {row.name}</span>}
      />
    );

    expect(screen.getByText("Details for Archive").closest("tr")).toHaveAttribute("data-expanded-row", "true");
    expect(screen.getByText("Details for Archive").closest("td")).toHaveAttribute("colspan", String(columns.length));
  });

  it("keeps responsive tables fully clipped when horizontal overflow is disabled", () => {
    const { rerender } = render(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
      />
    );

    const getOverflowContainer = () => screen.getByRole("table").parentElement;
    expect(getOverflowContainer()).toHaveClass(
      "overflow-y-hidden",
      "overflow-x-hidden",
      "md:overflow-x-auto",
      "md:pb-2",
    );

    rerender(
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        status="ready"
        loadingMessage="Loading rows..."
        errorMessage="Unable to load rows."
        emptyMessage="No rows."
        responsiveCards
        overflowXHidden
      />
    );

    expect(getOverflowContainer()).toHaveClass("overflow-y-hidden", "overflow-x-hidden");
    expect(getOverflowContainer()).not.toHaveClass("md:overflow-x-auto");
    expect(getOverflowContainer()).not.toHaveClass("pb-2", "md:pb-2");
  });
});
