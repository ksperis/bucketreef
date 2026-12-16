/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  AdminAccessToggleSection,
  BrowserAccessSection,
  ManagerToolAccessSection,
} from "./AdminAccessSections";
import { LanguageProvider, useLanguage } from "../../components/language";
import {
  buildManagerToolDefinitions,
  DEFAULT_MANAGER_TOOL_ACCESS,
  roleSupportsOperationalAccess,
} from "./adminAccessConfig";
import { DEFAULT_GENERAL_SETTINGS } from "../../components/GeneralSettingsContext";


function FrenchLanguageButton() {
  const { setLanguage } = useLanguage();
  return <button onClick={() => setLanguage("fr")}>fr</button>;
}

const tools = buildManagerToolDefinitions({ ...DEFAULT_GENERAL_SETTINGS,
  manager_feature_policies: { ...DEFAULT_GENERAL_SETTINGS.manager_feature_policies, bucket_compare: "default_on" } }).slice(0, 1);

describe("UI role operational access", () => {
  it.each([
    ["ui_superadmin", true],
    ["ui_admin", true],
    ["ui_user", true],
    ["ui_none", false],
  ] as const)("maps %s to %s", (role, expected) => {
    expect(roleSupportsOperationalAccess(role)).toBe(expected);
  });
});

describe("access section localization", () => {
  it("localizes Manager provenance and Browser technical tools", async () => {
    const user = userEvent.setup();
    render(
      <LanguageProvider>
        <FrenchLanguageButton />
        <ManagerToolAccessSection title="Manager" description="Autorisations Manager." tools={tools} onChange={vi.fn()} />
        <BrowserAccessSection checked={false} onChange={vi.fn()} />
      </LanguageProvider>,
    );

    await user.click(screen.getByRole("button", { name: "fr" }));

    expect(await screen.findByText(/Les autorisations sont cumulatives avec celles de la plateforme/)).toBeVisible();
    expect(screen.getByText("Comparaison de buckets")).toBeVisible();
    expect(screen.getByText("Activé")).toBeVisible();
    expect(screen.getByText("Plateforme")).toBeVisible();
    expect(screen.getByText("Autorisation directe")).toBeVisible();
    expect(screen.getByText("Fonctionnalités avancées")).toBeVisible();
    expect(screen.getByRole("switch", { name: "Activer les fonctionnalités avancées" })).toBeInTheDocument();
    expect(screen.queryByText("Advanced features")).not.toBeInTheDocument();
  });
});

describe("additive Manager grants", () => {
  it("shows platform provenance while keeping a direct grant separate and editable", async () => {
    const change = vi.fn();
    render(<ManagerToolAccessSection title="Tools" description="Direct grants" tools={tools} onChange={change} />);
    expect(screen.getByText(/Grants are additive with platform and group grants/)).toBeVisible();
    expect(screen.getByText("Enabled")).toBeVisible();
    expect(screen.getByText("Platform")).toBeVisible();
    expect(screen.getByText("Direct grant")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Bucket compare: information" })).not.toBeInTheDocument();
    const grant = screen.getByRole("switch", { name: "Bucket compare" });
    expect(grant).not.toBeChecked();
    await userEvent.click(grant);
    expect(change).toHaveBeenCalledWith("bucket_compare", true);
  });

  it("never presents a platform grant as effective for an ineligible UI role", () => {
    render(<ManagerToolAccessSection title="Tools" description="Direct grants" tools={tools} eligible={false} onChange={vi.fn()} />);
    expect(screen.getByRole("switch")).not.toBeChecked();
    expect(screen.getByRole("switch")).toBeDisabled();
    expect(screen.getByText("Unavailable")).toBeVisible();
    expect(screen.getByText("Role required")).toBeVisible();
  });

  it("keeps a blocked direct grant visible and allows it to be revoked", async () => {
    const change = vi.fn();
    const blockedTools = [{ ...tools[0], enabled: false, platformDefault: false }];
    render(<ManagerToolAccessSection
      title="Tools"
      description="Direct grants"
      tools={blockedTools}
      access={{ ...DEFAULT_MANAGER_TOOL_ACCESS, bucket_compare: true }}
      onChange={change}
    />);
    expect(screen.getByText("Unavailable")).toBeVisible();
    expect(screen.getByText("Platform")).toBeVisible();
    expect(screen.queryByText("Platform disabled")).not.toBeInTheDocument();
    expect(screen.queryByText("Saved grant: On")).not.toBeInTheDocument();
    const grant = screen.getByRole("switch", { name: "Bucket compare" });
    expect(grant).toBeChecked();
    expect(grant).not.toBeDisabled();
    await userEvent.click(grant);
    expect(change).toHaveBeenCalledWith("bucket_compare", false);
  });

  it("keeps a blocked grant disabled when there is nothing to revoke", () => {
    const blockedTools = [{ ...tools[0], enabled: false, platformDefault: false }];
    render(<ManagerToolAccessSection
      title="Tools"
      description="Direct grants"
      tools={blockedTools}
      onChange={vi.fn()}
    />);
    const grant = screen.getByRole("switch", { name: "Bucket compare" });
    expect(grant).not.toBeChecked();
    expect(grant).toBeDisabled();
  });
});

describe("effective access presentation", () => {
  it("shows Direct, Group, No grant, and Role required consistently for generic access rows", () => {
    render(
      <AdminAccessToggleSection
        title="Platform access"
        description="Access"
        items={[
          {
            title: "Direct access",
            checked: true,
            disabled: true,
            effectiveAccessPresentation: "detailed",
            onChange: vi.fn(),
            ariaLabel: "Direct access",
          },
          {
            title: "Group access",
            checked: false,
            inherited: true,
            effectiveAccessPresentation: "detailed",
            onChange: vi.fn(),
            ariaLabel: "Group access",
          },
          {
            title: "No access",
            checked: false,
            effectiveAccessPresentation: "detailed",
            onChange: vi.fn(),
            ariaLabel: "No access",
          },
          {
            title: "Role blocked",
            checked: false,
            eligible: false,
            effectiveAccessPresentation: "detailed",
            onChange: vi.fn(),
            ariaLabel: "Role blocked",
          },
        ]}
      />,
    );

    const directRow = screen.getByText("Direct access").closest(".settings-item-compact") as HTMLElement;
    expect(within(directRow).getByText("Enabled")).toBeVisible();
    expect(within(directRow).getByText("Direct")).toBeVisible();
    expect(within(directRow).getByRole("switch", { name: "Direct access" })).toBeDisabled();

    const groupRow = screen.getByText("Group access").closest(".settings-item-compact") as HTMLElement;
    expect(within(groupRow).getByText("Enabled")).toBeVisible();
    expect(within(groupRow).getByText("Group")).toBeVisible();

    const noGrantRow = screen.getByText("No access").closest(".settings-item-compact") as HTMLElement;
    expect(within(noGrantRow).getByText("Disabled")).toBeVisible();
    expect(within(noGrantRow).getByText("No grant")).toBeVisible();

    const roleRow = screen.getByText("Role blocked").closest(".settings-item-compact") as HTMLElement;
    expect(within(roleRow).getByText("Unavailable")).toBeVisible();
    expect(within(roleRow).getByText("Role required")).toBeVisible();
  });
});

describe("UI Group Manager grants", () => {
  const groupTools = [{ ...tools[0], platformDefault: false }];

  it("shows ordinary group grants as switches without effective-state labels", () => {
    const { rerender } = render(
      <ManagerToolAccessSection
        title="Tools"
        description="Permissions"
        tools={groupTools}
        effectiveAccessPresentation="exceptions-only"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("switch", { name: "Bucket compare" })).not.toBeChecked();
    expect(screen.queryByText("Disabled")).not.toBeInTheDocument();
    expect(screen.queryByText("No grant")).not.toBeInTheDocument();
    expect(screen.queryByText("Direct grant")).not.toBeInTheDocument();

    rerender(
      <ManagerToolAccessSection
        title="Tools"
        description="Permissions"
        tools={groupTools}
        access={{ ...DEFAULT_MANAGER_TOOL_ACCESS, bucket_compare: true }}
        effectiveAccessPresentation="exceptions-only"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("switch", { name: "Bucket compare" })).toBeChecked();
    expect(screen.queryByText("Enabled")).not.toBeInTheDocument();
    expect(screen.queryByText("Direct")).not.toBeInTheDocument();
    expect(screen.queryByText("Direct grant")).not.toBeInTheDocument();
  });

  it("keeps platform-default provenance visible without a Direct grant label", () => {
    render(
      <ManagerToolAccessSection
        title="Tools"
        description="Permissions"
        tools={tools}
        effectiveAccessPresentation="exceptions-only"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText("Enabled")).toBeVisible();
    expect(screen.getByText("Platform")).toBeVisible();
    expect(screen.queryByText("Direct grant")).not.toBeInTheDocument();
  });

  it("keeps platform-unavailable provenance visible without a Direct grant label", () => {
    const blockedTools = [{ ...tools[0], enabled: false, platformDefault: false }];
    render(
      <ManagerToolAccessSection
        title="Tools"
        description="Permissions"
        tools={blockedTools}
        effectiveAccessPresentation="exceptions-only"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText("Unavailable")).toBeVisible();
    expect(screen.getByText("Platform")).toBeVisible();
    expect(screen.queryByText("Direct grant")).not.toBeInTheDocument();
  });
});
