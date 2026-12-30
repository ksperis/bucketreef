# Backends: Compatibility Matrix

BucketReef targets S3-compatible backends, with deeper integration for Ceph RGW and a dedicated AWS preset.

| Capability | S3 API | IAM API | Admin API | Notes |
|---|---:|---:|---:|---|
| Bucket/object browsing | Yes | N/A | N/A | Baseline browser capability |
| Bucket versioning | Yes | N/A | N/A | Backend-specific edge cases may differ |
| Object lock | Yes | N/A | N/A | Requires backend support |
| Lifecycle | Yes | N/A | N/A | Behavior can vary across providers |
| Public access block | Partial | N/A | N/A | Some S3-compatible backends, including StorageGRID endpoints, may return not implemented |
| IAM users/roles/policies | N/A | Yes | N/A | Not universal among S3-compatible products |
| Accounts model | N/A | Yes | Yes | Strongly aligned with Ceph RGW modern accounts |
| Usage and quota history | N/A | N/A | Partial | Requires backend metrics/usage support and scheduled collection |
| Bucket notifications / topics | Partial | N/A | Partial | RGW SNS and S3 notification behavior differ by backend |
| Admin key rotation | N/A | N/A | Partial | Only for supported managed credential flows |

## AWS preset

The AWS storage endpoint type preconfigures regional endpoints from the selected region. With the default `us-east-1` region, it uses:

- S3 endpoint: `https://s3.us-east-1.amazonaws.com`
- STS endpoint: `https://sts.us-east-1.amazonaws.com`
- IAM endpoint: `https://iam.amazonaws.com`
- Default region: `us-east-1`

For AWS commercial regions, IAM remains the official global commercial endpoint and IAM requests are signed with `us-east-1`, even when S3 and STS use the selected region. In the admin UI, the AWS preset exposes the region as the editable choice and derives S3, STS, and IAM endpoints automatically. Use the **Other** provider type for custom endpoints or proxies.

AWS endpoints keep Ceph-only capabilities disabled: Admin Ops, account API, usage logs, RGW metrics, and RGW SNS topics.

## Qualified Ceph releases

BucketReef qualifies each Ceph release of its compatibility matrix against
standalone, self-bootstrapped RGW topologies — a two-zone multisite pair with
metadata and data replication, plus a single-zone deployment — on protected
integration pipelines. The suite probes RGW capabilities at runtime; a
scenario a release cannot provide is skipped and documented rather than
failed. The matrix and the observed baseline per release live in
`ops/ci/ceph-compat.yml`; see [Backends: Ceph RGW](ceph-rgw.md) for the
requalification guidance.

## Related pages

- [Backends: Ceph RGW](ceph-rgw.md)
- [Backends: Other S3 implementations](other-s3.md)
- [Feature availability](../../help/feature-availability.md)
