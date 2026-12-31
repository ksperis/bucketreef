/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ComponentProps, Ref } from "react";
import BrowserContextMenu from "./BrowserContextMenu";
import BrowserFoldersPanel from "./BrowserFoldersPanel";
import BrowserMobileSelectionActions from "./BrowserMobileSelectionActions";
import BrowserNoticesPanel from "./BrowserNoticesPanel";
import BrowserObjectDetailsSurface from "./BrowserObjectDetailsSurface";
import BrowserObjectExplorer from "./BrowserObjectExplorer";
import BrowserOperationsSurface from "./BrowserOperationsSurface";
import BrowserPageDialogs from "./BrowserPageDialogs";
import BrowserToolbar from "./BrowserToolbar";

const browserShellClasses =
  "flex min-h-0 flex-1 flex-col overflow-hidden";

/**
 * Pure visual composition of the Browser page. Every region receives its
 * props already assembled by the page; this component owns the shell
 * structure and renders the regions without driving effects.
 */
type BrowserPageViewProps = {
  headingLabel: string;
  isEmbeddedBrowserPath: boolean;
  isMobileViewport: boolean;
  layoutContainerRef: Ref<HTMLDivElement>;
  layoutTemplateColumns: string;
  toolbar: ComponentProps<typeof BrowserToolbar>;
  notices: ComponentProps<typeof BrowserNoticesPanel>;
  folders: { visible: boolean } & ComponentProps<typeof BrowserFoldersPanel>;
  explorer: ComponentProps<typeof BrowserObjectExplorer>;
  mobileSelection: ComponentProps<typeof BrowserMobileSelectionActions> | null;
  contextMenu: ComponentProps<typeof BrowserContextMenu>;
  details: ComponentProps<typeof BrowserObjectDetailsSurface>;
  dialogs: ComponentProps<typeof BrowserPageDialogs>;
  operations: ComponentProps<typeof BrowserOperationsSurface>;
};

export default function BrowserPageView({
  headingLabel,
  isEmbeddedBrowserPath,
  isMobileViewport,
  layoutContainerRef,
  layoutTemplateColumns,
  toolbar,
  notices,
  folders,
  explorer,
  mobileSelection,
  contextMenu,
  details,
  dialogs,
  operations,
}: BrowserPageViewProps) {
  const { visible: foldersVisible, ...foldersPanelProps } = folders;
  const chromeShellClasses = isMobileViewport
    ? "relative z-20 shrink-0 pb-1.5"
    : "relative z-20 shrink-0 pb-2";
  const contentShellClasses = isMobileViewport
    ? "relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden"
    : "relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden pb-3";

  return (
    <div
      className={
        isMobileViewport
          ? "flex h-full min-h-0 flex-1 flex-col gap-2 overflow-hidden"
          : "flex h-full min-h-0 flex-1 flex-col gap-3 overflow-hidden"
      }
    >
      {isEmbeddedBrowserPath ? (
        <h2 className="sr-only">{headingLabel}</h2>
      ) : (
        <h1 className="sr-only">{headingLabel}</h1>
      )}
      <div className="flex min-h-0 flex-1 gap-3 overflow-hidden">
        <div className={browserShellClasses}>
          <div className={chromeShellClasses}>
            <BrowserToolbar {...toolbar} />
          </div>

          <BrowserNoticesPanel {...notices} />

          <div className={contentShellClasses}>
            <div
              ref={layoutContainerRef}
              data-testid="browser-layout"
              className="relative grid min-h-0 flex-1 grid-rows-1 gap-3"
              style={{ gridTemplateColumns: layoutTemplateColumns }}
            >
              {foldersVisible ? (
                <BrowserFoldersPanel {...foldersPanelProps} />
              ) : null}
              <div className="flex min-h-0 h-full min-w-0 flex-1 flex-col gap-3">
                <BrowserObjectExplorer {...explorer} />
              </div>
            </div>
          </div>
        </div>
      </div>
      {mobileSelection ? <BrowserMobileSelectionActions {...mobileSelection} /> : null}
      <BrowserContextMenu {...contextMenu} />
      <BrowserObjectDetailsSurface {...details} />
      <BrowserPageDialogs {...dialogs} />
      <BrowserOperationsSurface {...operations} />
    </div>
  );
}