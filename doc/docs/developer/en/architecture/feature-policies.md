# Feature policy configuration

`AppSettings.manager.feature_policies` and `AppSettings.portal.feature_policies`
store typed `disabled`, `targeted` and `default_on` policies. These replace the
feature-specific General/Portal booleans; workspace switches and creation defaults
keep their existing contracts. `resolve_feature_policy` resolves only configuration,
never storage authorization. Existing access, capability and execution services
remain authoritative and use the same resolution for catalogues and operations.

Account, RGW User and shared S3 connection feature overrides live in the
`feature_overrides` JSON column of each resource, keyed by feature name. A
missing key inherits the platform policy; `true`/`false` are explicit choices.
Update payloads merge per key: absent keys are unchanged, `null` entries
restore inheritance, booleans are explicit choices. The `ResourceFeature`
registry in `app/services/feature_policy_service.py` is the single mapping
between feature keys, policy groups, resource kinds and policy attributes.
The bundled frontend mirrors the per-resource key sets in
`src/api/featureOverrides.ts` and derives its form drafts and native payloads
from the same definitions; backend tests check the mirror against the API key
literals and the policy-group split, and the demo request handlers reject keys
outside a resource type with the same semantics.
Portal retains its single Account JSON override and delegation model.
New activations under a platform prohibition are rejected; unchanged historical
activations can be retained while their effective value stays disabled.

`EffectiveAccessService` adds platform Tool/provisioning grants for eligible UI
roles in `default_on` mode. Direct and Group grants still add together. A false
direct field is not a denial. Effective access auditing includes `platform`
alongside `direct` and `group` sources.

The authenticated `/settings/general` API exposes the canonical project policies
plus `manager_feature_policies`; it does not duplicate them as derived availability
booleans and it is not the persisted General configuration. Manager context and
Portal settings expose effective values, source and refusal metadata for the
selected resource.

Migration `0148_feature_policies` converts only the `default` AppSetting row,
preserves all existing resource booleans and removes their defaults for future
rows. Manager true/false settings become targeted/disabled; Portal true/false
defaults become default_on/targeted. Migration
`0151_project_usage_feature_overrides` separately converts the former
`bucket_usage_stats_enabled` and `manager_rgw_usage_metrics_enabled` fields
into their canonical project/Manager policy fields. Migration
`0301_feature_overrides_json` replaces the 22 legacy tri-state `allow_*`
columns on `s3_accounts`, `s3_users` and `s3_connections` with the
`feature_overrides` JSON column, backfilling one entry per non-NULL legacy
value. `APP_SETTINGS_PATH` is only
an initial bootstrap source and must already use the current schema; removed
settings fields are rejected there just like they are on normal database reads.
Backend and bundled frontend must be upgraded together.

An older version cannot express inheritance or Portal prohibitions. Downgrade
conservatively converts inherited resource values to explicit false and loses
policy semantics. For a faithful rollback, restore the pre-upgrade database
backup rather than relying on schema downgrade to preserve behavior.

The configuration editor reuses compact settings tokens. Help tooltips use a
shared primitive extracted from dashboard information, preserving its hover,
focus, pin, dismissal and viewport-positioning behavior. Essential applied values,
errors and blockers remain outside tooltips.
