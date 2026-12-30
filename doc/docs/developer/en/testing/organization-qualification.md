# Qualify delegated storage administration

Use the isolated [authenticated UI harness](authenticated-ui-ai-agents.md) and
a disposable Ceph RGW lab. Never point the native tests at a shared or production
endpoint. The public static demo omits organization administration; the
authenticated harness and fixtures below exercise the pilot instead.

## Repeatable pilot scenario

The deterministic fixture in `backend/tests/test_delegated_organizations.py`
contains Research, a second organization and an ungranted organization. Research
starts with 200 bytes of allocation capacity, 100 bytes assigned to an Account
and 70 to a standalone User. The global delegate can switch between two
organizations. The ordinary member can use only the workspace granted to them.
The fixture exercises insufficient capacity, concurrent admission via the
shared ledger tests, revocation during remote preflight, scoped reporting, quota
alert routing and audit provenance. The ledger suite also checks that attachment
waits for identity mutations in both standalone zones and multisite realms.
The allocation read test checks that loading several allocations takes the same
number of queries as loading one, with the same quota totals and endpoint scope.
The member grant test verifies direct and inherited RGW grants, excludes links
outside the organization or allocation endpoint, and checks that this view
does not query the quota or operation data.

Run the API, migration, ledger and runtime checks from `backend/`:

```sh
.venv/bin/python -m pytest \
  tests/test_alembic_schema_current.py tests/test_database_initialization.py \
  tests/test_organization_access.py \
  tests/test_admin_organizations.py tests/test_delegated_organizations.py \
  tests/test_storage_allocation.py tests/test_runtime_surface_gating.py
```

Set `POSTGRES_TEST_DATABASE_URL` to a disposable PostgreSQL 16 database already
upgraded to `head` to enable the PostgreSQL reservation race in
`test_storage_allocation.py`. Also run `.venv/bin/python -m pytest tests_postgresql`
with that setting. For an upgrade and restore exercise, use the existing
[backup contract](/admin/en/operations/backup-restore/) and verify that the
restored DB and original key ring preserve grants, allocated quotas and any
pending reservation, without changing RGW.

From `frontend/`, run `npm run check` and `npm run ui:agent:check`.
The authenticated Admin suite creates an organization, then separately
switches a user between two delegated organizations, creates a group, checks
the report and audit, and rejects an ungranted deep link.

Run `npm run test:invitations:e2e` to qualify invitation delivery and sign-in
without an RGW lab. See [the Mailpit harness](authenticated-ui-ai-agents.md#qualify-email-invitations-with-mailpit).

## Native scenarios

Provision a single-zone RGW lab with a loopback listener. Configure a test
Admin Ops identity with Account, User, Bucket and zone permissions. The lab
identity keeps `zone=read` only so the suite can seed the endpoint's declared
zone ID; production Admin Ops does not need it because the allocation scope
follows the topology the provider declares. Enable
the native S3, IAM and notifications APIs for the Account deletion scenario.
The tests read the `keys` array from the JSON returned by `radosgw-admin`:

```sh
umask 077
radosgw-admin user create --uid=bkr-allocation-test \
  --display-name='BucketReef allocation qualification' \
  --caps='accounts=*;users=*;buckets=*;zone=read;info=read;metadata=read' \
  > lab-admin.json
```

In the lab's RGW config, set `rgw enable apis = s3, admin, sts, iam, notifications`
and restart the lab gateway before running the native scenarios. Keep the
credential file outside the repository.

```sh
export BUCKETREEF_ALLOCATION_TEST_RGW_URL=http://127.0.0.1:7480
export BUCKETREEF_ALLOCATION_TEST_RGW_ADMIN_JSON=/path/to/lab-admin.json
.venv/bin/python -m pytest tests/test_storage_allocation_live.py -k 'not squid'
```

On Umbrella 21.2.0 the suite provisions an Account and a User, checks RGW quota
enforcement, refuses deletion with owned buckets or topics, and verifies both
native deletion and capacity release. It also checks a quota reduction below
usage, exact 40 TiB read-back, kept object limits, lost replies and verified
external remediation of a partial provisioning. A User reported as attached
to an Account cannot be deleted through a standalone allocation. The delegated
scenarios confirm that end members gain only their explicitly assigned native
contexts.

To qualify the supported subset on Squid 19.2.3:

```sh
export BUCKETREEF_ALLOCATION_TEST_RGW_RELEASE=squid
.venv/bin/python -m pytest tests/test_storage_allocation_live.py \
  -k 's3_user or attach or partial or squid'
```

Squid must pass the standalone User flows and reject Account quota provisioning
before a native mutation. Account quotas remain unqualified for Tentacle and
RHCS. See the [provider guide](/admin/en/platform/organizations/) for topology
and pilot restrictions.
