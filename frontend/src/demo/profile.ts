import type { RuntimeSurfaces } from "../api/appSettings";
import { projectGeneralSettings } from "../api/featurePolicies";
import { settings, type Persona } from "./state";

export function demoRuntimeSurfaces(persona: Persona): RuntimeSurfaces {
  return {
    admin: persona === "admin",
    ceph_admin: persona === "ceph-admin",
    storage_ops: false,
    manager: persona === "manager",
    portal: persona === "member" || persona === "project-manager",
    // Manager and Ceph Admin also use the embedded object browser.
    browser: persona !== "admin",
  };
}

export function demoGeneralSettings(persona: Persona) {
  const general = projectGeneralSettings(settings);
  const portal = demoRuntimeSurfaces(persona).portal;
  return {
    ...general,
    browser_root_enabled: general.browser_root_enabled && (portal || persona === "browser-user"),
    browser_portal_enabled: general.browser_portal_enabled && portal,
  };
}
