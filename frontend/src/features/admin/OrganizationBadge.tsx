/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { ListBadge } from "../../components/list/ListControls";
import { cx } from "../../components/ui/styles";
import { useAdminI18n } from "./adminI18n";

// Same pictogram as the group "building" avatar preset.
const BUILDING_ICON_PATH =
  "M3 21h18 M6 21V5l6-3 6 3v16 M9 9h.01 M9 13h.01 M9 17h.01 M15 9h.01 M15 13h.01 M15 17h.01";

type Props = {
  /** Organization display name; the badge is only rendered when it is non-empty. */
  name?: string | null;
  className?: string;
};

/**
 * Compact, non-interactive marker shown in listing identity columns for
 * principals attached to an organization. Global principals render nothing,
 * keeping unfiltered tables visually unchanged.
 */
export default function OrganizationBadge({ name, className }: Props) {
  const { text } = useAdminI18n();
  const displayName = name?.trim();
  if (!displayName) return null;
  const label = text("Organization: {name}", { name: displayName });
  return (
    <ListBadge
      tone="neutral"
      className={cx("max-w-[12rem] min-w-0 shrink", className)}
      title={label}
      aria-label={label}
    >
      <svg
        viewBox="0 0 24 24"
        aria-hidden="true"
        className="h-3 w-3 shrink-0 fill-none stroke-current"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d={BUILDING_ICON_PATH} />
      </svg>
      <span className="min-w-0 truncate">{displayName}</span>
    </ListBadge>
  );
}