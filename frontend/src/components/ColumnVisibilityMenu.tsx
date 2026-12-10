/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useContext, useId, useLayoutEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";
import ColumnVisibilityPicker, { type ColumnVisibilityPickerProps } from "./ColumnVisibilityPicker";
import { ListActionButton } from "./list/ListControls";
import { ListOptionsContext } from "./list/ListOptionsContext";
import AnchoredPortalMenu from "./ui/AnchoredPortalMenu";
import { cx, uiMenuClass } from "./ui/styles";
import { useDismissibleLayer } from "./ui/useDismissibleLayer";
import "./columnVisibilityMenu.css";

export default function ColumnVisibilityMenu<Id extends string>(props: Omit<ColumnVisibilityPickerProps<Id>, "onClose">) {
  const { t } = useI18n();
  const closeListOptions = useContext(ListOptionsContext);
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const closeAndRestoreFocus = () => {
    setOpen(false);
    anchorRef.current?.focus({ preventScroll: true });
  };

  useDismissibleLayer({
    open,
    insideRefs: [anchorRef, panelRef],
    dismissOnFocusOutside: true,
    preventEscapeDefault: true,
    onDismiss: (reason) => {
      if (reason === "escape") closeAndRestoreFocus();
      else setOpen(false);
    },
  });

  useLayoutEffect(() => {
    if (!open) return;
    const firstControl = panelRef.current?.querySelector<HTMLElement>('input:not(:disabled)')
      ?? panelRef.current?.querySelector<HTMLElement>('button:not(:disabled)');
    (firstControl ?? panelRef.current)?.focus({ preventScroll: true });
  }, [open]);

  if (closeListOptions) return <ColumnVisibilityPicker {...props} />;

  return (
    <>
      <ListActionButton
        ref={anchorRef}
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls={open ? panelId : undefined}
      >
        {t({ en: "Columns", fr: "Colonnes", de: "Spalten", zh: "列" })}
      </ListActionButton>
      <AnchoredPortalMenu open={open} anchorRef={anchorRef} placement="bottom-end" minWidth={0}>
        <div
          ref={panelRef}
          id={panelId}
          role="dialog"
          aria-label={props.title ?? t({ en: "Visible columns", fr: "Colonnes visibles", de: "Sichtbare Spalten", zh: "可见列" })}
          tabIndex={-1}
          className={cx(uiMenuClass, "ui-column-menu")}
        >
          <ColumnVisibilityPicker {...props} onClose={closeAndRestoreFocus} />
        </div>
      </AnchoredPortalMenu>
    </>
  );
}
