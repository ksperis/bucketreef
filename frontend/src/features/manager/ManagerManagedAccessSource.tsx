/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
export default function ManagerManagedAccessSource({ source, owner }: {
  source?: string | null;
  owner?: string | null;
}) {
  if (source !== "private_access" && source !== "portal" && source !== "private_connection") return null;
  return (
    <span className="ui-caption block min-w-0 [overflow-wrap:anywhere] font-sans text-slate-600 dark:text-slate-300">
      {source === "portal" ? "Portal" : source === "private_connection" ? "Private S3 Connection" : "Browser"}{owner ? ` · ${owner}` : ""}
    </span>
  );
}
