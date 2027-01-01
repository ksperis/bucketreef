/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";

type WorkspacePageValue = {
  /** Localized display name of the current workspace. */
  title?: string;
  /** Incremented each time the shell navigation reaches another page. */
  arrival: number;
};

const WorkspacePageContext = createContext<WorkspacePageValue>({ arrival: 0 });

export function WorkspacePageProvider({
  value,
  children,
}: {
  value: WorkspacePageValue;
  children: ReactNode;
}) {
  return <WorkspacePageContext.Provider value={value}>{children}</WorkspacePageContext.Provider>;
}

export function useWorkspaceTitle(): string | undefined {
  return useContext(WorkspacePageContext).title;
}

export function useWorkspaceArrival(): number {
  return useContext(WorkspacePageContext).arrival;
}

/**
 * Counts the shell arrivals on another pathname: the first pathname a shell
 * instance mounts with never counts, so an initial load or a same-path view
 * reset never moves the keyboard, while each navigation to another page does.
 */
export function useArrivalSignal(pathname: string): number {
  const mountedPathname = useRef(pathname);
  const [arrival, setArrival] = useState(0);

  useEffect(() => {
    if (mountedPathname.current === pathname) return;
    mountedPathname.current = pathname;
    setArrival((current) => current + 1);
  }, [pathname]);

  return arrival;
}

/** Composes the document title from the available identifiers. */
export function composeDocumentTitle(...parts: Array<string | undefined | null>): string {
  return parts.filter(Boolean).join(" · ");
}

// The pathname whose page header last claimed the document title. Surfaces
// without a page header fall back to the workspace name in the shell Layout.
let titledPathname: string | null = null;

export function markDocumentTitlePage(pathname: string): void {
  titledPathname = pathname;
}

export function hasDocumentTitlePage(pathname: string): boolean {
  return titledPathname === pathname;
}