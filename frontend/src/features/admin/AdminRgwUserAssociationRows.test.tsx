/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { buildRgwUserAssociationRows } from "./AdminRgwUserAssociationRows";
import { s3UserMembershipAdapter as adapter } from "./adminRgwUserAccessAssociationModel";

function AssociationRows() {
  const [selected, setSelected] = useState([adapter.createLink(1), adapter.createLink(2)]);
  const rows = buildRgwUserAssociationRows({
    selected, setSelected, adapter, labelById: new Map([[1, "First"]]),
  }, {
    keyPrefix: "rgw-user", typeLabel: "RGW User", removeLabel: "Remove",
    fallbackLabel: (id) => `User #${id}`,
  });
  return <>
    {rows.map((row) => <section key={row.key} aria-label={String(row.resource)}>
      {row.manager}{row.browser}{row.actions}
    </section>)}
    <output aria-label="Selected grants">{JSON.stringify(selected)}</output>
  </>;
}

describe("RGW user association rows", () => {
  it("updates only the selected grant and preserves access and removal rules", async () => {
    const user = userEvent.setup();
    render(<AssociationRows />);
    const first = within(screen.getByRole("region", { name: "First" }));
    const second = within(screen.getByRole("region", { name: "User #2" }));
    const manager = first.getByRole("combobox", { name: "Manager · First" });
    const browser = first.getByRole("combobox", { name: "Browser access · First" });
    expect(within(manager).getByRole("option", { name: "No access" })).toBeDisabled();
    await user.click(first.getByRole("button", { name: "Advanced" }));
    await user.click(screen.getByRole("switch", { name: "Allow Manager Browser data access" }));
    await user.click(screen.getByRole("button", { name: "Apply" }));
    const grants = () => JSON.parse(screen.getByLabelText("Selected grants").textContent ?? "[]");
    expect(grants()).toEqual([{ ...adapter.createLink(1), allow_manager_browser_data_access: true }, adapter.createLink(2)]);
    await user.selectOptions(browser, "personal_key");
    await user.selectOptions(manager, "none");
    expect(first.getByRole("button", { name: "Advanced" })).toBeDisabled();
    expect(within(browser).getByRole("option", { name: "No access" })).toBeDisabled();
    expect(grants()).toEqual([{ ...adapter.createLink(1), manager_access: false, browser_mode: "personal_key" }, adapter.createLink(2)]);
    await user.click(second.getByRole("button", { name: "Remove" }));
    expect(screen.queryByRole("region", { name: "User #2" })).not.toBeInTheDocument();
    expect(grants()).toEqual([{ ...adapter.createLink(1), manager_access: false, browser_mode: "personal_key" }]);
  });
});
