/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useGeneralSettings } from "./GeneralSettingsContext";
import type { TopbarDropdownOption } from "./TopbarDropdownSelect";
import CephStorageIcon from "./CephStorageIcon";
import { WorkspaceIcon } from "./topbarIcons";
import { getWorkspaceAccess } from "../api/executionContexts";
import { fetchCurrentUser } from "../api/users";
import { writeClientStorage } from "../utils/clientStorage";
import { useSession } from "../auth/SessionProvider";
import { WORKSPACE_CONTRACTS } from "../navigation/workspacePages";
import { useShellI18n } from "./shellMessages";
import {
  WORKSPACE_STORAGE_KEY,
  isAdminLikeRole,
  type WorkspaceContextAvailability,
  type WorkspaceId,
  readStoredUser,
  readStoredWorkspaceId,
  setSessionUserCache,
  resolveAvailableWorkspacesWithFlags,
  resolveWorkspaceFromPath,
} from "../utils/workspaces";

export type WorkspaceSwitcherModel = {
  currentWorkspaceId: WorkspaceId;
  currentWorkspaceLabel: string;
  options: TopbarDropdownOption[];
  onChange: (nextWorkspaceId: string) => void;
};

export function useWorkspaceNavigation(): {
  switcher: WorkspaceSwitcherModel | null;
  singleWorkspaceLabel: string | null;
} {
  const navigate = useNavigate();
  const { text } = useShellI18n();
  const location = useLocation();
  const [resolvedContextAvailability, setResolvedContextAvailability] = useState<{
    userKey: string | null;
    availability: WorkspaceContextAvailability;
  }>({
    userKey: null,
    availability: { manager: false, browser: false, portal: false },
  });
  const { generalSettings, runtimeSurfaces } = useGeneralSettings();
  const { authenticated, user, session } = useSession();
  const sessionId = session?.auth_session.id;
  const userId = user?.id;
  const userEmail = user?.email;
  const authType = user?.authType;
  const workspaceAccessAvailable = runtimeSurfaces.manager || runtimeSurfaces.portal || runtimeSurfaces.browser
    || runtimeSurfaces.organization;

  useEffect(() => {
    if (!authenticated || authType === "s3_session") return;
    let cancelled = false;
    const requestUser = readStoredUser();
    fetchCurrentUser()
      .then((currentUser) => {
        // A refresh started before a newer session update must not overwrite it.
        if (cancelled || !requestUser || readStoredUser() !== requestUser) return;
        if (userId != null && currentUser.id !== userId) return;
        setSessionUserCache({ ...requestUser, ...currentUser });
      })
      .catch(() => {
        // Auth failures are handled by the API client; keep the stored user until then.
      });
    return () => {
      cancelled = true;
    };
  }, [authenticated, sessionId, userId, userEmail, authType]);

  const requiresContextResolution =
    user?.authType !== "s3_session" &&
    (user?.role === "ui_user" || isAdminLikeRole(user?.role));
  const contextUserKey = requiresContextResolution
    ? `${user?.id ?? "unknown"}:${user?.email ?? "unknown"}`
    : null;
  const environments = useMemo(() => {
    const contextAvailability =
      contextUserKey && resolvedContextAvailability.userKey === contextUserKey
        ? resolvedContextAvailability.availability
        : contextUserKey
          ? { manager: false, browser: false }
          : undefined;
    return resolveAvailableWorkspacesWithFlags(
      user,
      generalSettings,
      contextAvailability,
      runtimeSurfaces,
    );
  }, [contextUserKey, generalSettings, resolvedContextAvailability, runtimeSurfaces, user]);
  const current = resolveWorkspaceFromPath(location.pathname, environments);

  useEffect(() => {
    if (!contextUserKey || !workspaceAccessAvailable) {
      setResolvedContextAvailability({
        userKey: contextUserKey,
        availability: { manager: false, browser: false, portal: false },
      });
      return;
    }
    let cancelled = false;
    getWorkspaceAccess().then((access) => {
      if (cancelled) return;
      setResolvedContextAvailability({
        userKey: contextUserKey,
        availability: {
          manager: access.manager.available,
          browser: access.browser.available,
          portal: access.portal.available,
          organization: access.organization.available,
        },
      });
    }).catch(() => {
      if (!cancelled) {
        setResolvedContextAvailability({
          userKey: contextUserKey,
          availability: { manager: false, browser: false, portal: false },
        });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [contextUserKey, workspaceAccessAvailable, generalSettings.organizations_enabled]);

  const currentWorkspaceId = current?.id ?? null;

  useEffect(() => {
    if (!currentWorkspaceId) {
      return;
    }
    const stored = readStoredWorkspaceId();
    if (stored !== currentWorkspaceId) {
      writeClientStorage(WORKSPACE_STORAGE_KEY, currentWorkspaceId);
    }
  }, [currentWorkspaceId]);

  const workspaceLabel = (id: WorkspaceId, label: string) => id === "organization" ? text("organization") : label;
  if (environments.length <= 1 || !current) {
    return {
      switcher: null,
      singleWorkspaceLabel: environments.length === 1
        ? workspaceLabel(environments[0].id, WORKSPACE_CONTRACTS[environments[0].id].label)
        : null,
    };
  }

  const options: TopbarDropdownOption[] = environments.map((env) => ({
    value: env.id,
    label: workspaceLabel(env.id, env.label),
    icon: workspaceIconById(env.id),
  }));

  const handleChange = (nextWorkspaceId: string) => {
    const next = environments.find((env) => env.id === nextWorkspaceId);
    if (!next) return;
    if (location.pathname.startsWith(next.path)) return;
    writeClientStorage(WORKSPACE_STORAGE_KEY, next.id);
    navigate(next.path);
  };

  return {
    switcher: {
      currentWorkspaceId: current.id,
      currentWorkspaceLabel: workspaceLabel(current.id, current.label),
      options,
      onChange: handleChange,
    },
    singleWorkspaceLabel: null,
  };
}

function workspaceIconById(id: WorkspaceId): React.ReactNode {
  if (id === "admin") return <AdminIcon className="h-4 w-4" />;
  if (id === "ceph-admin") return <CephStorageIcon className="h-4 w-4" />;
  if (id === "storage-ops") return <OpsIcon className="h-4 w-4" />;
  if (id === "manager") return <WorkspaceIcon className="h-4 w-4" />;
  if (id === "organization") return <WorkspaceIcon className="h-4 w-4" />;
  if (id === "browser") return <BrowserIcon className="h-4 w-4" />;
  return <PortalIcon className="h-4 w-4" />;
}

function AdminIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" {...props}>
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="M12 3.5 4 7v5c0 4.5 3.2 7.8 8 8.8 4.8-1 8-4.3 8-8.8V7l-8-3.5Z" />
      <path strokeLinecap="round" strokeWidth={1.6} d="M9.2 12.2 11 14l3.8-3.8" />
    </svg>
  );
}

function OpsIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" {...props}>
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="M5 6h14v12H5z" />
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="M9 10h6M9 14h6" />
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="M3 9h2M19 9h2M3 15h2M19 15h2" />
    </svg>
  );
}

function BrowserIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" {...props}>
      <rect x="3" y="4.5" width="18" height="15" rx="2.5" strokeWidth={1.6} />
      <path strokeLinecap="round" strokeWidth={1.6} d="M3 9h18" />
      <circle cx="7" cy="6.8" r="0.9" />
      <circle cx="10.5" cy="6.8" r="0.9" />
      <circle cx="14" cy="6.8" r="0.9" />
    </svg>
  );
}

function PortalIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" {...props}>
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="M12 3.5 4.5 8v8l7.5 4.5L19.5 16V8L12 3.5Z" />
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.6} d="m12 12 7.5-4M12 12l-7.5-4M12 12v8.5" />
    </svg>
  );
}
