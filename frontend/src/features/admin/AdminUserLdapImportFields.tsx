/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { KeyboardEvent } from "react";
import type { LDAPProviderInfo, OidcProviderInfo } from "../../api/auth";
import type { LdapImportSearchItem } from "../../api/users";
import { SettingsButton } from "../../components/settings/SettingsControls";
import { SettingsChoiceRow, SettingsSection } from "../../components/settings/SettingsLayout";
import UiBadge from "../../components/ui/UiBadge";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import { uiPanelMutedClass } from "../../components/ui/styles";
import type { UsersText } from "./usersMessage";
import { useSharedI18n } from "../shared/sharedI18n";

export type UserCreationSource = "local" | "invitation" | "ldap" | "oidc";

export default function AdminUserLdapImportFields({
  source,
  onSourceChange,
  providers,
  providersLoading,
  providerId,
  onProviderChange,
  query,
  onQueryChange,
  onSearch,
  searchLoading,
  searchError,
  items,
  truncated,
  searchPerformed,
  selected,
  onSelect,
  onLinkExisting,
  onRestore,
  oidcProviders,
  oidcProvidersLoading,
  oidcProviderId,
  onOidcProviderChange,
  oidcIssuer,
  onOidcIssuerChange,
  oidcSubject,
  onOidcSubjectChange,
  onSendOidcInstructions,
  sendingOidcInstructions,
  sendWelcomeEmail,
  onSendWelcomeEmailChange,
  busy,
  text,
}: {
  source: UserCreationSource;
  onSourceChange: (source: UserCreationSource) => void;
  providers: LDAPProviderInfo[];
  providersLoading: boolean;
  providerId: string;
  onProviderChange: (providerId: string) => void;
  query: string;
  onQueryChange: (query: string) => void;
  onSearch: () => void;
  searchLoading: boolean;
  searchError: string | null;
  items: LdapImportSearchItem[];
  truncated: boolean;
  searchPerformed: boolean;
  selected: LdapImportSearchItem | null;
  onSelect: (item: LdapImportSearchItem) => void;
  onLinkExisting: (item: LdapImportSearchItem) => void;
  onRestore: (item: LdapImportSearchItem) => void;
  oidcProviders: OidcProviderInfo[];
  oidcProvidersLoading: boolean;
  oidcProviderId: string;
  onOidcProviderChange: (providerId: string) => void;
  oidcIssuer: string;
  onOidcIssuerChange: (issuer: string) => void;
  oidcSubject: string;
  onOidcSubjectChange: (subject: string) => void;
  onSendOidcInstructions: () => void;
  sendingOidcInstructions: boolean;
  sendWelcomeEmail: boolean;
  onSendWelcomeEmailChange: (send: boolean) => void;
  busy: boolean;
  text: UsersText;
}) {
  const { text: sharedText } = useSharedI18n();
  const canSearch = !busy && !searchLoading && Boolean(providerId) && query.trim().length >= 2;

  const handleSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter" || !canSearch) return;
    event.preventDefault();
    onSearch();
  };

  return (
    <SettingsSection title={text("identitySource")} description={text("identitySourceDescription")} presentation="compact">
      <div className="settings-fields">
        <fieldset aria-label={text("identitySource")}>
          <SettingsChoiceRow
            type="radio"
            name="user-creation-source"
            title={text("localAccount")}
            description={text("localAccountDescription")}
            checked={source === "local" || source === "invitation"}
            disabled={busy}
            onChange={() => onSourceChange("local")}
          />
          {(source === "local" || source === "invitation") && (
            <div className="ml-4 mt-1 border-l pl-3">
              <p className="settings-description">{text("localPasswordProvisioning")}</p>
              <fieldset aria-label={text("localPasswordProvisioning")}>
                <SettingsChoiceRow
                  type="radio"
                  name="local-password-mode"
                  title={text("localPasswordAdministrator")}
                  checked={source === "local"}
                  disabled={busy}
                  onChange={() => onSourceChange("local")}
                />
                <SettingsChoiceRow
                  type="radio"
                  name="local-password-mode"
                  title={sharedText("Email invitation")}
                  description={sharedText("The recipient chooses their password from a link valid for 48 hours.")}
                  checked={source === "invitation"}
                  disabled={busy}
                  onChange={() => onSourceChange("invitation")}
                />
              </fieldset>
            </div>
          )}
          <SettingsChoiceRow
            type="radio"
            name="user-creation-source"
            title={text("ldapDirectory")}
            description={text("ldapDirectoryDescription")}
            checked={source === "ldap"}
            disabled={busy}
            onChange={() => onSourceChange("ldap")}
          />
          <SettingsChoiceRow
            type="radio"
            name="user-creation-source"
            title={text("oidcAccount")}
            description={text("oidcAccountDescription")}
            checked={source === "oidc"}
            disabled={busy}
            onChange={() => onSourceChange("oidc")}
          />
        </fieldset>

        {source === "ldap" && (
          <div className="settings-stack">
            <UiSelect
              label={text("ldapProvider")}
              value={providerId}
              disabled={busy || providersLoading || providers.length === 0}
              onChange={(event) => onProviderChange(event.target.value)}
            >
              <option value="">{providersLoading ? text("loadingLdapProviders") : text("selectLdapProvider")}</option>
              {providers.map((provider) => (
                <option key={provider.id} value={provider.id}>{provider.display_name}</option>
              ))}
            </UiSelect>
            {!providersLoading && providers.length === 0 && (
              <UiInlineMessage tone="warning">{text("noLdapProviders")}</UiInlineMessage>
            )}
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-[16rem] flex-1">
                <UiInput
                  id="admin-user-ldap-search"
                  label={text("searchLdapDirectory")}
                  value={query}
                  disabled={busy || !providerId}
                  placeholder={text("ldapSearchPlaceholder")}
                  aria-describedby="admin-user-ldap-search-hint"
                  onChange={(event) => onQueryChange(event.target.value)}
                  onKeyDown={handleSearchKeyDown}
                />
              </div>
              <SettingsButton
                variant="secondary"
                disabled={!canSearch}
                onClick={onSearch}
              >
                {searchLoading ? text("searching") : text("search")}
              </SettingsButton>
            </div>
            <p id="admin-user-ldap-search-hint" className="ui-caption-token-muted">
              {text("ldapSearchHint")}
            </p>
            {searchError && <UiInlineMessage tone="error" role="alert">{searchError}</UiInlineMessage>}
            {truncated && <UiInlineMessage tone="info">{text("ldapSearchTruncated")}</UiInlineMessage>}
            {searchPerformed && !searchLoading && !searchError && items.length === 0 && (
              <UiInlineMessage tone="neutral">{text("noLdapMatches")}</UiInlineMessage>
            )}
            {items.length > 0 && (
              <div
                className="settings-stack max-h-80 overflow-y-auto pr-1"
                role="list"
                aria-label={text("ldapSearchResults")}
              >
                {items.map((item) => {
                  const linked = item.linked_user;
                  const emailMatch = item.email_match_user;
                  const isSelected = selected?.selection_token === item.selection_token;
                  return (
                    <div key={item.selection_token} role="listitem" className={`${uiPanelMutedClass} p-3`}>
                      <div className="ui-wrap-start-between">
                        <div className="min-w-0">
                          <div className="font-medium text-[var(--ui-text)]">
                            {item.full_name || item.email || item.directory_dn}
                          </div>
                          {item.email && <div className="ui-caption-token-muted">{item.email}</div>}
                          <div className="ui-caption break-all text-[var(--ui-text-muted)]">{item.directory_dn}</div>
                        </div>
                        <div className="ui-wrap-row">
                          {item.identity_state === "linked" && <UiBadge tone="neutral">{text("alreadyLinked")}</UiBadge>}
                          {item.identity_state === "revoked" && <UiBadge tone="warning">{text("revokedLink")}</UiBadge>}
                          {isSelected && <UiBadge tone="primary">{text("selected")}</UiBadge>}
                        </div>
                      </div>
                      {linked && (
                        <p className="settings-description mt-2">
                          {text("ldapLinkedUser", { email: linked.email })}
                        </p>
                      )}
                      {!linked && emailMatch && (
                        <p className="settings-description mt-2">
                          {text("ldapEmailMatch", { email: emailMatch.email })}
                        </p>
                      )}
                      {!item.email && (
                        <p className="settings-description mt-2">{text("ldapMissingEmail")}</p>
                      )}
                      <div className="mt-2 flex flex-wrap gap-2">
                        {item.identity_state === "available" && !emailMatch && (
                          <SettingsButton variant="secondary" disabled={busy} onClick={() => onSelect(item)}>
                            {text("useLdapEntry")}
                          </SettingsButton>
                        )}
                        {item.identity_state === "available" && emailMatch && (
                          <SettingsButton disabled={busy} onClick={() => onLinkExisting(item)}>
                            {text("linkExistingUser")}
                          </SettingsButton>
                        )}
                        {item.identity_state === "revoked" && linked && (
                          <SettingsButton variant="secondary" disabled={busy} onClick={() => onRestore(item)}>
                            {text("restoreLdapLink")}
                          </SettingsButton>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            <SettingsChoiceRow
              title={text("ldapWelcomeEmail")}
              description={text("ldapWelcomeEmailDescription")}
              checked={sendWelcomeEmail}
              disabled={busy}
              onChange={onSendWelcomeEmailChange}
            />
          </div>
        )}

        {source === "oidc" && (
          <div className="settings-stack">
            <UiSelect
              label={text("oidcProvider")}
              value={oidcProviderId}
              disabled={busy || oidcProvidersLoading || oidcProviders.length === 0}
              onChange={(event) => onOidcProviderChange(event.target.value)}
            >
              <option value="">{oidcProvidersLoading ? text("loadingOidcProviders") : text("selectOidcProvider")}</option>
              {oidcProviders.map((provider) => (
                <option key={provider.id} value={provider.id}>{provider.display_name}</option>
              ))}
            </UiSelect>
            {!oidcProvidersLoading && oidcProviders.length === 0 && (
              <UiInlineMessage tone="warning">{text("noOidcProviders")}</UiInlineMessage>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              <UiInput
                id="admin-user-oidc-issuer"
                label={text("oidcIssuer")}
                value={oidcIssuer}
                disabled={busy}
                onChange={(event) => onOidcIssuerChange(event.target.value)}
              />
              <UiInput
                id="admin-user-oidc-subject"
                label={text("oidcSubject")}
                value={oidcSubject}
                disabled={busy}
                onChange={(event) => onOidcSubjectChange(event.target.value)}
              />
            </div>
            <p className="settings-description">
              {oidcIssuer.trim() && oidcSubject.trim()
                ? text("oidcIdentityKnownDescription")
                : text("oidcEmailOnlyDescription")}
            </p>
            <div>
              <SettingsButton
                variant="secondary"
                type="button"
                disabled={busy || sendingOidcInstructions || !oidcProviderId}
                onClick={onSendOidcInstructions}
              >
                {sendingOidcInstructions ? text("sendingOidcSigninInstructions") : text("sendOidcSigninInstructions")}
              </SettingsButton>
            </div>
          </div>
        )}
      </div>
    </SettingsSection>
  );
}
