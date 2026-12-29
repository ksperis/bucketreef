/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useSyncExternalStore } from "react";

type UnsavedViewSummary = {
  dirty: boolean;
  blocked: boolean;
};

const registeredGuards = new Set<{ dirty: boolean; blocked: boolean }>();
const listeners = new Set<() => void>();
let summary: UnsavedViewSummary = { dirty: false, blocked: false };

function refreshSummary() {
  let dirty = false;
  let blocked = false;
  registeredGuards.forEach((guard) => {
    if (!guard.dirty) return;
    dirty = true;
    if (guard.blocked) blocked = true;
  });
  if (dirty === summary.dirty && blocked === summary.blocked) return;
  summary = { dirty, blocked };
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSummary() {
  return summary;
}

/**
 * Registers an editor, dialog, or settings draft that would lose unsaved
 * changes when the shell resets the current page view. `blocked` marks guards
 * whose discard must stay impossible while an operation is running.
 */
export function useUnsavedViewGuard(dirty: boolean, blocked: boolean): void {
  useEffect(() => {
    if (!dirty) return undefined;
    const guard = { dirty, blocked };
    registeredGuards.add(guard);
    refreshSummary();
    return () => {
      registeredGuards.delete(guard);
      refreshSummary();
    };
  }, [blocked, dirty]);
}

/**
 * Aggregated unsaved-draft state of the guards mounted in the current view.
 */
export function useUnsavedViews(): UnsavedViewSummary {
  return useSyncExternalStore(subscribe, getSummary, getSummary);
}