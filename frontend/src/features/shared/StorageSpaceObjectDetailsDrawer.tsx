/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ObjectPreviewNavigation } from "./ObjectDetailsDrawer";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { S3AccountSelector } from "../../api/accountParams";
import {
  deletePortalStorageSpaceObject,
  downloadPortalStorageSpaceObject,
  downloadPortalStorageSpaceObjectBounded,
  restorePortalStorageSpaceObject,
  type PortalStorageObjectVersion,
} from "../../api/portal";
import type { PortalPublicLink } from "../../api/portalSharing";
import ConfirmActionDialog from "../../components/ConfirmActionDialog";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import PageBanner from "../../components/PageBanner";
import UiButton from "../../components/ui/UiButton";
import UiCard from "../../components/ui/UiCard";
import {
  cx,
  uiMutedTextClass,
  uiTitleTextClass,
} from "../../components/ui/styles";
import { spaceMessage, cancelMessage, closeMessage, useI18n } from "../../i18n";
import { extractApiError } from "../../utils/apiError";
import { triggerBlobDownload } from "../../utils/download";
import { formatBytes } from "../../utils/format";
import { lastNonEmptyPathSegment } from "../../utils/pathSegments";
import ObjectDetailsDrawer from "./ObjectDetailsDrawer";
import ObjectPreview, { type ObjectPreviewLoadResult } from "./ObjectPreview";
import PortalObjectHistoryPanel from "../portal/PortalObjectHistoryPanel";
import PortalPublicLinkCreateDialog from "../portal/PortalPublicLinkCreateDialog";
import PortalPublicLinkRevokeDialog from "../portal/PortalPublicLinkRevokeDialog";
import PortalPublicLinksTable from "../portal/PortalPublicLinksTable";
import { portalDateTimeLabel } from "../portal/portalI18n";
import type { PortalWorkspaceSpace } from "../portal/portalWorkspaceModel";
import DetailsList from "./DetailsList";
import { useStorageSpaceObjectData } from "./useStorageSpaceObjectData";
import { useStorageSpaceObjectSharing } from "./useStorageSpaceObjectSharing";
import type { StorageSpaceObjectActionOutcome, StorageSpaceObjectDetailsView } from "./objectDetailsContract";

type PendingAction =
  | { type: "delete" }
  | { type: "restore"; version: PortalStorageObjectVersion }
  | { type: "revoke"; link: PortalPublicLink };

type StorageSpaceObjectDetailsDrawerProps = {
  navigation?: ObjectPreviewNavigation;
  accountId: S3AccountSelector;
  activeView: StorageSpaceObjectDetailsView;
  canCreatePublicLinks: boolean;
  canModify: boolean;
  createPublicLinkRequestToken?: number;
  isDeleted: boolean;
  objectKey: string;
  space: PortalWorkspaceSpace;
  onClose: () => void;
  onActionOutcome?: (outcome: StorageSpaceObjectActionOutcome) => void;
  onCreatePublicLinkRequestHandled?: () => void;
  onMessage: (message: string | null) => void;
  onPublicLinkCreated?: (link: PortalPublicLink) => void;
  onRefreshObjects: () => void;
  onViewChange: (view: StorageSpaceObjectDetailsView) => void;
};

export default function StorageSpaceObjectDetailsDrawer({
  navigation,
  accountId,
  activeView,
  canCreatePublicLinks,
  canModify,
  createPublicLinkRequestToken = 0,
  isDeleted,
  objectKey,
  space,
  onClose,
  onActionOutcome,
  onCreatePublicLinkRequestHandled,
  onMessage,
  onPublicLinkCreated,
  onRefreshObjects,
  onViewChange,
}: StorageSpaceObjectDetailsDrawerProps) {
  const { locale, t } = useI18n();
  const {
    detail,
    detailLoading,
    detailError,
    history,
    historyLoading,
    historyError,
    loadHistory,
    refreshAfterRestore,
  } = useStorageSpaceObjectData({
    accountId,
    historyActive: activeView === "history",
    isDeleted,
    objectKey,
    spaceId: space.id,
  });
  const [downloading, setDownloading] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [restoringVersionId, setRestoringVersionId] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);
  // File-action feedback stays with the drawer: download outcomes appear next
  // to the download action, recoverable failures inside the confirmation, and
  // only the successes that close the drawer reach the hosts.
  const [downloadFeedback, setDownloadFeedback] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null);
  const activeObjectRef = useRef(`${space.id}:${objectKey}`);

  const canManageSharing =
    space.role === "Manager" && space.visibility === "shared" && space.status !== "Archived";
  const resolvedName = detail?.name || lastNonEmptyPathSegment(objectKey, objectKey);
  const resolvedKey = detail?.key || objectKey;
  const {
    busyLinkId,
    closeCreate,
    copyCreatedLink,
    copyLink,
    createBusy,
    createError,
    createLink,
    createMessage,
    createOpen,
    createdLink,
    expiration,
    links,
    linksError,
    linksLoading,
    openCreate,
    revokeLink,
    setExpiration,
  } = useStorageSpaceObjectSharing({
    accountId,
    active: activeView === "sharing",
    canCreate: canCreatePublicLinks,
    canManage: canManageSharing,
    createRequestToken: createPublicLinkRequestToken,
    objectKey,
    objectName: resolvedName,
    onCreateRequestHandled: onCreatePublicLinkRequestHandled,
    onMessage,
    onPublicLinkCreated,
    spaceId: space.id,
  });

  useEffect(() => {
    activeObjectRef.current = `${space.id}:${objectKey}`;
    setDownloading(false);
    setDeleteBusy(false);
    setPendingAction(null);
    setDownloadFeedback(null);
    setConfirmError(null);
    setRestoreNotice(null);
  }, [objectKey, space.id]);

  const loadPreview = useCallback(
    async (signal: AbortSignal, maxBytes: number): Promise<ObjectPreviewLoadResult> => {
      const blob = await downloadPortalStorageSpaceObjectBounded(
        accountId,
        space.id,
        objectKey,
        maxBytes,
        signal,
      );
      return {
        blob,
        contentType: detail?.content_type || blob.type || null,
      };
    },
    [accountId, detail?.content_type, objectKey, space.id],
  );

  const handleDownload = async () => {
    if (downloading || isDeleted) return;
    const activeObject = activeObjectRef.current;
    setDownloading(true);
    setDownloadFeedback(null);
    try {
      const response = await downloadPortalStorageSpaceObject(accountId, space.id, objectKey);
      triggerBlobDownload(response.filename, response.blob);
      // A download finished after the drawer moved to another file must not
      // announce itself on that other file.
      if (activeObjectRef.current !== activeObject) return;
      setDownloadFeedback({
        tone: "success",
        text: t({
          en: `${response.filename} downloaded.`,
          fr: `${response.filename} téléchargé.`,
          de: `${response.filename} heruntergeladen.`,
          zh: `已下载 ${response.filename}。`,
        }),
      });
    } catch (error) {
      console.error(error);
      if (activeObjectRef.current !== activeObject) return;
      setDownloadFeedback({
        tone: "error",
        text: extractApiError(
          error,
          t({
            en: "Unable to download this file.",
            fr: "Impossible de télécharger ce fichier.",
            de: "Diese Datei kann nicht heruntergeladen werden.",
            zh: "无法下载此文件。",
          }),
        ),
      });
    } finally {
      if (activeObjectRef.current === activeObject) setDownloading(false);
    }
  };

  const confirmDelete = async () => {
    if (!canModify || isDeleted || deleteBusy) return;
    const activeObject = activeObjectRef.current;
    setDeleteBusy(true);
    setConfirmError(null);
    try {
      await deletePortalStorageSpaceObject(accountId, space.id, objectKey);
      // The file left the list even when the drawer already moved on.
      onRefreshObjects();
      if (activeObjectRef.current !== activeObject) return;
      setPendingAction(null);
      onActionOutcome?.({
        action: "delete",
        message: t({
          en: `${resolvedName} removed from the file list.`,
          fr: `${resolvedName} retiré de la liste des fichiers.`,
          de: `${resolvedName} wurde aus der Dateiliste entfernt.`,
          zh: `已从文件列表移除 ${resolvedName}。`,
        }),
      });
      onClose();
    } catch (error) {
      console.error(error);
      if (activeObjectRef.current !== activeObject) return;
      // A refused deletion is recoverable: keep the confirmation open and
      // carry the error inside it instead of closing the flow.
      setConfirmError(
        extractApiError(
          error,
          t({
            en: "Unable to delete this file.",
            fr: "Impossible de supprimer ce fichier.",
            de: "Diese Datei kann nicht gelöscht werden.",
            zh: "无法删除此文件。",
          }),
        ),
      );
    } finally {
      setDeleteBusy(false);
    }
  };

  const confirmRestore = async (version: PortalStorageObjectVersion) => {
    if (restoringVersionId) return;
    const activeObject = activeObjectRef.current;
    const closesDrawer = isDeleted;
    setRestoringVersionId(version.version_id);
    setConfirmError(null);
    try {
      await restorePortalStorageSpaceObject(accountId, space.id, objectKey, version.version_id);
      // The restored version is live even when the drawer already moved on.
      onRefreshObjects();
      if (activeObjectRef.current !== activeObject) return;
      setPendingAction(null);
      await refreshAfterRestore();
      const message = t({
        en: "Version restored. It is now the current version.",
        fr: "Version restaurée. Elle est maintenant la version actuelle.",
        de: "Version wiederhergestellt. Sie ist jetzt die aktuelle Version.",
        zh: "版本已恢复，并成为当前版本。",
      });
      if (closesDrawer) {
        // Restoring empties the trash row: announce it at list level.
        onActionOutcome?.({ action: "restore", message });
        onClose();
      } else {
        // The drawer stays open on History: keep the confirmation there.
        setRestoreNotice(message);
      }
    } catch (error) {
      console.error(error);
      if (activeObjectRef.current !== activeObject) return;
      // A refused restoration is recoverable: keep the confirmation open and
      // carry the error inside it instead of closing the flow.
      setConfirmError(
        extractApiError(
          error,
          t({
            en: "Unable to restore this version.",
            fr: "Impossible de restaurer cette version.",
            de: "Diese Version kann nicht wiederhergestellt werden.",
            zh: "无法恢复此版本。",
          }),
        ),
      );
    } finally {
      setRestoringVersionId(null);
    }
  };

  const sharingUnavailableReason = !canManageSharing
    ? space.status === "Archived"
      ? t({
          en: "Public links are unavailable while this space is archived.",
          fr: "Les liens publics sont indisponibles tant que cet espace est archivé.",
          de: "Öffentliche Links sind für archivierte Bereiche nicht verfügbar.",
          zh: "此空间归档期间无法使用公开链接。",
        })
      : space.role !== "Manager"
        ? t({
            en: "Only project managers can manage public links.",
            fr: "Seuls les gestionnaires du projet peuvent gérer les liens publics.",
            de: "Nur Projektmanager können öffentliche Links verwalten.",
            zh: "只有项目管理员可以管理公开链接。",
          })
        : t({
            en: "Public links are available only for shared spaces.",
            fr: "Les liens publics sont disponibles uniquement pour les espaces partagés.",
            de: "Öffentliche Links sind nur für geteilte Bereiche verfügbar.",
            zh: "公开链接仅适用于共享空间。",
          })
    : !canCreatePublicLinks
      ? t({
          en: "Your current access does not allow creating public links.",
          fr: "Votre accès actuel ne permet pas de créer de liens publics.",
          de: "Ihr aktueller Zugriff erlaubt keine öffentlichen Links.",
          zh: "你当前的访问权限不允许创建公开链接。",
        })
      : null;

  const statusNotice = isDeleted ? (
    <PageBanner tone="warning">
      {t({
        en: "This file is in the trash. Review History to restore a version.",
        fr: "Ce fichier est dans la corbeille. Consultez l’historique pour restaurer une version.",
        de: "Diese Datei befindet sich im Papierkorb. Stellen Sie eine Version im Verlauf wieder her.",
        zh: "此文件在回收站中。查看“历史记录”以恢复版本。",
      })}
    </PageBanner>
  ) : detailError ? <PageBanner tone="warning">{detailError}</PageBanner> : null;
  // Download feedback lives next to the download action instead of behind the
  // drawer, where a host banner would be covered by the full-screen layout.
  const downloadNotice = downloadFeedback ? (
    <PageBanner tone={downloadFeedback.tone}>{downloadFeedback.text}</PageBanner>
  ) : null;

  const tabs = useMemo(
    () => [
      { id: "preview", label: t({ en: "Preview", fr: "Aperçu", de: "Vorschau", zh: "预览" }) },
      { id: "history", label: t({ en: "History", fr: "Historique", de: "Verlauf", zh: "历史记录" }) },
      { id: "sharing", label: t({ en: "Sharing", fr: "Partage", de: "Freigabe", zh: "共享" }) },
      { id: "details", label: t({ en: "Details", fr: "Détails", de: "Details", zh: "详情" }) },
    ],
    [t],
  );

  return (
    <>
      <ObjectDetailsDrawer
        navigation={navigation}
        name={resolvedName}
        path={resolvedKey}
        moreLabel={t({ en: "More", fr: "Plus", de: "Mehr", zh: "更多" })}
        primaryAction={
          !isDeleted
            ? {
                label: t({ en: "Download", fr: "Télécharger", de: "Herunterladen", zh: "下载" }),
                loading: downloading,
                onSelect: () => void handleDownload(),
              }
            : undefined
        }
        secondaryActions={
          !isDeleted && canModify
            ? [{
                id: "delete",
                label: t({ en: "Delete", fr: "Supprimer", de: "Löschen", zh: "删除" }),
                tone: "danger",
                onSelect: () => {
                  setConfirmError(null);
                  setPendingAction({ type: "delete" });
                },
              }]
            : []
        }
        activeTab={activeView}
        tabs={tabs}
        tabsAriaLabel={t({
          en: "File detail views",
          fr: "Vues du détail du fichier",
          de: "Dateidetailansichten",
          zh: "文件详情视图",
        })}
        notice={
          statusNotice || downloadNotice ? (
            <div className="space-y-2">
              {statusNotice}
              {downloadNotice}
            </div>
          ) : null
        }
        onClose={onClose}
        onTabChange={(view) => onViewChange(view as StorageSpaceObjectDetailsView)}
      >
        {activeView === "preview" ? (
          detailLoading && !detail ? (
            <div className={cx("py-10 text-center text-sm font-semibold", uiMutedTextClass)}>
              {t({ en: "Loading preview...", fr: "Chargement de l’aperçu...", de: "Vorschau wird geladen...", zh: "正在加载预览…" })}
            </div>
          ) : detail && !isDeleted ? (
            <ObjectPreview
              name={resolvedName}
              sizeBytes={detail.size}
              contentType={detail.content_type}
              initialText={detail.preview_text}
              loadBlob={loadPreview}
              variant="card"
              labels={{
                loading: t({ en: "Loading preview...", fr: "Chargement de l’aperçu...", de: "Vorschau wird geladen...", zh: "正在加载预览…" }),
                unavailable: t({ en: "Preview is unavailable for this file type.", fr: "L’aperçu n’est pas disponible pour ce type de fichier.", de: "Für diesen Dateityp ist keine Vorschau verfügbar.", zh: "此文件类型不支持预览。" }),
                tooLarge: t({ en: "Preview is limited to files of 50 MiB or less. Download the file to open it.", fr: "L’aperçu est limité aux fichiers de 50 Mio maximum. Téléchargez le fichier pour l’ouvrir.", de: "Die Vorschau ist auf Dateien bis 50 MiB begrenzt. Laden Sie die Datei herunter, um sie zu öffnen.", zh: "仅支持预览不超过 50 MiB 的文件。请下载后打开。" }),
                unknownSize: t({ en: "Preview is unavailable because the file size could not be determined.", fr: "L’aperçu est indisponible car la taille du fichier n’a pas pu être déterminée.", de: "Die Vorschau ist nicht verfügbar, da die Dateigröße nicht ermittelt werden konnte.", zh: "无法确定文件大小，因此无法预览。" }),
                truncated: t({ en: "Preview truncated to the first 64 KiB.", fr: "Aperçu limité aux 64 premiers Kio.", de: "Vorschau auf die ersten 64 KiB gekürzt.", zh: "预览仅显示前 64 KiB 内容。" }),
                error: t({ en: "Unable to load preview.", fr: "Impossible de charger l’aperçu.", de: "Vorschau kann nicht geladen werden.", zh: "无法加载预览。" }),
                frameTitle: t({ en: "File preview", fr: "Aperçu du fichier", de: "Dateivorschau", zh: "文件预览" }),
              }}
              formatError={(error) => extractApiError(error, t({ en: "Unable to load preview.", fr: "Impossible de charger l’aperçu.", de: "Vorschau kann nicht geladen werden.", zh: "无法加载预览。" }))}
            />
          ) : (
            <PageBanner tone="info">
              {t({ en: "Preview is unavailable for this file.", fr: "L’aperçu est indisponible pour ce fichier.", de: "Für diese Datei ist keine Vorschau verfügbar.", zh: "此文件无法预览。" })}
            </PageBanner>
          )
        ) : null}

        {activeView === "history" && history?.versioning_status === "Disabled" && !historyLoading ? (
          <PageBanner tone="info">
            {t({
              en: "Version history is disabled for this space, so there are no earlier versions to show.",
              fr: "L’historique des versions est désactivé pour cet espace : aucune version antérieure n’est disponible.",
              de: "Der Versionsverlauf ist für diesen Bereich deaktiviert. Es sind keine früheren Versionen verfügbar.",
              zh: "此空间已禁用版本历史，因此没有可显示的旧版本。",
            })}
          </PageBanner>
        ) : activeView === "history" ? (
          <>
            {restoreNotice ? (
              <PageBanner tone="success" className="mb-3">{restoreNotice}</PageBanner>
            ) : null}
            <PortalObjectHistoryPanel
              history={history}
              loading={historyLoading}
              error={historyError}
              restoringVersionId={restoringVersionId}
              onRetry={() => void loadHistory()}
              onLoadMore={() => void loadHistory({ keyMarker: history?.next_key_marker, versionIdMarker: history?.next_version_id_marker }, true)}
              onRestore={(version) => {
                setConfirmError(null);
                setPendingAction({ type: "restore", version });
              }}
            />
          </>
        ) : null}

        {activeView === "sharing" ? (
          <UiCard
            title={t({ en: "Public links", fr: "Liens publics", de: "Öffentliche Links", zh: "公开链接" })}
            description={t({
              en: "Share this file outside the workspace only when anyone with the link should have access.",
              fr: "Partagez ce fichier hors de l’espace uniquement lorsque toute personne avec le lien peut y accéder.",
              de: "Geben Sie diese Datei außerhalb des Workspace nur frei, wenn alle mit dem Link Zugriff haben dürfen.",
              zh: "仅当允许任何持有链接的人访问时，才将此文件共享到工作区之外。",
            })}
            actions={
              <UiButton
                size="sm"
                variant="secondary"
                disabled={!canCreatePublicLinks}
                onClick={openCreate}
              >
                {t({ en: "Create link", fr: "Créer un lien", de: "Link erstellen", zh: "创建链接" })}
              </UiButton>
            }
          >
            {sharingUnavailableReason ? <PageBanner tone="info">{sharingUnavailableReason}</PageBanner> : null}
            {canManageSharing ? (
              <PortalPublicLinksTable
                links={links}
                status={resolveListTableStatus({ loading: linksLoading, error: linksError, rowCount: links.length })}
                errorMessage={linksError ?? undefined}
                emptyMessage={t({ en: "No public links for this file.", fr: "Aucun lien public pour ce fichier.", de: "Keine öffentlichen Links für diese Datei.", zh: "此文件没有公开链接。" })}
                busyLinkId={busyLinkId}
                fitContainer
                onCopy={(link) => void copyLink(link)}
                onRevoke={(link) => setPendingAction({ type: "revoke", link })}
              />
            ) : null}
          </UiCard>
        ) : null}

        {activeView === "details" ? (
          <UiCard title={t({ en: "General information", fr: "Informations générales", de: "Allgemeine Informationen", zh: "基本信息" })}>
            <DetailsList
              items={[
                {
                  label: t(spaceMessage),
                  value: space.name,
                },
                {
                  label: t({ en: "Size", fr: "Taille", de: "Größe", zh: "大小" }),
                  value: formatBytes(detail?.size ?? null),
                },
                {
                  label: t({
                    en: "Content type",
                    fr: "Type de contenu",
                    de: "Inhaltstyp",
                    zh: "内容类型",
                  }),
                  value: detail?.content_type ?? "-",
                },
                {
                  label: t({
                    en: "Last modified",
                    fr: "Dernière modification",
                    de: "Zuletzt geändert",
                    zh: "最后修改时间",
                  }),
                  value: portalDateTimeLabel(detail?.last_modified, locale),
                },
                {
                  label: t({ en: "Path", fr: "Chemin", de: "Pfad", zh: "路径" }),
                  value: resolvedKey,
                  mono: true,
                },
              ]}
            />
            <details className={cx("mt-4 rounded-md border border-[color:var(--ui-border)] px-3 py-2 text-xs", uiMutedTextClass)}>
              <summary className={cx("cursor-pointer font-bold", uiTitleTextClass)}>{t({ en: "Technical details", fr: "Détails techniques", de: "Technische Details", zh: "技术详情" })}</summary>
              <div className="mt-3">
                <DetailsList
                  items={[
                    {
                      label: t({
                        en: "Storage class",
                        fr: "Classe de stockage",
                        de: "Speicherklasse",
                        zh: "存储类别",
                      }),
                      value: detail?.storage_class ?? "STANDARD",
                    },
                    {
                      label: t({
                        en: "Encryption",
                        fr: "Chiffrement",
                        de: "Verschlüsselung",
                        zh: "加密",
                      }),
                      value: detail?.encryption ?? "-",
                    },
                  ]}
                />
              </div>
            </details>
            {detailLoading ? <p className={cx("mt-4 text-xs font-semibold", uiMutedTextClass)}>{t({ en: "Loading metadata...", fr: "Chargement des métadonnées...", de: "Metadaten werden geladen...", zh: "正在加载元数据…" })}</p> : null}
          </UiCard>
        ) : null}
      </ObjectDetailsDrawer>

      {pendingAction?.type === "delete" ? (
        <ConfirmActionDialog
          title={t({ en: "Delete this file?", fr: "Supprimer ce fichier ?", de: "Diese Datei löschen?", zh: "删除此文件？" })}
          description={t({ en: "The file will be removed from the current list. Its recovery depends on this space's version history settings.", fr: "Le fichier sera retiré de la liste actuelle. Sa récupération dépend des paramètres d’historique de cet espace.", de: "Die Datei wird aus der aktuellen Liste entfernt. Ihre Wiederherstellung hängt von den Verlaufseinstellungen ab.", zh: "文件将从当前列表移除。能否恢复取决于此空间的版本历史设置。" })}
          confirmLabel={t({ en: "Delete file", fr: "Supprimer le fichier", de: "Datei löschen", zh: "删除文件" })}
          cancelLabel={t(cancelMessage)}
          closeLabel={t(closeMessage)}
          loading={deleteBusy}
          error={confirmError}
          details={[
            { label: t({ en: "File", fr: "Fichier", de: "Datei", zh: "文件" }), value: resolvedName },
            { label: t({ en: "Path", fr: "Chemin", de: "Pfad", zh: "路径" }), value: resolvedKey, mono: true },
          ]}
          onCancel={() => {
            setConfirmError(null);
            setPendingAction(null);
          }}
          onConfirm={() => void confirmDelete()}
        />
      ) : null}

      {pendingAction?.type === "restore" ? (
        <ConfirmActionDialog
          title={t({ en: "Restore this version?", fr: "Restaurer cette version ?", de: "Diese Version wiederherstellen?", zh: "恢复此版本？" })}
          description={t({ en: "This version will become the file's new current state.", fr: "Cette version deviendra le nouvel état actuel du fichier.", de: "Diese Version wird zum neuen aktuellen Stand der Datei.", zh: "此版本将成为文件新的当前状态。" })}
          confirmLabel={t({ en: "Restore version", fr: "Restaurer la version", de: "Version wiederherstellen", zh: "恢复版本" })}
          cancelLabel={t(cancelMessage)}
          closeLabel={t(closeMessage)}
          loading={restoringVersionId === pendingAction.version.version_id}
          error={confirmError}
          onCancel={() => {
            setConfirmError(null);
            setPendingAction(null);
          }}
          onConfirm={() => void confirmRestore(pendingAction.version)}
        />
      ) : null}

      {pendingAction?.type === "revoke" ? (
        <PortalPublicLinkRevokeDialog
          link={pendingAction.link}
          loading={busyLinkId === pendingAction.link.id}
          onCancel={() => setPendingAction(null)}
          onConfirm={() => void revokeLink(pendingAction.link).finally(() => setPendingAction(null))}
        />
      ) : null}

      {createOpen ? (
        <PortalPublicLinkCreateDialog
          fileName={resolvedName}
          path={resolvedKey}
          spaceName={space.name}
          expiration={expiration}
          busy={createBusy}
          canCreate={canCreatePublicLinks}
          error={createError}
          message={createMessage}
          createdLink={createdLink}
          onExpirationChange={setExpiration}
          onClose={closeCreate}
          onCreate={createLink}
          onCopy={() => void copyCreatedLink()}
        />
      ) : null}
    </>
  );
}
