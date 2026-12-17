/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { CephAdminRgwQuotaConfig } from "../../api/cephAdminRgwTypes";
import UsageTile from "../../components/UsageTile";
import { formatBytes, formatNumber } from "../../utils/format";
import { useCephAdminI18n } from "./cephAdminI18n";

type Props = {
  bucketCount?: number | null;
  maxBuckets?: number | null;
  usedBytes?: number | null;
  quota?: CephAdminRgwQuotaConfig | null;
  accountUsage?: boolean;
  limitsLoading?: boolean;
  loading: boolean;
};

export default function CephAdminOverviewUsage({
  bucketCount, maxBuckets, usedBytes, quota, accountUsage, limitsLoading = false, loading,
}: Props) {
  const { locale, text } = useCephAdminI18n();
  const bucketLimit = maxBuckets == null ? text("Bucket limit unavailable")
    : maxBuckets < 0 ? text("Bucket creation disabled")
    : text("Unlimited");
  const storageLimit = quota?.enabled === false ? text("Quota disabled")
    : quota?.enabled === true ? text("Unlimited")
    : text("Storage quota unavailable");
  const storageBytes = quota?.enabled === false ? null : quota?.max_size_bytes;
  const storageQuotaLines = storageBytes === 0 ? [{ label: text("Quota"), value: 0 }] : undefined;

  return (
    <div className="space-y-2">
      {accountUsage && <p className="ui-caption-token-muted">{text("Account usage")}</p>}
      <div className="grid gap-3 md:grid-cols-2">
        <UsageTile
          label={text("Buckets")}
          used={bucketCount}
          quota={maxBuckets}
          formatter={(value) => formatNumber(value, locale)}
          loading={loading}
          unitHint={text("buckets")}
          emptyHint={limitsLoading ? text("Loading...") : bucketLimit}
        />
        <UsageTile
          label={text("Storage quota")}
          used={usedBytes}
          quota={storageBytes}
          quotaLines={storageQuotaLines}
          formatter={(value) => formatBytes(value, locale)}
          loading={loading}
          emptyHint={limitsLoading ? text("Loading...") : storageLimit}
        />
      </div>
      {!loading && (bucketCount == null || usedBytes == null) && (
        <p className="ui-caption-token-muted">{text("Usage data unavailable")}</p>
      )}
    </div>
  );
}
