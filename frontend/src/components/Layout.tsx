/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { WorkspaceErrorContext } from "./errors/WorkspaceErrorContext";
import { logout as logoutRequest } from "../api/auth";
import { broadcastSessionEnded } from "../auth/sessionEvents";
import ConfirmActionDialog from "./ConfirmActionDialog";
import Header from "./Header";
import Sidebar, { SidebarLink, SidebarSection, type SidebarBodyRenderArgs } from "./Sidebar";
import WorkspaceDocumentationLink from "./WorkspaceDocumentationLink";
import { resolveDocumentationUrl } from "../navigation/documentation";
import { useGeneralSettings } from "./GeneralSettingsContext";
import { resolveWorkspaceProfilePath } from "../navigation/workspacePages";
import { useShellI18n } from "./shellMessages";
import { useWorkspaceNavigation } from "./EnvironmentSwitcher";
import { PRODUCT_NAME } from "../constants/product";
import {
  WorkspacePageProvider,
  composeDocumentTitle,
  hasDocumentTitlePage,
  useArrivalSignal,
} from "./workspacePageContext";
import Topbar from "./Topbar";
import type { TopbarControlDescriptor } from "./topbarControlsLayout";
import UiDrawer from "./ui/UiDrawer";
import { useWorkspaceDrawerAnchor } from "./useWorkspaceDrawerAnchor";
import {
  clearShellViewDiscardConfirmation,
  markShellViewDiscardConfirmed,
  useUnsavedViews,
} from "./unsavedViewRegistry";
import {
  CLIENT_STORAGE_KEYS,
  clearSessionClientStorage,
  readClientStorage,
  writeClientStorage,
} from "../utils/clientStorage";
import { readStoredUser } from "../utils/workspaces";

type LayoutProps = {
  navLinks?: SidebarLink[];
  navSections?: SidebarSection[];
  headerTitle: string;
  headerSubtitle?: string;
  headerContext?: string;
  sidebarTitle?: string;
  headerInlineAction?: ReactNode;
  topbarContent?: ReactNode;
  topbarControlDescriptors?: TopbarControlDescriptor[];
  hideHeader?: boolean;
  hideTopbar?: boolean;
  topbarAction?: ReactNode;
  sidebarAction?: ReactNode;
  sidebarFooter?: ReactNode;
  renderSidebarBody?: (args: SidebarBodyRenderArgs) => ReactNode;
  hideSidebar?: boolean;
  mainClassName?: string;
  disableMainScroll?: boolean;
  children?: ReactNode;
};

function getUserEmail(): string | null {
  return readStoredUser()?.email ?? null;
}

export default function Layout({
  navLinks = [],
  navSections,
  headerTitle,
  headerSubtitle,
  headerContext,
  sidebarTitle,
  headerInlineAction,
  topbarContent,
  topbarControlDescriptors,
  hideHeader = false,
  hideTopbar = false,
  topbarAction,
  sidebarAction,
  sidebarFooter,
  renderSidebarBody,
  hideSidebar = false,
  mainClassName,
  disableMainScroll = false,
  children,
}: LayoutProps) {
  const location = useLocation();
  const workspaceContentRef = useWorkspaceDrawerAnchor();
  const { locale, text } = useShellI18n();
  const { generalSettings } = useGeneralSettings();
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [desktopSidebarCompact, setDesktopSidebarCompact] = useState(
    () => readClientStorage(CLIENT_STORAGE_KEYS.sidebarCompact) === "1",
  );
  const [viewNonce, setViewNonce] = useState(0);
  const [pendingViewReset, setPendingViewReset] = useState<{ destination: string } | null>(null);
  const arrival = useArrivalSignal(location.pathname);
  const unsavedViews = useUnsavedViews();
  const navigate = useNavigate();
  const applyViewReset = useCallback((destination: string) => {
    const currentTarget = `${location.pathname}${location.search}${location.hash}`;
    if (destination !== currentTarget) {
      // Sync the address bar with the accepted destination through the router
      // so the remounted view reads the same query. The shell confirmation is
      // the single decision for this reset: mark it so a page route guard does
      // not ask again.
      markShellViewDiscardConfirmed();
      try {
        navigate(destination, { replace: true });
      } finally {
        clearShellViewDiscardConfirmation();
      }
    }
    setViewNonce((current) => current + 1);
  }, [location, navigate]);
  const requestViewReset = useCallback((destination: string) => {
    if (unsavedViews.dirty) {
      setPendingViewReset({ destination });
      return;
    }
    applyViewReset(destination);
  }, [applyViewReset, unsavedViews.dirty]);
  const shouldShowSidebar = !hideSidebar;
  const userEmail = getUserEmail();
  const { switcher: workspaceSwitcher, singleWorkspaceLabel } = useWorkspaceNavigation();
  const logout = () => {
    void logoutRequest().catch((err) => {
      console.warn("Unable to revoke refresh session", err);
    });
    clearSessionClientStorage();
    broadcastSessionEnded();
    window.location.href = "/login";
  };
  const hasTopbarControls = Boolean(topbarControlDescriptors?.length);
  const heroInlineAction = topbarContent || hasTopbarControls ? undefined : headerInlineAction;
  const resolvedInlineTopbarContent = topbarContent ?? (hasTopbarControls ? undefined : headerInlineAction);
  const mainOverflowClass = disableMainScroll ? "overflow-hidden" : "overflow-y-auto";
  const mainClasses = `shell-page flex min-h-0 min-w-0 flex-1 flex-col ${mainOverflowClass} px-4 pb-8 pt-4 sm:px-8${
    mainClassName ? ` ${mainClassName}` : ""
  }`;
  const documentationUrl = resolveDocumentationUrl(location.pathname, {
    language: locale,
    baseUrl: generalSettings.documentation_base_url,
  });
  const resolvedTopbarAction = topbarAction || documentationUrl ? (
    <div className="flex items-center gap-1.5">
      {topbarAction}
      {documentationUrl ? <WorkspaceDocumentationLink href={documentationUrl} /> : null}
    </div>
  ) : undefined;
  const workspacePageValue = useMemo(() => ({ title: headerTitle, arrival }), [headerTitle, arrival]);

  useEffect(() => {
    setMobileSidebarOpen(false);
  }, [location.pathname, location.search, location.hash]);

  useEffect(() => {
    // A page header claims its own pathname before this effect runs; a
    // surface without a page header keeps a workspace-level document title.
    if (hasDocumentTitlePage(location.pathname)) return;
    document.title = composeDocumentTitle(headerTitle, PRODUCT_NAME);
  }, [location.pathname, headerTitle]);

  useEffect(() => {
    if (!shouldShowSidebar) {
      setMobileSidebarOpen(false);
    }
  }, [shouldShowSidebar]);

  useEffect(() => {
    if (!mobileSidebarOpen) return;
    const handleResize = () => {
      if (window.innerWidth >= 768) {
        setMobileSidebarOpen(false);
      }
    };
    window.addEventListener("resize", handleResize);
    return () => {
      window.removeEventListener("resize", handleResize);
    };
  }, [mobileSidebarOpen]);

  const handleDesktopSidebarCollapseToggle = () => {
    setDesktopSidebarCompact((current) => {
      const next = !current;
      writeClientStorage(CLIENT_STORAGE_KEYS.sidebarCompact, next ? "1" : "0");
      return next;
    });
  };

  return (
    <div className="shell-page flex h-[100dvh] overflow-hidden">
      {shouldShowSidebar && (
        <Sidebar
          title={sidebarTitle}
          workspaceLabel={singleWorkspaceLabel ?? undefined}
          sections={navSections}
          links={navLinks}
          headerAction={sidebarAction}
          footer={sidebarFooter}
          renderSidebarBody={renderSidebarBody}
          compact={desktopSidebarCompact}
          onCollapseToggle={handleDesktopSidebarCollapseToggle}
          onSamePathNavigate={requestViewReset}
        />
      )}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {!hideTopbar && (
          <Topbar
            section={headerTitle}
            inlineContent={resolvedInlineTopbarContent}
            controlDescriptors={topbarControlDescriptors}
            userEmail={userEmail}
            onLogout={logout}
            contextAction={resolvedTopbarAction}
            showMobileMenuButton={shouldShowSidebar}
            mobileMenuOpen={mobileSidebarOpen}
            onMobileMenuToggle={() => setMobileSidebarOpen((open) => !open)}
            showWorkspaceSwitcher={singleWorkspaceLabel === null}
            workspaceSwitcher={workspaceSwitcher}
            profilePath={resolveWorkspaceProfilePath(location.pathname)}
          />
        )}
        <div ref={workspaceContentRef} className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {shouldShowSidebar && mobileSidebarOpen ? (
            <UiDrawer
              ariaLabelledBy="mobile-navigation-title"
              placement="left"
              rootClassName="inset-0 md:hidden"
              showBackdrop
              backdropLabel={text("closeMobileNavigation")}
              surfaceClassName="w-[16rem] max-w-[86vw]"
              onClose={() => setMobileSidebarOpen(false)}
            >
              <div id="mobile-navigation-panel" className="h-full">
                <h2 id="mobile-navigation-title" className="sr-only">
                  {sidebarTitle ?? text("navigation")}
                </h2>
                <Sidebar
                  variant="mobile"
                  title={sidebarTitle}
                  workspaceLabel={singleWorkspaceLabel ?? undefined}
                  sections={navSections}
                  links={navLinks}
                  headerAction={sidebarAction}
                  footer={sidebarFooter}
                  renderSidebarBody={renderSidebarBody}
                  onNavigate={() => setMobileSidebarOpen(false)}
                  onSamePathNavigate={requestViewReset}
                />
              </div>
            </UiDrawer>
          ) : null}
          <main className={mainClasses}>
            {!hideHeader && (
              <Header
                title={headerTitle}
                subtitle={headerSubtitle}
                context={headerContext}
                inlineAction={heroInlineAction}
              />
            )}
            <WorkspacePageProvider value={workspacePageValue}>
              <div key={viewNonce} className="flex min-h-0 min-w-0 flex-1 flex-col space-y-4">
                <WorkspaceErrorContext.Provider value={`/${location.pathname.split("/")[1]}`}>
                  {children ?? <Outlet />}
                </WorkspaceErrorContext.Provider>
              </div>
            </WorkspacePageProvider>
          </main>
        </div>
      </div>
      {pendingViewReset ? (
        <ConfirmActionDialog
          title={text("discardUnsavedChangesTitle")}
          description={text("discardUnsavedChangesDescription")}
          confirmLabel={text("discardChangesAction")}
          cancelLabel={text("keepEditingAction")}
          confirmDisabled={unsavedViews.blocked}
          zIndexClass="z-[120]"
          onCancel={() => setPendingViewReset(null)}
          onConfirm={() => {
            const { destination } = pendingViewReset;
            setPendingViewReset(null);
            applyViewReset(destination);
          }}
        />
      ) : null}
    </div>
  );
}
