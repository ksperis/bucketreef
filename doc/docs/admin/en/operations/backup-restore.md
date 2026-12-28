# Backup and Restore

Use this page to define the minimum backup contract for BucketReef deployments.

## What must be protected

| Data | Why it matters |
|---|---|
| Application database | UI users, account links, app settings, Portal metadata, grants, audit, usage, cost, and operational history. |
| Provider S3 access logs | Required for exhaustive object-level audit; they are not stored in the application database. |
| Credential encryption key | Required to decrypt stored credentials after restore. |
| Runtime secrets | JWT/refresh secrets, scheduler token, SMTP, OIDC/LDAP, and deployment-specific credentials. |
| Deployment values | Helm values, Compose `.env`, ingress, and scheduler configuration. |

## Backup checklist

1. Back up the database on a schedule that matches your recovery point objective.
2. Store the credential encryption key and database backup in coordinated recovery storage.
3. Back up Helm values or Compose environment files without placing secrets in Git.
4. Keep at least one recent backup outside the cluster or host that runs BucketReef.
5. Test restore before user onboarding and before major upgrades.
6. Before an upgrade, follow any migration-specific backup gate documented in
   [Upgrade compatibility](upgrade-compatibility.md).
7. Protect provider access-log buckets or the equivalent centralized log store
   according to the required object-audit retention period.

## Restore checklist

1. Stop schedulers or CronJobs to avoid writes during restore.
2. Restore the database.
3. Restore the same credential encryption key.
4. Restore runtime secrets and deployment values.
5. Start backend and frontend.
6. Run endpoint healthchecks.
7. Validate login, Admin, Manager context selection, Portal Storage Spaces, Browser access, and scheduled jobs.

## Organizations and allocations

The database backup includes allocations, confirmed quotas, pending operations,
and deployment flags. Native quotas, identities, objects and keys remain in RGW
and are recovered independently of the application database. Restoring an older
database does not revert those native changes.

Keep user-facing access and scheduled jobs stopped while checking a restored
database. The backup may have Organizations enabled; use the provider Admin
surface to turn it off before reopening user access. Confirm that the credentials
and canonical RGW endpoints match the installation, then compare the restored
allocations and pending operations with RGW before allowing increases. Use
provider recovery to resolve drift or interrupted operations. If the restored ledger is
missing a resource created after the backup, recover or remove it explicitly
before assigning new capacity; a quota screen cannot account for resources
that are absent from the restore point.

## SQLite note

SQLite is suitable for local and validation environments. For production-like environments, make database persistence, locking behavior, and backup automation explicit before onboarding users.

## PostgreSQL note

When using PostgreSQL, use your platform backup tooling and keep migration execution tied to deployment. Restore tests should include both database data and encrypted credential readability.

## Related pages

- [Production readiness](production-readiness.md)
- [Upgrade compatibility](upgrade-compatibility.md)
- [Configuration](../configuration/index.md)
- [Deploy with Docker Compose](../install/docker-compose.md)
- [Deploy with Helm](../install/helm.md)
- [Operations: security](../security/index.md)
