/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode,
} from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  getDelegatedOrganization, listDelegatedOrganizations,
  type DelegatedOrganization, type OrganizationSummary,
} from "../../api/organizations";
import { isRecentWebAuthnVerificationCancelled, useRecentWebAuthnStepUp } from "../../auth/useRecentWebAuthnStepUp";
import { CLIENT_STORAGE_KEYS, writeClientStorage } from "../../utils/clientStorage";
import { extractApiError } from "../../utils/apiError";
import { useAdminI18n } from "../admin/adminI18n";
import type { OrganizationAction } from "../admin/OrganizationFields";

type OrganizationWorkspaceStatus =
  | "loading" | "ready" | "empty" | "denied" | "list-error" | "detail-error";

type OrganizationWorkspaceContextValue = {
  status: OrganizationWorkspaceStatus;
  organizationId: number | null;
  organizations: OrganizationSummary[];
  organization: DelegatedOrganization | null;
  listError: string | null;
  detailError: string | null;
  mutationError: string | null;
  busy: boolean;
  revision: number;
  refreshList: () => void;
  refreshDetail: () => void;
  perform: OrganizationAction;
  selectOrganization: (id: number) => void;
  verificationDialog: ReactNode;
};

const OrganizationWorkspaceContext = createContext<OrganizationWorkspaceContextValue | null>(null);

/** Parse a deep-linked `:organizationId` path parameter without accepting floats or negatives. */
export function parseOrganizationIdParam(value: string | undefined): number | null {
  if (!value || !/^[0-9]+$/.test(value)) return null;
  const id = Number(value);
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

export function OrganizationWorkspaceProvider({ children }: { children: ReactNode }) {
  const { text } = useAdminI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const params = useParams();
  const requestedId = parseOrganizationIdParam(params.organizationId);
  const [organizations, setOrganizations] = useState<OrganizationSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [listRevision, setListRevision] = useState(0);
  const [organization, setOrganization] = useState<DelegatedOrganization | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const { runWithStepUp, verificationDialog } = useRecentWebAuthnStepUp({
    title: text("Verify with passkey"),
    description: text("Confirm your identity to continue this sensitive action in the current session."),
    cancel: text("Cancel"),
  });

  useEffect(() => {
    const abort = new AbortController();
    void listDelegatedOrganizations(abort.signal).then((rows) => {
      if (!abort.signal.aborted) {
        setOrganizations(rows);
        setListError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) setListError(extractApiError(cause, text("Could not load organizations")));
    });
    return () => abort.abort();
  }, [listRevision, text]);

  // A deep link to another organization must never keep the previous one mounted.
  useEffect(() => {
    setOrganization(null);
    setDetailError(null);
    setMutationError(null);
  }, [requestedId]);

  const delegated = requestedId !== null && (organizations ?? []).some((row) => row.id === requestedId);

  useEffect(() => {
    if (!delegated || requestedId === null) return;
    const abort = new AbortController();
    void getDelegatedOrganization(requestedId, abort.signal).then((detail) => {
      if (!abort.signal.aborted) {
        setOrganization(detail);
        setDetailError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) {
        setOrganization(null);
        setDetailError(extractApiError(cause, text("Could not load organization")));
      }
    });
    return () => abort.abort();
  }, [delegated, requestedId, revision, text]);

  const organizationId = delegated ? requestedId : null;
  useEffect(() => {
    if (organizationId !== null) writeClientStorage(CLIENT_STORAGE_KEYS.selectedOrganization, String(organizationId));
  }, [organizationId]);

  const refreshList = useCallback(() => {
    setListError(null);
    setListRevision((value) => value + 1);
  }, []);
  const refreshDetail = useCallback(() => {
    setDetailError(null);
    setRevision((value) => value + 1);
  }, []);

  const perform: OrganizationAction = useCallback(async (mutation, onError = setMutationError) => {
    setBusy(true);
    setMutationError(null);
    try {
      await runWithStepUp(mutation);
      setRevision((value) => value + 1);
    } catch (cause) {
      // Cancelling the passkey prompt is the user's own choice, not a
      // mutation failure; every other step-up consumer stays silent too.
      if (!isRecentWebAuthnVerificationCancelled(cause)) {
        onError(extractApiError(cause, text("Could not save changes")));
      }
    } finally {
      setBusy(false);
    }
  }, [runWithStepUp, text]);

  const selectOrganization = useCallback((id: number) => {
    const suffix = location.pathname.replace(/^\/organization\/\d+/, "");
    navigate(`/organization/${id}${suffix}`);
  }, [location.pathname, navigate]);

  const status: OrganizationWorkspaceStatus = useMemo(() => {
    if (listError) return "list-error";
    if (organizations === null) return "loading";
    if (!organizations.length) return "empty";
    if (requestedId === null || !delegated) return "denied";
    if (detailError) return "detail-error";
    if (organization === null) return "loading";
    return "ready";
  }, [delegated, detailError, listError, organization, organizations, requestedId]);

  const value = useMemo<OrganizationWorkspaceContextValue>(() => ({
    status,
    organizationId,
    organizations: organizations ?? [],
    organization,
    listError,
    detailError,
    mutationError,
    busy,
    revision,
    refreshList,
    refreshDetail,
    perform,
    selectOrganization,
    verificationDialog,
  }), [
    busy, detailError, listError, mutationError, organization, organizationId, organizations, perform,
    refreshDetail, refreshList, revision, selectOrganization, status, verificationDialog,
  ]);

  return <OrganizationWorkspaceContext.Provider value={value}>{children}</OrganizationWorkspaceContext.Provider>;
}

export function useOrganizationWorkspace(): OrganizationWorkspaceContextValue {
  const context = useContext(OrganizationWorkspaceContext);
  if (!context) throw new Error("useOrganizationWorkspace must be used inside OrganizationWorkspaceProvider");
  return context;
}

/**
 * Refreshes a paginated organization inventory when the context revision
 * changes: every mutation bumps the revision, and only the inventories
 * currently displayed refetch. The revision observed at mount never triggers
 * a refresh because the inventory loads once on mount anyway.
 */
export function useOrganizationInventoryRefresh(revision: number, refresh: () => void): void {
  const observed = useRef(revision);
  useEffect(() => {
    if (observed.current === revision) return;
    observed.current = revision;
    refresh();
  }, [refresh, revision]);
}