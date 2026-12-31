/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../api/featurePolicies";
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_RUNTIME_SURFACES,
  fetchGeneralSettings,
  fetchRuntimeSurfaces,
  GeneralSettings,
  type RuntimeSurfaces,
} from "../api/appSettings";
import { CLIENT_STORAGE_KEYS, readClientJson, writeClientJson } from "../utils/clientStorage";
import { useSession } from "../auth/SessionProvider";

const DEFAULT_GENERAL_SETTINGS: GeneralSettings = {
  project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
  project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
  manager_feature_policies: DEFAULT_MANAGER_FEATURE_POLICIES,
  rgw_account_id_prefix: "80",
  allow_managed_rgw_tenant_creation: false,
  documentation_base_url: "https://docs.bucketreef.ksperis.com",
  manager_enabled: true,
  managed_rgw_accounts_enabled: true,
  managed_rgw_users_enabled: false,
  shared_s3_connections_enabled: false,
  private_s3_connections_enabled: false,
  openstack_enabled: false,
  ceph_admin_enabled: false,
  storage_ops_enabled: false,
  browser_enabled: true,
  browser_root_enabled: true,
  browser_manager_enabled: false,
  browser_portal_enabled: true,
  browser_ceph_admin_enabled: false,
  portal_enabled: false,
  organizations_enabled: false,
  cost_enabled: false,
  endpoint_status_enabled: true,
  quota_alerts_enabled: false,
  usage_history_enabled: true,
  allow_login_access_keys: false,
  allow_login_endpoint_list: false,
  allow_login_custom_endpoint: false,
  require_passkey_for_admins: false,
  require_passkey_for_users: false,
  allow_user_profile_name_edit: false,
  allow_user_external_identity_link: false,
  allow_user_external_identity_unlink: false,
  allow_public_password_reset_request: false,
};

type GeneralSettingsContextValue = {
  generalSettings: GeneralSettings;
  runtimeSurfaces: RuntimeSurfaces;
  runtimeSurfacesLoading: boolean;
  loading: boolean;
  refresh: () => Promise<void>;
  setGeneralSettings: (settings: GeneralSettings) => void;
};

const GeneralSettingsContext = createContext<GeneralSettingsContextValue>({
  generalSettings: DEFAULT_GENERAL_SETTINGS,
  runtimeSurfaces: DEFAULT_RUNTIME_SURFACES,
  runtimeSurfacesLoading: true,
  loading: false,
  refresh: async () => {},
  setGeneralSettings: () => {},
});

export function GeneralSettingsProvider({ children }: { children: ReactNode }) {
  const { authenticated, loading: sessionLoading } = useSession();
  const [cachedSettings] = useState(() => readClientJson<GeneralSettings>(CLIENT_STORAGE_KEYS.generalSettingsCache));
  const [generalSettings, setGeneralSettingsState] = useState<GeneralSettings>(cachedSettings ?? DEFAULT_GENERAL_SETTINGS);
  const [loading, setLoading] = useState(() => cachedSettings == null);
  const [runtimeSurfaces, setRuntimeSurfaces] = useState<RuntimeSurfaces>(DEFAULT_RUNTIME_SURFACES);
  const [runtimeSurfacesLoading, setRuntimeSurfacesLoading] = useState(true);
  // Reads carry the generation that started them; a session change or a newer
  // local save supersedes any in-flight result, its error handling, and its
  // loading flag.
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    if (sessionLoading) return;
    if (!authenticated) {
      generation.current += 1;
      setGeneralSettingsState(DEFAULT_GENERAL_SETTINGS);
      setLoading(false);
      return;
    }
    const current = ++generation.current;
    setLoading(true);
    try {
      const data = await fetchGeneralSettings();
      if (generation.current !== current) return;
      setGeneralSettingsState(data);
      writeClientJson(CLIENT_STORAGE_KEYS.generalSettingsCache, data);
    } catch {
      // Transient errors keep the cached settings as a display hint.
      if (generation.current !== current) return;
      if (!cachedSettings) setGeneralSettingsState(DEFAULT_GENERAL_SETTINGS);
    } finally {
      if (generation.current === current) setLoading(false);
    }
  }, [authenticated, cachedSettings, sessionLoading]);

  const setGeneralSettings = useCallback((settings: GeneralSettings) => {
    // A locally saved settings state is authoritative until the next read.
    generation.current += 1;
    setGeneralSettingsState(settings);
    writeClientJson(CLIENT_STORAGE_KEYS.generalSettingsCache, settings);
    setLoading(false);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    let active = true;
    fetchRuntimeSurfaces()
      .then((surfaces) => {
        if (active) setRuntimeSurfaces(surfaces);
      })
      .catch(() => {
        // Runtime route gating remains backend-authoritative if this public hint cannot be loaded.
      })
      .finally(() => {
        if (active) setRuntimeSurfacesLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const value = useMemo(
    () => ({
      generalSettings,
      runtimeSurfaces,
      runtimeSurfacesLoading,
      loading,
      refresh,
      setGeneralSettings,
    }),
    [generalSettings, loading, refresh, runtimeSurfaces, runtimeSurfacesLoading, setGeneralSettings]
  );

  return <GeneralSettingsContext.Provider value={value}>{children}</GeneralSettingsContext.Provider>;
}

export function useGeneralSettings() {
  return useContext(GeneralSettingsContext);
}

export { DEFAULT_GENERAL_SETTINGS };
