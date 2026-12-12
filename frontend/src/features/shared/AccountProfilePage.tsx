/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useContext, useEffect, useMemo, useState } from "react";
import { UNSAFE_DataRouterContext, useLocation, useSearchParams } from "react-router-dom";

import PageShell from "../../components/PageShell";
import PageTabs, { PageTabPanel } from "../../components/PageTabs";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import { listNativeS3Access, type NativeS3Access } from "../../api/nativeS3Access";
import { useI18n } from "../../i18n";
import { ProfileConfirmation } from "./ProfileControls";
import { useProfileI18n } from "./profileMessages";
import {
  canAccessOpenStackProfileSection,
  canAccessPrivateConnectionsSection,
  isSuperAdminRole,
  readStoredUser,
} from "../../utils/workspaces";
import ApiTokensPage from "../admin/ApiTokensPage";
import ProfilePage from "./ProfilePage";
import SecurityPage from "./SecurityPage";
import OpenStackConnectionsPage from "./OpenStackConnectionsPage";
import NativeS3AccessSection from "./NativeS3AccessSection";
import {
  buildWorkspaceBreadcrumbs,
  resolveWorkspaceIdFromPath,
  workspaceProfilePath,
} from "../../navigation/workspacePages";

type AccountTab = "profile" | "security" | "connections" | "api-tokens" | "openstack";

export default function AccountProfilePage() {
  const { text } = useProfileI18n();
  const { t } = useI18n();
  const { generalSettings, runtimeSurfaces } = useGeneralSettings();
  const hasDataRouter = Boolean(useContext(UNSAFE_DataRouterContext));
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const storedUser = useMemo(() => readStoredUser(), []);
  const isS3Session = storedUser?.authType === "s3_session";
  const [nativeAccess, setNativeAccess] = useState<NativeS3Access[]>([]);
  const [accessRevision, setAccessRevision] = useState(0);
  useEffect(() => {
    if (isS3Session || !storedUser) return;
    const request = new AbortController();
    void listNativeS3Access(request.signal).then((items) => {
      if (!request.signal.aborted && Array.isArray(items)) setNativeAccess(items);
    }).catch(() => undefined);
    return () => request.abort();
  }, [accessRevision, isS3Session, storedUser]);
  const canAccessOpenStack = canAccessOpenStackProfileSection(
    storedUser,
    runtimeSurfaces,
    generalSettings.openstack_enabled,
  );
  const canAccessApiTokens = !isS3Session && isSuperAdminRole(storedUser?.role);
  const canAccessPrivateConnections =
    !isS3Session &&
    generalSettings.private_s3_connections_enabled &&
    canAccessPrivateConnectionsSection(storedUser);
  const canAccessS3 = canAccessPrivateConnections || nativeAccess.length > 0;
  const availableTabs = useMemo<AccountTab[]>(
    () => [
      "profile",
      ...(!isS3Session ? (["security"] as const) : []),
      ...(canAccessS3 ? (["connections"] as const) : []),
      ...(canAccessOpenStack ? (["openstack"] as const) : []),
      ...(canAccessApiTokens ? (["api-tokens"] as const) : []),
    ],
    [canAccessApiTokens, canAccessS3, isS3Session, canAccessOpenStack]
  );
  const requestedTab = searchParams.get("tab") as AccountTab | null;
  const activeTab: AccountTab = requestedTab && availableTabs.includes(requestedTab) ? requestedTab : "profile";
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [pendingTab, setPendingTab] = useState<AccountTab | null>(null);
  const workspace = resolveWorkspaceIdFromPath(location.pathname);
  const profilePath = location.pathname === "/profile" ? "/profile" : workspaceProfilePath(workspace);

  useEffect(() => {
    if (!requestedTab || requestedTab === activeTab || (requestedTab === "connections" && !isS3Session)) return;
    const next = new URLSearchParams(searchParams);
    next.set("tab", "profile");
    setSearchParams(next, { replace: true });
  }, [activeTab, isS3Session, requestedTab, searchParams, setSearchParams]);

  const applyTabChange = (tab: AccountTab) => {
    if (!hasDataRouter) setHasUnsavedChanges(false);
    const next = new URLSearchParams(searchParams);
    next.set("tab", tab);
    setSearchParams(next);
  };

  const changeTab = (tab: string) => {
    if (!availableTabs.includes(tab as AccountTab) || tab === activeTab) return;
    if (hasUnsavedChanges && !hasDataRouter) {
      setPendingTab(tab as AccountTab);
      return;
    }
    applyTabChange(tab as AccountTab);
  };

  const tabs = [
    { id: "profile", label: text("preferencesTab") },
    ...(!isS3Session ? [{ id: "security", label: text("security") }] : []),
    ...(canAccessS3 ? [{ id: "connections", label: nativeAccess.length
      ? t({ en: "S3 access", fr: "Accès S3", de: "S3-Zugriff", zh: "S3 访问" }) : text("connections") }] : []),
    ...(canAccessOpenStack ? [{ id: "openstack", label: "OpenStack" }] : []),
    ...(canAccessApiTokens ? [{ id: "api-tokens", label: text("apiTokens") }] : []),
  ];

  return (
    <PageShell
      className="account-profile"
      title={text("title")}
      breadcrumbLabel={text("breadcrumb")}
      description={text(isS3Session ? "temporary" : "intro")}
      breadcrumbs={location.pathname === "/profile" ? [{ label: text("profile") }] : buildWorkspaceBreadcrumbs(workspace, { label: text("profile") })}
    >
      <PageTabs
        tabs={tabs}
        activeTab={activeTab}
        onChange={changeTab}
        variant="line"
        ariaLabel={text("sections")}
        idPrefix="account-profile"
      />
      <PageTabPanel idPrefix="account-profile" tabId={activeTab} className="settings-compact">
        {activeTab === "openstack" ? <OpenStackConnectionsPage /> : null}
        {activeTab === "profile" ? (
          <ProfilePage profilePath={profilePath} showSettingsCards showConnectionsSection={false} onUnsavedChangesChange={setHasUnsavedChanges} />
        ) : null}
        {activeTab === "connections" ? (
          <>
            {nativeAccess.length > 0 && (
              <NativeS3AccessSection
                items={nativeAccess}
                reload={() => setAccessRevision((value) => value + 1)}
                canRemoveSelfServiceLink={generalSettings.private_s3_connections_enabled}
              />
            )}
            {canAccessPrivateConnections && <ProfilePage profilePath={profilePath} showSettingsCards={false} showConnectionsSection
              onUnsavedChangesChange={setHasUnsavedChanges} />}
          </>
        ) : null}
        {activeTab === "security" ? <SecurityPage onUnsavedChangesChange={setHasUnsavedChanges} /> : null}
        {activeTab === "api-tokens" ? (
          <ApiTokensPage onUnsavedChangesChange={setHasUnsavedChanges} />
        ) : null}
      </PageTabPanel>
      <SettingsNavigationGuard dirty={hasUnsavedChanges} onDiscard={() => setHasUnsavedChanges(false)} title={text("discardTitle")} description={text("discardDescription")} confirmLabel={text("discard")} cancelLabel={text("keepEditing")} closeLabel={text("close")} />
      {pendingTab ? (
        <ProfileConfirmation
          title={text("discardTitle")}
          description={text("discardDescription")}
          confirmLabel={text("discard")}
          cancelLabel={text("keepEditing")}
          onCancel={() => setPendingTab(null)}
          onConfirm={() => {
            const nextTab = pendingTab;
            setPendingTab(null);
            applyTabChange(nextTab);
          }}
        />
      ) : null}
    </PageShell>
  );
}
