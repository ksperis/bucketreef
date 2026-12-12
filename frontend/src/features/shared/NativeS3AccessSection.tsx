/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { type NativeS3Access, removeNativeS3SelfService } from "../../api/nativeS3Access";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { useI18n } from "../../i18n";
import { BROWSER_ACCESS_LABELS } from "../admin/BrowserAccessModeSelect";

const STATES = {
  pending: { en: "Pending", fr: "En attente", de: "Ausstehend", zh: "待处理" },
  provisioning: { en: "Provisioning", fr: "Provisionnement", de: "Wird bereitgestellt", zh: "正在配置" },
  active: { en: "Ready", fr: "Prêt", de: "Bereit", zh: "就绪" },
  retained: { en: "Retained", fr: "Conservé", de: "Aufbewahrt", zh: "已保留" },
  unavailable: { en: "Unavailable", fr: "Indisponible", de: "Nicht verfügbar", zh: "不可用" },
  failed: { en: "Failed", fr: "En erreur", de: "Fehlgeschlagen", zh: "失败" },
  cleanup_pending: { en: "Cleanup pending", fr: "Nettoyage en attente", de: "Bereinigung ausstehend", zh: "等待清理" },
};

const NATIVE_ACCESS_TITLE = { en: "Managed S3 access", fr: "Accès S3 gérés", de: "Verwalteter S3-Zugriff", zh: "托管 S3 访问" };

export default function NativeS3AccessSection({ items, reload, canRemoveSelfServiceLink }: {
  items: NativeS3Access[];
  reload: () => void;
  canRemoveSelfServiceLink: boolean;
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const revoke = async (id: number) => {
    setBusy(id);
    setFailed(false);
    try {
      await removeNativeS3SelfService(id);
      reload();
    } catch {
      setFailed(true);
    } finally {
      setBusy(null);
    }
  };
  const empty = t({ en: "No managed access", fr: "Aucun accès géré", de: "Kein verwalteter Zugriff", zh: "没有托管访问" });
  const columns: DataTableColumn<NativeS3Access>[] = [
    { id: "resource", label: t({ en: "Resource", fr: "Ressource", de: "Ressource", zh: "资源" }), primary: true, render: (item) => item.resource_name },
    { id: "mode", label: t({ en: "Mode", fr: "Mode", de: "Modus", zh: "模式" }), render: (item) => t(BROWSER_ACCESS_LABELS[item.mode]) },
    { id: "state", label: t({ en: "State", fr: "État", de: "Status", zh: "状态" }), render: (item) => t(STATES[item.state as keyof typeof STATES] ?? STATES.unavailable) },
    {
      id: "actions", label: "Actions", align: "right", mobileRole: "actions",
      render: (item) => {
        const context = item.resource_kind === "account" ? String(item.resource_id) : `s3u-${item.resource_id}`;
        return (
          <ListActions>
            {item.browser_available && (
              <Link className="ui-link-secondary" to={`/browser?ctx=${context}`}>
                {["failed", "cleanup_pending"].includes(item.state)
                  ? t({ en: "Retry in Browser", fr: "Réessayer dans Browser", de: "Im Browser erneut versuchen", zh: "在 Browser 中重试" })
                  : t({ en: "Open Browser", fr: "Ouvrir Browser", de: "Browser öffnen", zh: "打开 Browser" })}
              </Link>
            )}
            {canRemoveSelfServiceLink && item.self_service && item.id !== null && (
              <ListActionButton type="button" disabled={busy !== null} onClick={() => void revoke(item.id!)}>
                {t({ en: "Remove my access link", fr: "Retirer mon lien d’accès", de: "Meinen Zugriffslink entfernen", zh: "移除我的访问链接" })}
              </ListActionButton>
            )}
          </ListActions>
        );
      },
    },
  ];
  return (
    <SettingsSection title={t(NATIVE_ACCESS_TITLE)}>
      {failed && <p role="alert">{t({ en: "The link could not be removed.", fr: "Le lien n’a pas pu être retiré.", de: "Der Link konnte nicht entfernt werden.", zh: "无法移除链接。" })}</p>}
      <DataTableShell columns={columns} rows={items} rowKey={(item) => `${item.resource_kind}:${item.resource_id}`}
        status={items.length ? "ready" : "empty"} emptyMessage={empty} loadingMessage={empty} errorMessage={empty} responsiveCards />
    </SettingsSection>
  );
}
