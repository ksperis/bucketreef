/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import OrganizationBadge from "./OrganizationBadge";

describe("OrganizationBadge", () => {
  it("renders the organization name with an accessible label", () => {
    render(<OrganizationBadge name="Research" />);

    const badge = screen.getByLabelText("Organization: Research");
    expect(badge).toHaveTextContent("Research");
    expect(badge).toHaveAttribute("title", "Organization: Research");
  });

  it("renders nothing for global principals", () => {
    const { container } = render(<OrganizationBadge name={null} />);
    expect(container).toBeEmptyDOMElement();

    const blank = render(<OrganizationBadge name="   " />);
    expect(blank.container).toBeEmptyDOMElement();
  });
});