# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from app.main import app
from app.db import Base, Organization, S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint, User
from app.routers.ceph_admin.dependencies import get_ceph_admin_context
from app.routers.dependencies import require_ceph_admin_enabled
from app.services.storage_allocation_backend import allocation_scope, require_canonical_allocation_endpoint
from app.services.storage_allocation_guards import (
    AllocatedResourceMutationError, hold_rgw_identity_mutation, require_unallocated_rgw_identity,
)
from app.services.storage_allocation_ledger import (
    AllocationOperationRequest, allocation_budget, claim_allocation_operation, finish_allocation_operation,
    record_allocation_failure, renew_allocation_operation_lease, reserve_allocation_operation,
)
from app.services.storage_allocation_queries import list_allocation_summaries
from app.services.storage_allocation_reconciliation_service import StorageAllocationReconciliationService
from app.services.storage_allocation_quota_service import StorageAllocationQuotaService
from app.services import storage_allocation_quota_service, storage_allocation_reconciliation_service
from app.utils.time import utcnow
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture
def allocation_db(request):
    if getattr(request, "param", "sqlite") == "sqlite":
        yield request.getfixturevalue("db_session")
        return
    url = os.environ.get("POSTGRES_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set POSTGRES_TEST_DATABASE_URL to test concurrent PostgreSQL reservations")
    schema = f"bucketreef_allocation_{uuid4().hex}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(scoped)
        with Session(scoped) as db:
            yield db
    finally:
        scoped.dispose()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.fixture
def allocation_records(allocation_db):
    db_session = allocation_db
    org = Organization(name="Storage organization")
    endpoint = StorageEndpoint(
        name="RGW", endpoint_url="https://rgw.example.test", zone_id="rgw-test-zone",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    actor = User(email="provider@example.test", role="ui_admin")
    db_session.add_all([org, endpoint, actor])
    db_session.flush()
    allocation = StorageAllocation(
        organization_id=org.id, storage_endpoint_id=endpoint.id, capacity_bytes=200,
        scope_kind="zone", scope_key="rgw-test-zone",
    )
    db_session.add(allocation)
    db_session.flush()
    resources = [
        S3Account(
            name=f"account-{index}", rgw_account_id=f"RGW{index:017d}", rgw_user_uid=f"root-{index}",
            storage_endpoint_id=endpoint.id, storage_allocation_id=allocation.id, allocated_quota_bytes=amount,
        )
        for index, amount in enumerate((100, 70), 1)
    ]
    db_session.add_all(resources)
    db_session.commit()
    return allocation, actor, *resources


@pytest.mark.parametrize("allocation_db", ["sqlite", "postgresql"], indirect=True)
def test_allocation_summaries_batch_inventory_and_reservations(allocation_db, allocation_records):
    db = allocation_db
    allocation, actor, account, other_account = allocation_records
    organization_id = allocation.organization_id
    first_id = allocation.id
    account_ids = [account.id, other_account.id]

    def load_summaries():
        selects = []

        def capture(_conn, _cursor, statement, *_args):
            if statement.startswith("SELECT"):
                selects.append(statement)

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", capture)
        try:
            summaries = list_allocation_summaries(db, organization_id)
        finally:
            event.remove(bind, "before_cursor_execute", capture)
        assert len(selects) == 4
        assert all("secret_key" not in statement for statement in selects)
        return summaries

    first, = load_summaries()
    assert first.assigned_bytes == 170
    assert [resource.id for resource in first.resources] == account_ids

    endpoint = StorageEndpoint(name="Archive RGW", endpoint_url="https://archive.example.test", zone_id="archive")
    db.add(endpoint)
    db.flush()
    archive = StorageAllocation(
        organization_id=organization_id, storage_endpoint_id=endpoint.id,
        scope_kind="zone", scope_key="archive", capacity_bytes=80,
    )
    db.add(archive)
    db.flush()
    archive_id = archive.id
    db.add_all([
        S3User(
            name="Archive user", rgw_user_uid="archive-user", storage_endpoint_id=endpoint.id,
            storage_allocation_id=archive_id, allocated_quota_bytes=30,
            rgw_access_key="test-key", rgw_secret_key="test-secret",
        ),
        StorageAllocationOperation(
            id=str(uuid4()), allocation_id=first_id, requested_by_user_id=actor.id,
            resource_kind="account", resource_id=account.id, rgw_identifier=account.rgw_account_id, rgw_tenant="",
            action="quota", state="uncertain", expected_bytes=100, target_bytes=120,
        ),
    ])
    db.commit()

    first, second = load_summaries()
    assert (first.id, second.id) == (first_id, archive_id)
    # The endpoint link is a database constraint: the inventory lists every
    # allocated resource and counts exactly its quota.
    assert (first.assigned_bytes, first.reserved_bytes, first.available_bytes) == (170, 20, 10)
    assert first.reconciliation_required is True
    assert [resource.id for resource in first.resources] == account_ids
    assert all(resource.kind == "account" for resource in first.resources)
    assert (second.assigned_bytes, second.reserved_bytes, second.available_bytes) == (30, 0, 50)
    assert second.reconciliation_required is False
    assert [(resource.kind, resource.name) for resource in second.resources] == [("s3_user", "Archive user")]


@pytest.mark.parametrize("allocation_db", ["sqlite", "postgresql"], indirect=True)
def test_concurrent_reservations_cannot_overcommit(allocation_db, allocation_records):
    db_session = allocation_db
    allocation, actor, first, second = allocation_records
    gate = Barrier(2)
    requests = [
        AllocationOperationRequest(
            uuid4(), allocation.id, actor.id, "account", "quota", account.allocated_quota_bytes + 20, account.id,
        )
        for account in (first, second)
    ]
    engine = db_session.get_bind()
    db_session.rollback()

    def try_reserve(request):
        with Session(engine) as session:
            gate.wait(timeout=10)
            try:
                reserve_allocation_operation(session, request)
            except ValueError as exc:
                assert "Insufficient available storage allocation" in str(exc)
                return False
            return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_reserve, requests)) == [False, True]
    budget = allocation_budget(db_session, allocation)
    assert (budget.assigned_bytes, budget.reserved_bytes, budget.available_bytes) == (170, 20, 10)


@pytest.fixture
def rgw_quota(db_session, monkeypatch):
    quotas = {}
    writes = []
    failures = set()

    class FakeNativeQuota:
        def __init__(self, target, *, write=False):
            assert not db_session.in_transaction()
            self.identifier = target.identifier

        def read(self):
            assert not db_session.in_transaction()
            return quotas[self.identifier]

        def write(self, size):
            assert not db_session.in_transaction()
            writes.append((self.identifier, size))
            quotas[self.identifier] = size
            if self.identifier in failures:
                raise TimeoutError("RGW timed out after applying the request")

        def verify_usage_for_reduction(self, size):
            assert not db_session.in_transaction()

    monkeypatch.setattr(storage_allocation_quota_service, "NativeAllocationQuota", FakeNativeQuota)
    monkeypatch.setattr(storage_allocation_reconciliation_service, "NativeAllocationQuota", FakeNativeQuota)
    return quotas, writes, failures


def test_quota_retry_observes_native_effect_without_repeating_mutation(db_session, allocation_records, rgw_quota):
    allocation, actor, first, _second = allocation_records
    quotas, writes, failures = rgw_quota
    identifier = first.rgw_account_id
    quotas[identifier] = 100
    failures.add(identifier)
    change = dict(
        allocation_id=allocation.id, kind="account", resource_id=first.id, actor_id=actor.id,
        target_bytes=120, request_id=uuid4(),
    )
    service = StorageAllocationQuotaService(db_session)
    with pytest.raises(TimeoutError):
        service.change(**change)
    assert db_session.get(S3Account, first.id).allocated_quota_bytes == 100
    pending = allocation_budget(db_session, allocation)
    assert (pending.assigned_bytes, pending.reserved_bytes, pending.available_bytes) == (170, 20, 10)
    assert service.change(**change).state == "uncertain"
    assert writes == [(identifier, 120)]
    assert service.reconcile_change(allocation.id, str(change["request_id"])) is True
    assert service.change(**change).state == "confirmed"
    assert writes == [(identifier, 120)]
    assert allocation_budget(db_session, allocation).assigned_bytes == 190
    assert allocation_budget(db_session, allocation).reserved_bytes == 0


def test_drift_blocks_increases_and_legacy_quota_path(db_session, allocation_records, rgw_quota):
    allocation, actor, first, second = allocation_records
    quotas, writes, _failures = rgw_quota
    quotas[first.rgw_account_id] = 101
    service = StorageAllocationQuotaService(db_session)
    with pytest.raises(ValueError, match="native quota changed"):
        service.change(
            allocation_id=allocation.id, kind="account", resource_id=first.id, actor_id=actor.id,
            target_bytes=110, request_id=uuid4(),
        )
    with pytest.raises(ValueError, match="requires reconciliation"):
        service.change(
            allocation_id=allocation.id, kind="account", resource_id=second.id, actor_id=actor.id,
            target_bytes=80, request_id=uuid4(),
        )
    assert writes == []
    assert allocation_budget(db_session, allocation).assigned_bytes == 170
    assert allocation_budget(db_session, allocation).reserved_bytes == 0
    with pytest.raises(AllocatedResourceMutationError):
        require_unallocated_rgw_identity(db_session, "account", first.rgw_account_id)
    with pytest.raises(AllocatedResourceMutationError):
        require_unallocated_rgw_identity(db_session, "s3_user", first.rgw_user_uid)


def test_ambiguous_reduction_does_not_release_capacity(db_session, allocation_records, rgw_quota):
    allocation, actor, first, _second = allocation_records
    quotas, _writes, failures = rgw_quota
    quotas[first.rgw_account_id] = 100
    failures.add(first.rgw_account_id)
    with pytest.raises(TimeoutError):
        StorageAllocationQuotaService(db_session).change(
            allocation_id=allocation.id, kind="account", resource_id=first.id, actor_id=actor.id,
            target_bytes=60, request_id=uuid4(),
        )
    budget = allocation_budget(db_session, allocation)
    assert (budget.assigned_bytes, budget.reserved_bytes, budget.available_bytes) == (170, 0, 30)


def test_scheduled_reconciliation_verifies_stale_effect_and_releases_unclaimed_reservation(
    db_session, allocation_records, rgw_quota,
):
    allocation, actor, first, second = allocation_records
    quotas, writes, _failures = rgw_quota
    kwargs = {"allocation_id": allocation.id, "actor_id": actor.id, "kind": "account", "action": "quota"}
    applying = reserve_allocation_operation(db_session, AllocationOperationRequest(
        uuid4(), target_bytes=120, resource_id=first.id, **kwargs,
    ))
    unclaimed = reserve_allocation_operation(db_session, AllocationOperationRequest(
        uuid4(), target_bytes=80, resource_id=second.id, **kwargs,
    ))
    owner = claim_allocation_operation(db_session, allocation.id, applying, authorize=lambda *_: None)
    assert owner is not None
    quotas.update({first.rgw_account_id: 120, second.rgw_account_id: 70})
    # The claimed worker died: its processing lease expired and the row keeps
    # its claim-time stamp. The unclaimed reservation only went stale.
    for operation in db_session.scalars(select(StorageAllocationOperation)):
        operation.updated_at = utcnow() - timedelta(hours=1)
        if operation.lease_until is not None:
            operation.lease_until = utcnow() - timedelta(hours=1)
    db_session.commit()
    job = StorageAllocationReconciliationService(db_session)
    job.run()
    job.run()
    assert db_session.get(StorageAllocationOperation, applying).state == "confirmed"
    assert db_session.get(StorageAllocationOperation, unclaimed).state == "failed"
    assert allocation_budget(db_session, allocation).available_bytes == 10
    assert writes == []


def test_reconciliation_does_not_interrupt_a_renewed_operation(db_session, allocation_records, rgw_quota):
    allocation, actor, first, second = allocation_records
    quotas, writes, _failures = rgw_quota
    quotas.update({first.rgw_account_id: 100, second.rgw_account_id: 70})
    operation_id = reserve_allocation_operation(db_session, AllocationOperationRequest(
        uuid4(), allocation.id, actor.id, "account", "quota", 120, first.id,
    ))
    owner = claim_allocation_operation(db_session, allocation.id, operation_id, authorize=lambda *_: None)
    assert owner is not None
    operation = db_session.get(StorageAllocationOperation, operation_id)
    assert operation.lease_owner == owner
    assert operation.lease_until > utcnow()
    # The worker is slow but alive: its row went stale past the window, yet
    # its valid processing lease keeps it out of the interruption path.
    operation.updated_at = utcnow() - timedelta(hours=1)
    db_session.commit()
    StorageAllocationReconciliationService(db_session).run()
    operation = db_session.get(StorageAllocationOperation, operation_id, populate_existing=True)
    assert operation.state == "applying"
    assert operation.lease_owner == owner
    # Renewal extends the deadline for the possessing worker only.
    assert renew_allocation_operation_lease(db_session, allocation.id, operation_id, owner) is True
    renewed = db_session.get(StorageAllocationOperation, operation_id, populate_existing=True)
    assert renewed.lease_until > utcnow()
    assert renew_allocation_operation_lease(db_session, allocation.id, operation_id, "another-worker") is False
    # The worker completes once it verified the native outcome.
    quotas[first.rgw_account_id] = 120
    finish_allocation_operation(db_session, allocation.id, operation_id, resource_id=first.id, observed_bytes=120)
    assert db_session.get(StorageAllocationOperation, operation_id).state == "confirmed"
    assert writes == []


def test_expired_lease_interrupts_an_operation_and_retains_the_reservation(db_session, allocation_records, rgw_quota):
    allocation, actor, first, second = allocation_records
    quotas, writes, _failures = rgw_quota
    quotas.update({first.rgw_account_id: 100, second.rgw_account_id: 70})
    operation_id = reserve_allocation_operation(db_session, AllocationOperationRequest(
        uuid4(), allocation.id, actor.id, "account", "quota", 120, first.id,
    ))
    assert claim_allocation_operation(db_session, allocation.id, operation_id, authorize=lambda *_: None)
    # The worker died before its native write: the lease expires with the row
    # untouched since the claim.
    operation = db_session.get(StorageAllocationOperation, operation_id)
    operation.lease_until = utcnow() - timedelta(seconds=1)
    operation.updated_at = utcnow() - timedelta(hours=1)
    db_session.commit()
    StorageAllocationReconciliationService(db_session).run()
    operation = db_session.get(StorageAllocationOperation, operation_id, populate_existing=True)
    # The interrupted outcome is uncertain: the reservation is retained and
    # no native write is replayed.
    assert operation.state == "uncertain"
    assert allocation_budget(db_session, allocation).reserved_bytes == 20
    assert writes == []
    # A late failure from the interrupted worker must not release the
    # reservation either: only native verification resolves an uncertain
    # operation.
    record_allocation_failure(db_session, allocation.id, operation_id, effect_possible=False)
    assert db_session.get(StorageAllocationOperation, operation_id, populate_existing=True).state == "uncertain"
    assert allocation_budget(db_session, allocation).reserved_bytes == 20
    # The native quota still proves the pre-operation state, so Verify
    # external recovery resolves the operation and releases the reservation.
    StorageAllocationReconciliationService(db_session).resolve_reverted_operation(allocation.id, operation_id)
    operation = db_session.get(StorageAllocationOperation, operation_id, populate_existing=True)
    assert operation.state == "failed"
    assert allocation_budget(db_session, allocation).reserved_bytes == 0


def test_manual_reconciliation_and_late_worker_result_stay_consistent(db_session, allocation_records, rgw_quota):
    allocation, actor, first, second = allocation_records
    quotas, writes, _failures = rgw_quota
    quotas.update({first.rgw_account_id: 100, second.rgw_account_id: 70})
    operation_id = reserve_allocation_operation(db_session, AllocationOperationRequest(
        uuid4(), allocation.id, actor.id, "account", "quota", 120, first.id,
    ))
    assert claim_allocation_operation(db_session, allocation.id, operation_id, authorize=lambda *_: None)
    # The worker applied the native write, then its lease expired while it was
    # still finishing: the scheduler demotes and verifies it on its own pass.
    quotas[first.rgw_account_id] = 120
    operation = db_session.get(StorageAllocationOperation, operation_id)
    operation.lease_until = utcnow() - timedelta(seconds=1)
    operation.updated_at = utcnow() - timedelta(hours=1)
    db_session.commit()
    job = StorageAllocationReconciliationService(db_session)
    job.run()
    # A manual reconciliation of the same allocation changes nothing.
    StorageAllocationReconciliationService(db_session).reconcile(allocation.id)
    # The late result of the worker finalizes the operation its native
    # read-back already proved: confirmation is idempotent, never doubled.
    finish_allocation_operation(db_session, allocation.id, operation_id, resource_id=first.id, observed_bytes=120)
    operation = db_session.get(StorageAllocationOperation, operation_id, populate_existing=True)
    assert operation.state == "confirmed"
    assert db_session.get(S3Account, first.id).allocated_quota_bytes == 120
    assert writes == []
    assert allocation_budget(db_session, allocation).reserved_bytes == 0


def test_alias_cannot_reserve_a_second_attachment(db_session, allocation_records):
    allocation, actor, first, _second = allocation_records
    alias = StorageEndpoint(
        name="Alias", endpoint_url="https://alias.example.test", zone_id="rgw-test-zone",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    db_session.add(alias)
    db_session.commit()
    with pytest.raises(ValueError, match="More than one registered endpoint"):
        reserve_allocation_operation(db_session, AllocationOperationRequest(
            uuid4(), allocation.id, actor.id, "account", "attach", 10, first.id,
        ))
    assert allocation_budget(db_session, allocation).reserved_bytes == 0


def test_ceph_admin_route_rejects_allocated_identity_from_an_alias(client, monkeypatch, allocation_records):
    _allocation, _actor, account, _second = allocation_records
    monkeypatch.setitem(app.dependency_overrides, require_ceph_admin_enabled, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_ceph_admin_context, lambda: object())
    response = client.patch(
        f"/api/ceph-admin/endpoints/999/accounts/{account.rgw_account_id}/config",
        json={"quota_enabled": False},
    )
    assert response.status_code == 409
    assert "storage allocation workflow" in response.json()["detail"]


@pytest.mark.parametrize("scope_kind", ["zone", "realm"])
def test_attachment_waits_for_existing_identity_mutation(db_session, allocation_records, rgw_quota, scope_kind):
    allocation, actor, first, _second = allocation_records
    quotas, _writes, _failures = rgw_quota
    if scope_kind == "realm":
        endpoint = db_session.get(StorageEndpoint, allocation.storage_endpoint_id)
        endpoint.realm_id = "rgw-test-realm"
        endpoint.zonegroup_id = "rgw-test-zonegroup"
        allocation.scope_kind = scope_kind
        allocation.scope_key = endpoint.realm_id
    first.storage_allocation_id = None
    first.allocated_quota_bytes = None
    db_session.commit()
    quotas[first.rgw_account_id] = 100
    args = dict(
        allocation_id=allocation.id, kind="account", resource_id=first.id, actor_id=actor.id,
        request_id=uuid4(), validate_attachment=lambda *_: None,
    )
    service = StorageAllocationQuotaService(db_session)
    with Session(db_session.get_bind()) as mutation_db:
        with hold_rgw_identity_mutation(mutation_db, "account", first.rgw_account_id):
            with pytest.raises(AllocatedResourceMutationError, match="already running"):
                service.attach(**args)
            assert db_session.get(S3Account, first.id).storage_allocation_id is None
    assert service.attach(**args).state == "confirmed"


def test_allocation_scope_requires_complete_ceph_identities():
    def endpoint(**identities):
        return StorageEndpoint(
            name="Scope", endpoint_url="https://scope.example.test", provider="ceph", **identities,
        )

    assert allocation_scope(endpoint(zone_id="z1")) == ("zone", "z1")
    assert allocation_scope(endpoint(realm_id="r1", zonegroup_id="g1", zone_id="z1")) == ("realm", "r1")
    with pytest.raises(ValueError, match="realm, zonegroup, and zone identities together"):
        allocation_scope(endpoint(realm_id="r1", zone_id="z1"))
    with pytest.raises(ValueError, match="cannot declare a zonegroup"):
        allocation_scope(endpoint(zonegroup_id="g1", zone_id="z1"))
    with pytest.raises(ValueError, match="configured zone identity"):
        allocation_scope(endpoint())


def test_duplicate_zone_declaration_is_refused_for_every_scope(db_session):
    db_session.add(StorageEndpoint(
        name="Zone owner", endpoint_url="https://zone-owner.example.test", zone_id="z1",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    ))
    db_session.flush()
    realm_member = StorageEndpoint(
        name="Realm member", endpoint_url="https://realm-member.example.test",
        realm_id="r1", zonegroup_id="g1", zone_id="z1",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    db_session.add(realm_member)
    db_session.commit()
    with pytest.raises(ValueError, match="More than one registered endpoint"):
        require_canonical_allocation_endpoint(db_session, realm_member)


def test_account_quota_gate_rejects_unqualified_release(monkeypatch):
    class FakeAdmin:
        def __init__(self, release):
            self.release = release

        def get_user_by_access_key(self, *_args, **_kwargs):
            return {"caps": [{"type": "accounts", "perm": "*"}]}

        def server_release(self):
            return self.release

    endpoint = StorageEndpoint(
        name="Gate", endpoint_url="https://gate.example.test", zone_id="z1", provider="ceph",
    )
    target = storage_allocation_quota_service.AllocationQuotaTarget(
        endpoint=endpoint, kind="account", identifier="RGW00000000000000001", tenant="",
    )

    def admin_with(release):
        return staticmethod(lambda _endpoint: FakeAdmin(release))

    monkeypatch.setattr(
        storage_allocation_quota_service.S3AccountRgwContextService, "admin_for_endpoint", admin_with("squid"),
    )
    with pytest.raises(ValueError, match="qualified umbrella release"):
        storage_allocation_quota_service.NativeAllocationQuota(target, write=True)
    monkeypatch.setattr(
        storage_allocation_quota_service.S3AccountRgwContextService, "admin_for_endpoint",
        admin_with("Ceph Object Gateway (umbrella)"),
    )
    storage_allocation_quota_service.NativeAllocationQuota(target, write=True)
