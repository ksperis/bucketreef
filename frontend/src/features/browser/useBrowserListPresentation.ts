/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useMemo } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { BrowserObject } from "../../api/browserContracts";
import {
  buildBrowserItems,
  buildSearchableStorageClasses,
} from "./browserObjectTableModel";
import type { BrowserSearchScope } from "./browserSearchHelpers";
import { normalizePrefix } from "./browserUtils";

export type UseBrowserListPresentationOptions = {
  deletedObjects: BrowserObject[];
  deletedPrefixes: string[];
  objects: BrowserObject[];
  prefix: string;
  prefixes: string[];
  searchScope: BrowserSearchScope;
  setStorageFilter: Dispatch<SetStateAction<string>>;
  showFolderItems: boolean;
  storageFilter: string;
};

export function useBrowserListPresentation({
  deletedObjects,
  deletedPrefixes,
  objects,
  prefix,
  prefixes,
  searchScope,
  setStorageFilter,
  showFolderItems,
  storageFilter,
}: UseBrowserListPresentationOptions) {
  const normalizedPrefix = useMemo(() => normalizePrefix(prefix), [prefix]);
  const displayPrefixForItems = useMemo(() => {
    if (searchScope !== "bucket") {
      return normalizedPrefix;
    }
    return "";
  }, [normalizedPrefix, searchScope]);
  const items = useMemo(
    () =>
      buildBrowserItems(
        prefixes,
        deletedPrefixes,
        objects,
        deletedObjects,
        displayPrefixForItems,
      ),
    [
      deletedObjects,
      deletedPrefixes,
      displayPrefixForItems,
      objects,
      prefixes,
    ],
  );
  const listItems = useMemo(
    () =>
      showFolderItems
        ? items
        : items.filter((item) => item.type !== "folder"),
    [items, showFolderItems],
  );
  const searchableStorageClasses = useMemo(
    () => buildSearchableStorageClasses(items),
    [items],
  );

  useEffect(() => {
    if (
      storageFilter !== "all" &&
      !searchableStorageClasses.includes(storageFilter)
    ) {
      setStorageFilter("all");
    }
  }, [searchableStorageClasses, setStorageFilter, storageFilter]);

  return {
    items,
    listItems,
    normalizedPrefix,
    searchableStorageClasses,
  };
}