/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useState } from "react";
import Modal from "../../components/Modal";
import { ListActionButton } from "../../components/list/ListControls";
import type { BrowserActionId, BrowserActionState } from "./browserActions";
import { DownloadIcon, MoreIcon, OpenIcon } from "./browserIcons";
import { useBrowserI18n } from "./browserI18n";

type BrowserMobileSelectionActionsProps = {
  actions: BrowserActionState[];
  canDownload: boolean;
  canOpen: boolean;
  onDownload: () => void;
  onOpen: () => void;
  onRunAction: (actionId: BrowserActionId) => void;
  summary: string;
};

export default function BrowserMobileSelectionActions({
  actions,
  canDownload,
  canOpen,
  onDownload,
  onOpen,
  onRunAction,
  summary,
}: BrowserMobileSelectionActionsProps) {
  const { text } = useBrowserI18n();
  const [sheetOpen, setSheetOpen] = useState(false);

  return (
    <>
      <div
        role="toolbar"
        aria-label={text("Selected object actions")}
        className="browser-mobile-selection-bar"
      >
        <ListActionButton
          type="button"
          touchTarget
          className="justify-center"
          onClick={onOpen}
          disabled={!canOpen}
        >
          <OpenIcon className="h-4 w-4" />
          {text("Open")}
        </ListActionButton>
        <ListActionButton
          type="button"
          variant="primary"
          touchTarget
          className="justify-center"
          onClick={onDownload}
          disabled={!canDownload}
        >
          <DownloadIcon className="h-4 w-4" />
          {text("Download")}
        </ListActionButton>
        <ListActionButton
          type="button"
          touchTarget
          className="justify-center"
          onClick={() => setSheetOpen(true)}
          aria-haspopup="dialog"
          aria-expanded={sheetOpen}
        >
          <MoreIcon className="h-4 w-4" />
          {text("More")}
        </ListActionButton>
      </div>

      {sheetOpen && (
        <Modal
          title={summary}
          titleAs="h2"
          variant="bottom-sheet"
          onClose={() => setSheetOpen(false)}
          closeAriaLabel={text("Close actions")}
        >
          <p className="mb-3 ui-caption text-[var(--ui-text-muted)]">
            {text("Available actions for the current selection")}</p>
          <div className="grid gap-2">
            {actions
              .filter(
                (action) =>
                  action.id !== "open" && action.id !== "download",
              )
              .map((action) => (
                <ListActionButton
                  key={action.id}
                  type="button"
                  aria-label={text(action.label)}
                  variant={action.id === "delete" ? "danger" : "secondary"}
                  touchTarget
                  className="w-full justify-start"
                  disabled={!action.enabled}
                  title={action.disabledReason ? text(action.disabledReason) : undefined}
                  onClick={() => {
                    onRunAction(action.id);
                    setSheetOpen(false);
                  }}
                >
                  <span className="min-w-0 flex-1 text-left">
                    {text(action.label)}
                  </span>
                  {!action.enabled && action.disabledReason && (
                    <span className="ml-3 max-w-[55%] text-right ui-caption font-normal text-[var(--ui-text-muted)]">
                      {text(action.disabledReason)}
                    </span>
                  )}
                </ListActionButton>
              ))}
          </div>
        </Modal>
      )}
    </>
  );
}
