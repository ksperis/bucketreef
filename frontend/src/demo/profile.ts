import type { RuntimeSurfaces } from "../api/appSettings";
import { projectGeneralSettings } from "../api/featurePolicies";
import { settings } from "./state";

export function demoRuntimeSurfaces(): RuntimeSurfaces {
  return {
    admin: true,
    ceph_admin: true,
    storage_ops: false,
    manager: true,
    portal: true,
    browser: true,
    organization: false,
  };
}

export function demoGeneralSettings() {
  return projectGeneralSettings(settings);
}
