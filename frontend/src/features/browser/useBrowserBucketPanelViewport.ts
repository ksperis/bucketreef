/* Copyright (c) 2026 Laurent Barbe. Licensed under the Apache License, Version 2.0. */
import { useEffect, useLayoutEffect, useRef } from "react";

const BUCKET_LOAD_MORE_ROOT_MARGIN = "160px";

type UseBrowserBucketPanelViewportOptions = {
  activeBucketName: string;
  canLoadMore: boolean;
  enabled: boolean;
  onLoadMore: () => void;
};

export function useBrowserBucketPanelViewport({
  activeBucketName,
  canLoadMore,
  enabled,
  onLoadMore,
}: UseBrowserBucketPanelViewportOptions) {
  const panelViewportRef = useRef<HTMLDivElement | null>(null);
  const loadMoreSentinelRef = useRef<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    if (!enabled) return;
    const scroller = panelViewportRef.current;
    if (!scroller) return;
    if (typeof scroller.scrollTo === "function") {
      scroller.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    scroller.scrollTop = 0;
  }, [activeBucketName, enabled]);

  useEffect(() => {
    if (!enabled || !canLoadMore) return;
    const root = panelViewportRef.current;
    const sentinel = loadMoreSentinelRef.current;
    if (
      !root ||
      !sentinel ||
      typeof window === "undefined" ||
      !("IntersectionObserver" in window)
    ) {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) onLoadMore();
        });
      },
      { root, rootMargin: BUCKET_LOAD_MORE_ROOT_MARGIN },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [canLoadMore, enabled, onLoadMore]);

  return { loadMoreSentinelRef, panelViewportRef };
}
