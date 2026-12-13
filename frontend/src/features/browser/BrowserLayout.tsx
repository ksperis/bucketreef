/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Outlet, useLocation, useSearchParams } from "react-router-dom";
import AccountControlIcon from "../../components/AccountControlIcon";
import Layout from "../../components/Layout";
import PageBanner from "../../components/PageBanner";
import PageEmptyState from "../../components/PageEmptyState";
import type { SidebarBodyRenderArgs, SidebarLink } from "../../components/Sidebar";
import TopbarContextAccountSelector, {
  type ContextAccessMode,
} from "../../components/TopbarContextAccountSelector";
import TopbarStaticAccountControl from "../../components/TopbarStaticAccountControl";
import { useShellI18n } from "../../components/shellMessages";
import { BrowserContextProvider, useBrowserContext } from "./BrowserContext";
import { fetchManagerContext } from "../../api/managerContext";
import { formatAccountLabel } from "../shared/storageEndpointLabel";
import type { TopbarControlDescriptor } from "../../components/topbarControlsLayout";
import {
  TOPBAR_CONTEXT_SELECTOR_ESTIMATED_LABEL_WIDTH,
  TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS,
  TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS,
} from "../../components/topbarControlWidths";
import {
  canAccessPrivateConnectionsSection,
  readStoredUser,
} from "../../utils/workspaces";
import { useBrowserI18n } from "./browserI18n";
import { useOpenStackProjectSelector } from "../shared/useOpenStackProjectSelector";
import OpenStackRegionControl, { OpenStackRegionIcon } from "../shared/OpenStackRegionControl";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import ExecutionDestinationControl, {
  buildExecutionDestinationControlModel,
} from "../shared/ExecutionDestinationControl";
import { BROWSER_ACCESS_LABELS } from "../shared/browserAccessLabels";
import { useI18n } from "../../i18n";

export type BrowserSidebarBodyRenderer = (args: SidebarBodyRenderArgs) => ReactNode;

type BrowserSidebarSlotContextValue = {
  setSidebarBody: (renderer: BrowserSidebarBodyRenderer | null) => void;
};

const BrowserSidebarSlotContext = createContext<BrowserSidebarSlotContextValue>({
  setSidebarBody: () => undefined,
});

const BROWSER_FALLBACK_NAV_LINKS: SidebarLink[] = [
  { to: "/browser", label: "Browser", end: true, iconName: "folder" },
];

type BrowserIdentityState = {
  iamIdentity: string | null;
  accessMode: ContextAccessMode;
};

const EMPTY_BROWSER_IDENTITY_STATE: BrowserIdentityState = {
  iamIdentity: null,
  accessMode: null,
};

export function useBrowserSidebarSlot(): BrowserSidebarSlotContextValue {
  return useContext(BrowserSidebarSlotContext);
}

function BrowserShell() {
  const { text } = useBrowserI18n();
  const { t } = useI18n();
  const { text: shellText } = useShellI18n();
  const { generalSettings } = useGeneralSettings();
  const location = useLocation();
  const {
    contexts,
    contextsLoaded,
    refreshContexts,
    selectedContextId,
    selectedExecutionEndpointId,
    setExecutionEndpointId,
    requiresContextSelection,
    sessionAccountName,
    accessError,
    contextUnavailable,
  } = useBrowserContext();
  const [identityState, setIdentityState] = useState<BrowserIdentityState>(EMPTY_BROWSER_IDENTITY_STATE);
  const [sidebarBody, setSidebarBodyState] = useState<BrowserSidebarBodyRenderer | null>(null);
  const canManagePrivateConnections = useMemo(
    () => canAccessPrivateConnectionsSection(readStoredUser()),
    [],
  );
  const normalizedPath = location.pathname.replace(/\/+$/, "") || "/";
  const isBrowserExplorerRoute = normalizedPath === "/browser";
  const selected = contexts.find((a) => a.id === selectedContextId);
  const browserMode = selected?.browser_mode;
  const canLoadManagerIdentity = !(
    browserMode || selected?.kind === "portal_account" ||
    selected?.kind === "connection" && selected.capabilities.can_manage_iam === false
  );
  const browserAccessLabel = browserMode === "connection"
    ? t({ en: "Shared S3 connection", fr: "Connexion S3 partagée", de: "Gemeinsame S3-Verbindung", zh: "共享 S3 连接" })
    : browserMode ? t(BROWSER_ACCESS_LABELS[browserMode]) : null;
  const managerIdentityLabel = identityState.iamIdentity
    ? identityState.accessMode === "connection"
      ? text("S3 Identity: {identity}", { identity: identityState.iamIdentity })
      : text("IAM Identity: {identity}", { identity: identityState.iamIdentity })
    : null;
  const selectedLabel = selected
    ? formatAccountLabel(selected)
    : requiresContextSelection
      ? text("No account selected")
      : sessionAccountName || text("S3 session");

  useEffect(() => {
    if (!isBrowserExplorerRoute) {
      setIdentityState(EMPTY_BROWSER_IDENTITY_STATE);
      return;
    }
    if (!requiresContextSelection) {
      setIdentityState({ iamIdentity: null, accessMode: "session" });
      return;
    }
    if (!selectedContextId) {
      setIdentityState(EMPTY_BROWSER_IDENTITY_STATE);
      return;
    }
    if (!canLoadManagerIdentity) {
      setIdentityState(EMPTY_BROWSER_IDENTITY_STATE);
      return;
    }
    let isMounted = true;
    fetchManagerContext(selectedContextId)
      .then((data) => {
        if (!isMounted) return;
        setIdentityState({
          iamIdentity: data.iam_identity ?? null,
          accessMode: data.access_mode,
        });
      })
      .catch(() => {
        if (!isMounted) return;
        setIdentityState(EMPTY_BROWSER_IDENTITY_STATE);
      });
    return () => {
      isMounted = false;
    };
  }, [canLoadManagerIdentity, isBrowserExplorerRoute, requiresContextSelection, selectedContextId]);

  const [searchParams, setSearchParams] = useSearchParams();
  const handleS3AccountChange = (selectedValue: string) => {
    const value = selectedValue || null;
    if (value === selectedContextId) return;
    const nextParams = new URLSearchParams(searchParams);
    if (value) nextParams.set("ctx", value);
    else nextParams.delete("ctx");
    if (contextUnavailable) {
      nextParams.delete("bucket");
      nextParams.delete("prefix");
    }
    // Keep the mounted draft and executor until route guards accept the change.
    setSearchParams(nextParams, { replace: true });
  };
  const openStackSelector = useOpenStackProjectSelector({
    enabled: requiresContextSelection && isBrowserExplorerRoute && generalSettings.openstack_enabled,
    activeContext: selected,
    refreshContexts,
    onActivated: handleS3AccountChange,
  });
  const showSelector = requiresContextSelection && (
    contexts.length > 1 || (contextUnavailable && contexts.length > 0) || openStackSelector.candidateCount > 0
  );
  const hasSelectableContext = contexts.length > 0 || openStackSelector.candidateCount > 0;
  const setSidebarBody = useCallback((renderer: BrowserSidebarBodyRenderer | null) => {
    setSidebarBodyState(() => renderer);
  }, []);
  const sidebarSlotValue = useMemo(
    () => ({ setSidebarBody }),
    [setSidebarBody],
  );

  const topbarControlDescriptors: TopbarControlDescriptor[] = [
    {
      id: "account",
      icon: <AccountControlIcon className="h-4 w-4" />,
      selectedLabel,
      priority: 10,
      estimatedIconWidth: 36,
      estimatedLabelWidth: TOPBAR_CONTEXT_SELECTOR_ESTIMATED_LABEL_WIDTH,
      keepLabel: !showSelector,
      renderControl: (mode) =>
        showSelector ? (
          <TopbarContextAccountSelector
            contexts={contexts}
            additionalOptions={openStackSelector.selectorOptions}
            selectedContextId={selectedContextId}
            onContextChange={(value) => openStackSelector.handleContextChange(value, handleS3AccountChange)}
            selectedLabel={selectedLabel}
            identityLabel={browserAccessLabel ?? managerIdentityLabel}
            identityHeading={browserAccessLabel
              ? t({ en: "Browser access", fr: "Accès Browser", de: "Browser-Zugriff", zh: "Browser 访问" })
              : undefined}
            widthClassName={mode === "icon" ? TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS : TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS}
            icon={<AccountControlIcon className="h-4 w-4" />}
            triggerMode={mode}
            disabled={openStackSelector.busy}
          />
        ) : (
          <TopbarStaticAccountControl
            mode={mode}
            selectedLabel={selectedLabel}
            title={browserAccessLabel ?? managerIdentityLabel ?? undefined}
            icon={<AccountControlIcon className="h-4 w-4" />}
            muted={!selected}
          />
        ),
    },
  ];
  if (openStackSelector.region.visible) {
    topbarControlDescriptors.push({
      id: "region",
      icon: <OpenStackRegionIcon className="h-4 w-4" />,
      selectedLabel: openStackSelector.region.currentRegion ?? shellText("selectRegion"),
      priority: 20,
      estimatedIconWidth: 36,
      estimatedLabelWidth: 176,
      renderControl: (mode) => (
        <OpenStackRegionControl
          mode={mode}
          currentRegion={openStackSelector.region.currentRegion}
          currentTargetId={openStackSelector.region.currentTargetId}
          options={openStackSelector.region.options}
          loading={openStackSelector.region.loading}
          onChange={openStackSelector.region.onChange}
        />
      ),
    });
  } else if (
    selected?.kind === "connection"
    && Boolean(selected.destination_switching_allowed)
    && selected.execution_destinations.length > 1
    && selectedExecutionEndpointId != null
  ) {
    const executionDestinations = selected.execution_destinations;
    const { active: activeExecutionDestination, options: destinationOptions } =
      buildExecutionDestinationControlModel(
        executionDestinations,
        selectedExecutionEndpointId,
        selected.endpoint_id,
        shellText("rgwZone"),
      );
    if (activeExecutionDestination) {
      topbarControlDescriptors.push({
        id: "destination",
        icon: <OpenStackRegionIcon className="h-4 w-4" />,
        selectedLabel: activeExecutionDestination.name,
        priority: 20,
        estimatedIconWidth: 36,
        estimatedLabelWidth: 208,
        renderControl: (mode) => (
          <ExecutionDestinationControl
            mode={mode}
            currentLabel={activeExecutionDestination.name}
            currentTargetId={String(activeExecutionDestination.endpoint_id)}
            options={destinationOptions}
            onChange={(value) => setExecutionEndpointId(Number(value))}
          />
        ),
      });
    }
  }

  return (
    <BrowserSidebarSlotContext.Provider value={sidebarSlotValue}>
      <Layout
        navLinks={BROWSER_FALLBACK_NAV_LINKS.map((link) => ({ ...link, label: text(link.label) }))}
        headerTitle={text("Browser")}
        sidebarTitle={text("Browser")}
        hideHeader
        hideSidebar={isBrowserExplorerRoute && !sidebarBody}
        renderSidebarBody={sidebarBody ?? undefined}
        topbarControlDescriptors={isBrowserExplorerRoute ? topbarControlDescriptors : undefined}
        mainClassName={isBrowserExplorerRoute ? "pb-0" : undefined}
        disableMainScroll={isBrowserExplorerRoute}
      >
        {isBrowserExplorerRoute && accessError ? <PageBanner tone="warning">{accessError}</PageBanner> : null}
        {isBrowserExplorerRoute && contextUnavailable ? (
          <PageBanner tone="warning">{t({
            en: "The requested Browser context is unavailable.",
            fr: "Le contexte Browser demandé n’est pas disponible.",
            de: "Der angeforderte Browser-Kontext ist nicht verfügbar.",
            zh: "请求的 Browser 上下文不可用。",
          })}</PageBanner>
        ) : null}
        {isBrowserExplorerRoute && openStackSelector.error ? (
          <PageBanner tone="warning" className="mb-3">{openStackSelector.error}</PageBanner>
        ) : null}
        {isBrowserExplorerRoute && requiresContextSelection && contextsLoaded && openStackSelector.candidatesLoaded && !selectedContextId ? (
          <>
            <h1 className="sr-only">{text("Browser")}</h1>
            <PageEmptyState
              title={hasSelectableContext ? text("Select a Browser context") : text("No private Browser connection")}
              description={
                hasSelectableContext
                  ? text("Choose a Browser context explicitly to start browsing.")
                  : canManagePrivateConnections
                    ? text("Accounts, RGW users and Admin S3 connections are unavailable in Browser. Create a private connection with a dedicated access key.")
                    : text("Accounts, RGW users and Admin S3 connections are unavailable in Browser. Ask your administrator to allow manual private connections before adding a dedicated access key.")
              }
              primaryAction={canManagePrivateConnections ? {
                label: text("Manage private connections"),
                to: "/browser/profile?tab=connections",
              } : undefined}
              tone="warning"
              className="h-full"
            />
          </>
        ) : (
          <Outlet key={`${selectedContextId ?? "session"}`} />
        )}
      </Layout>
      {openStackSelector.dialog}
    </BrowserSidebarSlotContext.Provider>
  );
}

export default function BrowserLayout() {
  return (
    <BrowserContextProvider>
      <BrowserShell />
    </BrowserContextProvider>
  );
}
