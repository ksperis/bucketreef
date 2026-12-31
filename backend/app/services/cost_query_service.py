# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import date
from typing import NamedTuple, Optional, Sequence, TypeAlias, TypeVar

from sqlalchemy import and_, case, cast, func, literal, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.types import BigInteger, Float

from app.db import (
    COST_MODEL_SINGLETON_ID,
    CostEndpointOverride,
    CostModel,
    CostStorageDaily,
    CostUsageDaily,
    S3Account,
    S3User,
    StorageEndpoint,
)
from app.core.domain_enums import StorageProvider
from app.models.cost import CostRateValues
from app.services.cost_calculations import (
    CostPeriod,
    CostTotals,
    EffectiveCostModel,
    bytes_to_gb,
)
from app.utils.sql_search import text_search_predicate

CostSubject: TypeAlias = S3Account | S3User
_CostDailyRow = TypeVar("_CostDailyRow", CostUsageDaily, CostStorageDaily)
_GIGABYTE = 1024.0 ** 3
_THOUSAND = 1000.0


class CostSubjectListingRow(NamedTuple):
    """One subject row of a cost listing, joined to its monthly aggregates."""

    endpoint_id: int
    endpoint_name: str
    subject_type: str
    subject_id: int
    name: str
    rgw_identifier: Optional[str]
    bytes_in: int
    bytes_out: int
    ops_total: int
    total_bytes: Optional[int]
    total_objects: Optional[int]
    storage_days: int


def _cost_subject_model(subject_type: str) -> type[S3Account] | type[S3User]:
    if subject_type == "account":
        return S3Account
    if subject_type == "s3_user":
        return S3User
    raise ValueError("Invalid subject type")


def _daily_subject_column(
    model: type[_CostDailyRow],
    subject_type: str,
) -> InstrumentedAttribute[Optional[int]]:
    if subject_type == "account":
        return model.s3_account_id
    if subject_type == "s3_user":
        return model.s3_user_id
    raise ValueError("Invalid subject type")


class CostQueryService:
    """Read persisted cost inputs and aggregate them for cost reporting."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def resolve_model(self, endpoint_id: Optional[int]) -> Optional[EffectiveCostModel]:
        global_model = self.db.get(CostModel, COST_MODEL_SINGLETON_ID)
        if global_model is None:
            return None
        override = None
        if endpoint_id is not None:
            override = self.db.scalar(
                select(CostEndpointOverride).where(
                    CostEndpointOverride.storage_endpoint_id == endpoint_id
                )
            )
        rates = override or global_model
        return EffectiveCostModel(
            currency=global_model.currency,
            pricing_source="endpoint_override" if override is not None else "global",
            **CostRateValues.model_validate(rates, from_attributes=True).model_dump(),
        )

    def subject(
        self,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
    ) -> CostSubject | None:
        subject_model = _cost_subject_model(subject_type)
        return self.db.scalar(
            select(subject_model).where(
                subject_model.id == subject_id,
                subject_model.storage_endpoint_id == endpoint_id,
            )
        )

    def ceph_endpoints(self, endpoint_id: Optional[int]) -> list[StorageEndpoint]:
        statement = select(StorageEndpoint).where(
            StorageEndpoint.provider == StorageProvider.CEPH.value
        )
        if endpoint_id is not None:
            statement = statement.where(StorageEndpoint.id == endpoint_id)
        return self.db.scalars(
            statement.order_by(StorageEndpoint.name.asc(), StorageEndpoint.id.asc())
        ).all()

    def endpoint_ids_with_data(
        self,
        period: CostPeriod,
        subject_type: Optional[str] = None,
    ) -> list[int]:
        usage_statement = (
            select(CostUsageDaily.storage_endpoint_id)
            .join(StorageEndpoint, StorageEndpoint.id == CostUsageDaily.storage_endpoint_id)
            .where(
                CostUsageDaily.day >= period.start,
                CostUsageDaily.day < period.end,
                StorageEndpoint.provider == StorageProvider.CEPH.value,
            )
        )
        storage_statement = (
            select(CostStorageDaily.storage_endpoint_id)
            .join(StorageEndpoint, StorageEndpoint.id == CostStorageDaily.storage_endpoint_id)
            .where(
                CostStorageDaily.day >= period.start,
                CostStorageDaily.day < period.end,
                StorageEndpoint.provider == StorageProvider.CEPH.value,
            )
        )
        if subject_type == "account":
            usage_statement = usage_statement.where(CostUsageDaily.s3_account_id.isnot(None))
            storage_statement = storage_statement.where(CostStorageDaily.s3_account_id.isnot(None))
        elif subject_type == "s3_user":
            usage_statement = usage_statement.where(CostUsageDaily.s3_user_id.isnot(None))
            storage_statement = storage_statement.where(CostStorageDaily.s3_user_id.isnot(None))
        usage_ids = self.db.scalars(usage_statement.distinct()).all()
        storage_ids = self.db.scalars(storage_statement.distinct()).all()
        return sorted({int(value) for value in [*usage_ids, *storage_ids]})

    def aggregate_totals(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: Optional[str] = None,
    ) -> CostTotals:
        bytes_in, bytes_out, ops_total, days_with_usage = self._aggregate_usage_totals(
            period,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
        )
        total_bytes, total_objects, days_with_storage = self._aggregate_storage_totals(
            period,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
        )
        avg_storage_bytes = int(total_bytes / days_with_storage) if days_with_storage else None

        return CostTotals(
            bytes_in=bytes_in,
            bytes_out=bytes_out,
            ops_total=ops_total,
            ops_breakdown=None,
            avg_storage_bytes=avg_storage_bytes,
            avg_storage_gb_month=bytes_to_gb(avg_storage_bytes) if avg_storage_bytes is not None else None,
            total_objects=int(total_objects) if total_objects is not None else None,
            days_with_data=max(days_with_storage, days_with_usage),
            storage_days_with_data=days_with_storage,
            usage_days_with_data=days_with_usage,
        )

    def _aggregate_usage_totals(
        self,
        period: CostPeriod,
        *,
        endpoint_id: Optional[int],
        subject_type: Optional[str],
    ) -> tuple[int, int, int, int]:
        usage_statement = select(
            func.sum(CostUsageDaily.bytes_in),
            func.sum(CostUsageDaily.bytes_out),
            func.sum(CostUsageDaily.ops_total),
            func.count(func.distinct(CostUsageDaily.day)),
        ).where(
            CostUsageDaily.day >= period.start,
            CostUsageDaily.day < period.end,
        )
        usage_statement = self._scope_daily_cost_statement(
            usage_statement,
            endpoint_column=CostUsageDaily.storage_endpoint_id,
            account_column=CostUsageDaily.s3_account_id,
            user_column=CostUsageDaily.s3_user_id,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
        )
        usage_row = self.db.execute(usage_statement).one()
        bytes_in = int(usage_row[0] or 0)
        bytes_out = int(usage_row[1] or 0)
        ops_total = int(usage_row[2] or 0)
        days_with_usage = int(usage_row[3] or 0)
        return bytes_in, bytes_out, ops_total, days_with_usage

    def _aggregate_storage_totals(
        self,
        period: CostPeriod,
        *,
        endpoint_id: Optional[int],
        subject_type: Optional[str],
    ) -> tuple[int, int | None, int]:
        storage_statement = select(
            func.sum(CostStorageDaily.total_bytes),
            func.sum(CostStorageDaily.total_objects),
            func.count(func.distinct(CostStorageDaily.day)),
        ).where(
            CostStorageDaily.day >= period.start,
            CostStorageDaily.day < period.end,
        )
        storage_statement = self._scope_daily_cost_statement(
            storage_statement,
            endpoint_column=CostStorageDaily.storage_endpoint_id,
            account_column=CostStorageDaily.s3_account_id,
            user_column=CostStorageDaily.s3_user_id,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
        )
        storage_row = self.db.execute(storage_statement).one()
        total_bytes = int(storage_row[0] or 0)
        total_objects = storage_row[1]
        days_with_storage = int(storage_row[2] or 0)
        return total_bytes, int(total_objects) if total_objects is not None else None, days_with_storage

    @staticmethod
    def _scope_daily_cost_statement(
        statement,
        *,
        endpoint_column,
        account_column,
        user_column,
        endpoint_id: Optional[int],
        subject_type: Optional[str],
    ):
        if endpoint_id is not None:
            statement = statement.where(endpoint_column == endpoint_id)
        else:
            statement = statement.join(
                StorageEndpoint,
                StorageEndpoint.id == endpoint_column,
            ).where(StorageEndpoint.provider == StorageProvider.CEPH.value)
        if subject_type == "account":
            return statement.where(account_column.isnot(None))
        if subject_type == "s3_user":
            return statement.where(user_column.isnot(None))
        return statement

    def _daily_rows_for_subject_range(
        self,
        model: type[_CostDailyRow],
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
        start: date,
        end: date,
    ) -> list[_CostDailyRow]:
        column = _daily_subject_column(model, subject_type)
        return self.db.scalars(
            select(model)
            .where(
                model.storage_endpoint_id == endpoint_id,
                model.day >= start,
                model.day < end,
                column == subject_id,
            )
            .order_by(model.day.asc())
        ).all()

    def usage_rows_for_subject(
        self,
        period: CostPeriod,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
    ) -> list[CostUsageDaily]:
        return self._daily_rows_for_subject_range(
            CostUsageDaily,
            endpoint_id,
            subject_type,
            subject_id,
            period.start,
            period.end,
        )

    def storage_rows_for_subject(
        self,
        period: CostPeriod,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
    ) -> list[CostStorageDaily]:
        return self._daily_rows_for_subject_range(
            CostStorageDaily,
            endpoint_id,
            subject_type,
            subject_id,
            period.start,
            period.end,
        )

    def usage_rows_for_subject_range(
        self,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
        start: date,
        end: date,
    ) -> list[CostUsageDaily]:
        return self._daily_rows_for_subject_range(
            CostUsageDaily, endpoint_id, subject_type, subject_id, start, end
        )

    def storage_rows_for_subject_range(
        self,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
        start: date,
        end: date,
    ) -> list[CostStorageDaily]:
        return self._daily_rows_for_subject_range(
            CostStorageDaily, endpoint_id, subject_type, subject_id, start, end
        )

    def _subject_listing_branch(
        self,
        subject_model: type[S3Account] | type[S3User],
        subject_type: str,
        *,
        period: CostPeriod,
        endpoint_id: Optional[int],
        search: Optional[str],
        with_cost: bool,
    ):
        """One listing branch: every subject of one type on the Ceph scope.

        The monthly usage and storage aggregates join as grouped subqueries so
        a subject without observations still lists with zeroed totals, exactly
        like the previous per-endpoint dictionary lookups.
        """
        usage_id_column = _daily_subject_column(CostUsageDaily, subject_type)
        storage_id_column = _daily_subject_column(CostStorageDaily, subject_type)

        usage_scope = select(
            CostUsageDaily.storage_endpoint_id,
            usage_id_column.label("subject_id"),
            func.sum(CostUsageDaily.bytes_in).label("bytes_in"),
            func.sum(CostUsageDaily.bytes_out).label("bytes_out"),
            func.sum(CostUsageDaily.ops_total).label("ops_total"),
        ).where(
            CostUsageDaily.day >= period.start,
            CostUsageDaily.day < period.end,
            usage_id_column.isnot(None),
        )
        if endpoint_id is not None:
            usage_scope = usage_scope.where(CostUsageDaily.storage_endpoint_id == endpoint_id)
        usage_totals = usage_scope.group_by(
            CostUsageDaily.storage_endpoint_id, usage_id_column
        ).subquery()

        storage_scope = select(
            CostStorageDaily.storage_endpoint_id,
            storage_id_column.label("subject_id"),
            func.sum(CostStorageDaily.total_bytes).label("total_bytes"),
            func.sum(CostStorageDaily.total_objects).label("total_objects"),
            func.count(func.distinct(CostStorageDaily.day)).label("storage_days"),
        ).where(
            CostStorageDaily.day >= period.start,
            CostStorageDaily.day < period.end,
            storage_id_column.isnot(None),
        )
        if endpoint_id is not None:
            storage_scope = storage_scope.where(CostStorageDaily.storage_endpoint_id == endpoint_id)
        storage_totals = storage_scope.group_by(
            CostStorageDaily.storage_endpoint_id, storage_id_column
        ).subquery()

        statement = select(
            literal(0 if subject_type == "account" else 1).label("type_rank"),
            literal(subject_type).label("subject_type"),
            StorageEndpoint.id.label("endpoint_id"),
            StorageEndpoint.name.label("endpoint_name"),
            subject_model.id.label("subject_id"),
            subject_model.name.label("name"),
            subject_model.rgw_user_uid.label("rgw_identifier"),
            func.coalesce(usage_totals.c.bytes_in, 0).label("bytes_in"),
            func.coalesce(usage_totals.c.bytes_out, 0).label("bytes_out"),
            func.coalesce(usage_totals.c.ops_total, 0).label("ops_total"),
            storage_totals.c.total_bytes.label("total_bytes"),
            storage_totals.c.total_objects.label("total_objects"),
            func.coalesce(storage_totals.c.storage_days, 0).label("storage_days"),
        )
        statement = (
            statement.join(StorageEndpoint, StorageEndpoint.id == subject_model.storage_endpoint_id)
            .where(StorageEndpoint.provider == StorageProvider.CEPH.value)
            .outerjoin(
                usage_totals,
                and_(
                    usage_totals.c.storage_endpoint_id == StorageEndpoint.id,
                    usage_totals.c.subject_id == subject_model.id,
                ),
            )
            .outerjoin(
                storage_totals,
                and_(
                    storage_totals.c.storage_endpoint_id == StorageEndpoint.id,
                    storage_totals.c.subject_id == subject_model.id,
                ),
            )
        )
        if with_cost:
            # Mirror compute_cost: the truncated daily storage average feeds
            # the storage component, and a missing global model makes the cost
            # unavailable (-1), exactly like the previous None sort value. The
            # averages divide through the raw operator so both dialects keep
            # the integer truncation of the Python projection (the SQLAlchemy
            # division operator would force float or numeric division).
            override = CostEndpointOverride
            global_model = CostModel
            average_storage = cast(storage_totals.c.total_bytes, BigInteger).op("/")(
                cast(storage_totals.c.storage_days, BigInteger)
            )
            storage_component = case(
                (
                    and_(
                        storage_totals.c.storage_days > 0,
                        storage_totals.c.total_bytes.isnot(None),
                    ),
                    func.coalesce(override.storage_gb_month_price, global_model.storage_gb_month_price)
                    * (average_storage / cast(_GIGABYTE, Float)),
                ),
                else_=0,
            )
            cost_expression = case(
                (
                    global_model.id.is_(None),
                    -1,
                ),
                else_=(
                    storage_component
                    + func.coalesce(override.egress_gb_price, global_model.egress_gb_price)
                    * (usage_totals.c.bytes_out / cast(_GIGABYTE, Float))
                    + func.coalesce(override.ingress_gb_price, global_model.ingress_gb_price)
                    * (usage_totals.c.bytes_in / cast(_GIGABYTE, Float))
                    + func.coalesce(override.requests_per_1000_price, global_model.requests_per_1000_price)
                    * (usage_totals.c.ops_total / cast(_THOUSAND, Float))
                ),
            )
            statement = (
                statement.add_columns(cost_expression.label("cost_sort_value"))
                .outerjoin(
                    CostEndpointOverride,
                    CostEndpointOverride.storage_endpoint_id == StorageEndpoint.id,
                )
                .outerjoin(CostModel, CostModel.id == COST_MODEL_SINGLETON_ID)
            )
        if endpoint_id is not None:
            statement = statement.where(StorageEndpoint.id == endpoint_id)
        if search:
            statement = statement.where(or_(
                text_search_predicate(subject_model.name, search, exact=False),
                text_search_predicate(subject_model.rgw_user_uid, search, exact=False),
                text_search_predicate(StorageEndpoint.name, search, exact=False),
            ))
        return statement

    def _subject_listing_scope(
        self,
        period: CostPeriod,
        *,
        endpoint_id: Optional[int],
        subject_types: Sequence[str],
        search: Optional[str],
        sort_by: Optional[str],
    ):
        branches = [
            self._subject_listing_branch(
                _cost_subject_model(subject_type),
                subject_type,
                period=period,
                endpoint_id=endpoint_id,
                search=search,
                with_cost=sort_by == "cost",
            )
            for subject_type in subject_types
        ]
        scoped = branches[0] if len(branches) == 1 else branches[0].union_all(branches[1])
        return scoped.subquery("cost_subjects")

    def subject_listing_count(
        self,
        period: CostPeriod,
        *,
        endpoint_id: Optional[int],
        subject_types: Sequence[str],
        search: Optional[str],
    ) -> int:
        scoped = self._subject_listing_scope(
            period,
            endpoint_id=endpoint_id,
            subject_types=subject_types,
            search=search,
            sort_by=None,
        )
        return int(self.db.scalar(select(func.count()).select_from(scoped)) or 0)

    def subject_listing_rows(
        self,
        period: CostPeriod,
        *,
        endpoint_id: Optional[int],
        subject_types: Sequence[str],
        search: Optional[str],
        sort_by: Optional[str],
        sort_desc: bool,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> list[CostSubjectListingRow]:
        scoped = self._subject_listing_scope(
            period,
            endpoint_id=endpoint_id,
            subject_types=subject_types,
            search=search,
            sort_by=sort_by,
        )
        statement = select(
            scoped.c.endpoint_id,
            scoped.c.endpoint_name,
            scoped.c.subject_type,
            scoped.c.subject_id,
            scoped.c.name,
            scoped.c.rgw_identifier,
            scoped.c.bytes_in,
            scoped.c.bytes_out,
            scoped.c.ops_total,
            scoped.c.total_bytes,
            scoped.c.total_objects,
            scoped.c.storage_days,
        )
        primary = None
        if sort_by == "name":
            primary = func.lower(scoped.c.name)
        elif sort_by == "endpoint":
            primary = func.lower(scoped.c.endpoint_name)
        elif sort_by == "cost":
            primary = scoped.c.cost_sort_value
        elif sort_by == "egress":
            primary = scoped.c.bytes_out
        elif sort_by == "ingress":
            primary = scoped.c.bytes_in
        elif sort_by == "requests":
            primary = scoped.c.ops_total
        elif sort_by == "storage":
            # Raw operator division keeps the integer truncation of the
            # Python average on both dialects (see _subject_listing_branch).
            primary = func.coalesce(case((
                and_(scoped.c.total_bytes.isnot(None), scoped.c.storage_days > 0),
                cast(scoped.c.total_bytes, BigInteger).op("/")(
                    cast(scoped.c.storage_days, BigInteger)
                ),
            )), 0)
        # The stable tail reproduces the previous endpoint, type and subject
        # iteration order so metric ties keep their historical ranking.
        order = [] if primary is None else [primary.desc() if sort_desc else primary.asc()]
        order.extend(
            [
                scoped.c.endpoint_name.asc(),
                scoped.c.endpoint_id.asc(),
                scoped.c.type_rank.asc(),
                scoped.c.name.asc(),
                scoped.c.subject_id.asc(),
            ]
        )
        statement = statement.order_by(*order)
        if limit is not None:
            statement = statement.limit(limit)
        if offset:
            statement = statement.offset(offset)
        return [CostSubjectListingRow(*row) for row in self.db.execute(statement).all()]
