/* Copyright (c) 2026 Laurent Barbe. Licensed under the Apache License, Version 2.0. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  deleteBrowserFavorite,
  listBrowserFavorites,
  saveBrowserFavorite,
  type BrowserFavorite,
  type BrowserFavoriteInput,
} from "../../api/browserFavorites";
import { searchBrowserBuckets } from "../../api/browserBuckets";
import { listBrowserObjects } from "../../api/browserObjects";
import type { BrowserWorkspaceSurface } from "../../api/browserWorkspace";
import { extractApiError } from "../../utils/apiError";
import { useBrowserI18n } from "./browserI18n";

const favoriteLocationKey = (favorite: BrowserFavoriteInput) =>
  [favorite.context, favorite.bucket, favorite.prefix].join("\u0000");

const sameFavoriteLocation = (left: BrowserFavoriteInput, right: BrowserFavoriteInput) =>
  favoriteLocationKey(left) === favoriteLocationKey(right);

export function browserFavoriteDefaultName({
  bucketName,
  bucketLabel,
  prefix,
}: {
  bucketName: string;
  bucketLabel?: string;
  prefix: string;
}) {
  const pathSegments = prefix.split("/").filter(Boolean);
  return pathSegments.at(-1) ?? (bucketLabel?.trim() || bucketName);
}

type UseBrowserFavoritesOptions = {
  accountUser: boolean;
  availableContexts: string[];
  contextWorkspaceSurfaces?: Readonly<Record<string, BrowserWorkspaceSurface>>;
  current: BrowserFavoriteInput;
  enabled: boolean;
  lockedBucket?: string;
  onApply: (favorite: BrowserFavorite) => void;
  onStatus?: (message: string) => void;
  onWarning?: (message: string) => void;
};

export function useBrowserFavorites({
  accountUser,
  availableContexts,
  contextWorkspaceSurfaces,
  current,
  enabled,
  lockedBucket,
  onApply,
  onStatus,
  onWarning,
}: UseBrowserFavoritesOptions) {
  const { text } = useBrowserI18n();
  const active = useRef(true);
  const scope = useRef(current.context);
  scope.current = current.context;

  const [favorites, setFavorites] = useState<BrowserFavorite[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [mutationBusy, setMutationBusy] = useState(false);
  const [applyingId, setApplyingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState<Record<string, string>>({});

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  const reload = useCallback(async () => {
    if (!enabled || !accountUser) {
      if (active.current) {
        setFavorites([]);
        setLoaded(false);
        setError("");
      }
      return;
    }
    try {
      const next = await listBrowserFavorites();
      if (!active.current) return;
      setFavorites(next);
      setError("");
    } catch (reason) {
      if (!active.current) return;
      setError(extractApiError(reason, "Unable to sync favorites."));
    } finally {
      if (active.current) setLoaded(true);
    }
  }, [accountUser, enabled]);

  useEffect(() => {
    if (!enabled || !accountUser) return;
    void reload();
    const refresh = () => {
      void reload();
    };
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [accountUser, enabled, reload]);

  const uniqueFavorites = useMemo(() => {
    const seen = new Set<string>();
    return favorites.filter((favorite) => {
      const key = favoriteLocationKey(favorite);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [favorites]);

  const currentMatches = useMemo(
    () => favorites.filter((favorite) => sameFavoriteLocation(favorite, current)),
    [current, favorites],
  );

  const runMutation = useCallback(
    async (work: () => Promise<unknown>, successMessage: string) => {
      setMutationBusy(true);
      setError("");
      try {
        await work();
        await reload();
        onStatus?.(successMessage);
      } catch (reason) {
        const message = extractApiError(
          reason,
          text("Unable to save favorite. Refresh and try again."),
        );
        await reload();
        if (active.current) setError(message);
        onWarning?.(message);
      } finally {
        if (active.current) setMutationBusy(false);
      }
    },
    [onStatus, onWarning, reload, text],
  );

  const toggleCurrent = useCallback(async () => {
    if (!enabled || !accountUser || !current.bucket || !current.context || mutationBusy) return;
    const matches = favorites.filter((favorite) => sameFavoriteLocation(favorite, current));
    if (matches.length > 0) {
      await runMutation(
        () => Promise.all(matches.map((favorite) => deleteBrowserFavorite(favorite))),
        text("Removed from favorites."),
      );
      return;
    }
    await runMutation(() => saveBrowserFavorite(current), text("Added to favorites."));
  }, [accountUser, current, enabled, favorites, mutationBusy, runMutation, text]);

  const removeLocation = useCallback(
    async (favorite: BrowserFavorite) => {
      if (mutationBusy) return;
      const matches = favorites.filter((candidate) => sameFavoriteLocation(candidate, favorite));
      await runMutation(
        () => Promise.all(matches.map((candidate) => deleteBrowserFavorite(candidate))),
        text("Removed from favorites."),
      );
    },
    [favorites, mutationBusy, runMutation, text],
  );

  const apply = useCallback(
    async (favorite: BrowserFavorite) => {
      if (favorite.context !== current.context && !availableContexts.includes(favorite.context)) {
        setUnavailable((previous) => ({
          ...previous,
          [favorite.id]: text("The context associated with this favorite is no longer available."),
        }));
        return false;
      }
      if (lockedBucket && favorite.bucket !== lockedBucket) {
        setUnavailable((previous) => ({
          ...previous,
          [favorite.id]: text("Open this saved Storage Space to open this favorite."),
        }));
        return false;
      }
      setApplyingId(favorite.id);
      try {
        const workspaceSurface = contextWorkspaceSurfaces?.[favorite.context] ?? "browser";
        const result = await searchBrowserBuckets(favorite.context, {
          workspaceSurface,
          exact: true,
          search: favorite.bucket,
          pageSize: 1,
        });
        if (!result.items.some((item) => item.name === favorite.bucket)) {
          throw new Error(text("Saved location is unavailable. Its identity has been kept."));
        }
        await listBrowserObjects(favorite.context, favorite.bucket, {
          workspaceSurface,
          prefix: favorite.prefix,
          maxKeys: 1,
        });
        if (!active.current || scope.current !== current.context) return false;
        setUnavailable((previous) => {
          const next = { ...previous };
          delete next[favorite.id];
          return next;
        });
        onApply(favorite);
        return true;
      } catch (reason) {
        if (!active.current) return false;
        setUnavailable((previous) => ({
          ...previous,
          [favorite.id]: extractApiError(reason, text("Saved location is unavailable.")),
        }));
        return false;
      } finally {
        if (active.current) setApplyingId(null);
      }
    },
    [availableContexts, contextWorkspaceSurfaces, current.context, lockedBucket, onApply, text],
  );

  return {
    apply,
    busy: mutationBusy || applyingId !== null,
    canToggleCurrent:
      enabled &&
      accountUser &&
      loaded &&
      !error &&
      Boolean(current.bucket && current.context),
    error: text(error),
    favorites: uniqueFavorites,
    isCurrentFavorite: currentMatches.length > 0,
    loaded,
    removeLocation,
    toggleCurrent,
    unavailable,
  };
}
