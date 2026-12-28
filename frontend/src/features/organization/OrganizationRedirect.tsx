/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { listDelegatedOrganizations, type OrganizationSummary } from "../../api/organizations";
import { useAdminI18n } from "../admin/adminI18n";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { RouteFallback } from "../../routerGuards";
import { CLIENT_STORAGE_KEYS, readClientStorage } from "../../utils/clientStorage";
import { extractApiError } from "../../utils/apiError";
import { resolveUrlScopedSelection } from "../../utils/urlScopedSelection";
import { organizationPagePath } from "../../navigation/workspacePages";

/**
 * Flat `/organization` entry point: resolve the delegated organization from the
 * URL-less workspace selection (last organization fallback, then the first
 * delegated organization) and deep-link to its dashboard.
 */
export default function OrganizationRedirect() {
  const { text } = useAdminI18n();
  const [organizations, setOrganizations] = useState<OrganizationSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    void listDelegatedOrganizations(abort.signal).then((rows) => {
      if (!abort.signal.aborted) {
        setOrganizations(rows);
        setError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) setError(extractApiError(cause, text("Could not load organizations")));
    });
    return () => abort.abort();
  }, [revision, text]);

  if (error) {
    return <UiInlineMessage tone="error">{error}{" "}
      <UiButton variant="secondary" onClick={() => {
        setError(null);
        setRevision((value) => value + 1);
      }}>{text("Retry")}</UiButton>
    </UiInlineMessage>;
  }
  if (organizations === null) return <RouteFallback />;
  if (!organizations.length) {
    return <UiInlineMessage tone="info">{text("No organization administration access")}</UiInlineMessage>;
  }
  const resolved = resolveUrlScopedSelection({
    availableIds: organizations.map((row) => String(row.id)),
    urlValue: null,
    currentValue: null,
    fallbackValues: [readClientStorage(CLIENT_STORAGE_KEYS.selectedOrganization)],
  });
  if (resolved === null) return <RouteFallback />;
  return <Navigate to={organizationPagePath(Number(resolved), "dashboard")} replace />;
}