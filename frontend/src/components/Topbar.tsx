/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { EffectiveUserAccess, UiRole, UserAvatarDescriptor } from "../api/users";
import { useMediaQuery } from "../hooks/useMediaQuery";
import {
  canAccessOpenStackProfileSection,
  canAccessPrivateConnectionsSection,
  readStoredUser,
  SESSION_USER_UPDATED_EVENT,
} from "../utils/workspaces";
import type { WorkspaceSwitcherModel } from "./EnvironmentSwitcher";
import ThemeToggle from "./ThemeToggle";
import TopbarAccountMenu from "./TopbarAccountMenu";
import TopbarNotifications from "./TopbarNotifications";
import TopbarWorkspaceSelector from "./TopbarWorkspaceSelector";
import { HamburgerIcon } from "./topbarIcons";
import { sizeTopbarControls, TOPBAR_CONTROL_GAP, type TopbarControlDescriptor } from "./topbarControlsLayout";
import { useShellI18n, type ShellText } from "./shellMessages";
import { useGeneralSettings } from "./GeneralSettingsContext";

type TopbarProps = {
  projectName?: string;
  section?: string;
  inlineContent?: ReactNode;
  controlsContent?: ReactNode;
  controlDescriptors?: TopbarControlDescriptor[];
  userEmail?: string | null;
  onLogout?: () => void;
  contextAction?: ReactNode;
  showMobileMenuButton?: boolean;
  mobileMenuOpen?: boolean;
  onMobileMenuToggle?: () => void;
  showWorkspaceSwitcher?: boolean;
  workspaceSwitcher?: WorkspaceSwitcherModel | null;
  profilePath?: string;
};

type StoredTopbarUser = {
  full_name?: string | null;
  avatar?: UserAvatarDescriptor | null;
  role?: UiRole | null;
  effective_access?: Pick<
    EffectiveUserAccess,
    | "can_create_manual_private_connections"
    | "can_provision_managed_private_connections"
    | "has_owned_private_connections"
  > | null;
  authType?: "password" | "s3_session" | "oidc" | "ldap" | null;
};

const MOBILE_CONTROL_WIDTH = 144;

function resolveUiRoleLabel(user: StoredTopbarUser | null, text: ShellText): string {
  if (!user) return text("unknown");
  if (user.authType === "s3_session") return text("s3Session");
  if (user.role === "ui_superadmin") return text("superadmin");
  if (user.role === "ui_admin") return text("admin");
  if (user.role === "ui_user") return text("user");
  if (user.role === "ui_none") return text("noAccess");
  return text("unknown");
}

export default function Topbar({
  section,
  inlineContent,
  controlsContent,
  controlDescriptors,
  userEmail,
  onLogout,
  contextAction,
  showMobileMenuButton = false,
  mobileMenuOpen = false,
  onMobileMenuToggle,
  showWorkspaceSwitcher = true,
  workspaceSwitcher,
  profilePath = "/",
}: TopbarProps) {
  const { text } = useShellI18n();
  const { generalSettings, runtimeSurfaces } = useGeneralSettings();
  const [storedUser, setStoredUser] = useState<StoredTopbarUser | null>(
    () => readStoredUser() as StoredTopbarUser | null,
  );
  const isS3Session = storedUser?.authType === "s3_session";
  const canAccessPrivateConnections =
    !isS3Session &&
    generalSettings.private_s3_connections_enabled &&
    canAccessPrivateConnectionsSection(storedUser);
  const canAccessOpenStack = canAccessOpenStackProfileSection(
    storedUser,
    runtimeSurfaces,
    generalSettings.openstack_enabled,
  );
  const uiRoleLabel = useMemo(() => resolveUiRoleLabel(storedUser, text), [storedUser, text]);

  const isMobileViewport = useMediaQuery("(max-width: 767px)");
  const usesTouchTargets = useMediaQuery("(max-width: 1023px), (pointer: coarse)");
  const [controlSpace, setControlSpace] = useState({ available: Number.POSITIVE_INFINITY, profile: 0 });

  const controlsStripRef = useRef<HTMLDivElement | null>(null);
  const profileDetailsRef = useRef<HTMLSpanElement | null>(null);

  const accountDisplay = userEmail ?? text("session");
  const accountName = storedUser?.full_name?.trim() || accountDisplay;
  useEffect(() => {
    const syncStoredUser = () => {
      setStoredUser(readStoredUser() as StoredTopbarUser | null);
    };
    window.addEventListener(SESSION_USER_UPDATED_EVENT, syncStoredUser);
    window.addEventListener("storage", syncStoredUser);
    return () => {
      window.removeEventListener(SESSION_USER_UPDATED_EVENT, syncStoredUser);
      window.removeEventListener("storage", syncStoredUser);
    };
  }, []);
  const adaptiveControlDescriptors = useMemo(
    () => (controlDescriptors?.filter((control) => control.id !== "workspace") ?? [])
      .sort((left, right) => left.priority - right.priority),
    [controlDescriptors]
  );
  const hasAdaptiveControls = adaptiveControlDescriptors.length > 0;
  const workspaceWidth = isMobileViewport ? 128 : 152;
  const layout = sizeTopbarControls([
    ...adaptiveControlDescriptors.map((control, index) => ({
      id: control.id,
      iconWidth: usesTouchTargets ? Math.max(44, control.estimatedIconWidth) : control.estimatedIconWidth,
      labelWidth: index === 0 ? 100 : 112,
      preferredWidth: isMobileViewport ? MOBILE_CONTROL_WIDTH : control.estimatedLabelWidth,
      keepLabel: control.keepLabel,
    })),
    ...(showWorkspaceSwitcher ? [{
      id: "workspace" as const,
      iconWidth: usesTouchTargets ? 44 : 36,
      labelWidth: 104,
      preferredWidth: workspaceWidth,
    }] : []),
  ], controlSpace.available, controlSpace.profile);
  const showProfileDetails = !hasAdaptiveControls || layout.showProfileDetails;
  const workspaceSlot = layout.row.find((control) => control.id === "workspace");

  useLayoutEffect(() => {
    if (!hasAdaptiveControls) return;
    const target = controlsStripRef.current;
    if (!target) return;

    const profileDetails = profileDetailsRef.current;
    const update = () => {
      const stripWidth = target.getBoundingClientRect().width;
      if (stripWidth <= 0) return;
      const detailsWidth = profileDetails?.getBoundingClientRect().width ?? 0;
      const profile = detailsWidth > 0 ? detailsWidth + TOPBAR_CONTROL_GAP : 0;
      // Use the avatar-only layout as the reference so expanding the profile
      // does not change the budget that led to that decision.
      const available = stripWidth + (showProfileDetails ? profile : 0);
      setControlSpace((current) => current.available === available && current.profile === profile
        ? current
        : { available, profile });
    };

    update();

    if (typeof ResizeObserver !== "undefined") {
      let resizeFrame = 0;
      const observer = new ResizeObserver(() => {
        cancelAnimationFrame(resizeFrame);
        resizeFrame = requestAnimationFrame(update);
      });
      observer.observe(target);
      if (profileDetails) observer.observe(profileDetails);
      return () => {
        cancelAnimationFrame(resizeFrame);
        observer.disconnect();
      };
    }

    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("resize", update);
    };
  }, [hasAdaptiveControls, showProfileDetails]);

  const workspaceControl = showWorkspaceSwitcher && (
    <TopbarWorkspaceSelector
      section={section}
      workspaceSwitcher={workspaceSwitcher}
      mode={hasAdaptiveControls && layout.fits ? workspaceSlot?.mode : undefined}
    />
  );

  return (
    <>
      <div
        data-topbar
        className="shell-topbar z-[45] shrink-0"
      >
        <div className="flex h-14 min-w-0 items-center gap-2.5 px-3 sm:px-4">
          <div className="flex min-w-0 flex-1 items-center md:gap-2">
            {showMobileMenuButton && (
              <button
                type="button"
                onClick={onMobileMenuToggle}
                aria-label={text(mobileMenuOpen ? "closeNavigation" : "openNavigation")}
                aria-controls="mobile-navigation-panel"
                aria-expanded={mobileMenuOpen}
                className="shell-control mr-2 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border transition focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 md:hidden"
              >
                <HamburgerIcon className="h-4 w-4" />
              </button>
            )}

            {hasAdaptiveControls ? (
              <div ref={controlsStripRef} className="flex min-w-0 flex-1 items-center gap-2">
                {workspaceSlot && (
                  <div
                    className="shell-topbar-control-slot shrink-0"
                    style={{ width: layout.fits ? workspaceSlot.width : Math.min(workspaceWidth, controlSpace.available) }}
                  >
                    {workspaceControl}
                  </div>
                )}
                {layout.fits && adaptiveControlDescriptors.map((descriptor, index) => {
                  const { width, mode } = layout.row[index];
                  return (
                    <div key={descriptor.id} className="shell-topbar-control-slot shrink-0" style={{ width }}>
                      {descriptor.renderControl(mode)}
                    </div>
                  );
                })}
              </div>
            ) : (
              <>
                {workspaceControl}
                {controlsContent && <div className="hidden min-w-0 items-center md:flex">{controlsContent}</div>}
              </>
            )}
          </div>

          {inlineContent && <div className="hidden min-w-0 items-center pl-1 xl:flex">{inlineContent}</div>}

          <div className="ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2">
            {contextAction && <div className="flex">{contextAction}</div>}

            <ThemeToggle />

            <TopbarNotifications enabled={!isS3Session} />

            <TopbarAccountMenu
              avatar={storedUser?.avatar}
              display={accountDisplay}
              name={accountName}
              roleLabel={uiRoleLabel}
              canAccessPrivateConnections={canAccessPrivateConnections}
              canAccessOpenStack={canAccessOpenStack}
              profilePath={profilePath}
              onLogout={onLogout}
              showDetails={showProfileDetails}
              detailsRef={profileDetailsRef}
            />
          </div>
        </div>
      </div>

      {hasAdaptiveControls && !layout.fits ? (
        <div className="shell-mobile-context-strip flex min-w-0 flex-wrap items-center gap-2 border-t px-3 py-1.5 sm:px-4">
          {adaptiveControlDescriptors.map((descriptor) => (
            <div
              key={descriptor.id}
              className="shell-topbar-control-slot grow"
              style={{ flexBasis: MOBILE_CONTROL_WIDTH, maxWidth: descriptor.estimatedLabelWidth }}
            >
              {descriptor.renderControl("icon_label")}
            </div>
          ))}
        </div>
      ) : null}

    </>
  );
}
