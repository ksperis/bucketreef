/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import StorageEndpointConnectionFields from "./StorageEndpointConnectionFields";
import { createEmptyForm } from "./storageEndpointFormModel";

describe("StorageEndpointConnectionFields Ceph topology", () => {
  it("declares the topology explicitly: none, standalone zone, or multisite member", async () => {
    const user = userEvent.setup();

    function Fields() {
      const [form, setForm] = useState(createEmptyForm);
      return <StorageEndpointConnectionFields
        form={form}
        setForm={setForm}
        readOnly={false}
        canEditTags={false}
        busy={false}
        catalog={[]}
        catalogLoading={false}
        errors={{}}
        onProviderChange={() => {}}
        onRegionChange={() => {}}
      />;
    }

    render(<Fields />);

    expect(screen.getByRole("radio", { name: /No topology declared/ })).toBeChecked();
    expect(screen.queryByLabelText("Realm ID")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Zonegroup ID")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Zone ID")).not.toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: /Standalone zone/ }));

    expect(screen.getByRole("radio", { name: /Standalone zone/ })).toBeChecked();
    expect(screen.getByLabelText("Zone ID")).toBeRequired();
    expect(screen.queryByLabelText("Realm ID")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Zonegroup ID")).not.toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: /Multisite member/ }));

    expect(screen.getByRole("radio", { name: /Multisite member/ })).toBeChecked();
    expect(screen.getByLabelText("Zone ID")).toBeRequired();
    expect(screen.getByLabelText("Realm ID")).not.toBeRequired();
    expect(screen.getByLabelText("Zonegroup ID")).not.toBeRequired();
  });
});