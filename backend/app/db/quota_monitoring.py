# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import relationship

from .base import Base
from .subject_indexes import (
    subject_kind_check,
    subject_query_indexes,
    subject_unique_indexes,
)


class QuotaUsageHourly(Base):
    __tablename__ = "quota_usage_hourly"
    __table_args__ = (
        subject_kind_check("quota_usage_hourly"),
        *subject_query_indexes(
            "quota_usage_hourly", time_column="hour_ts", time_name="hour"
        ),
        *subject_unique_indexes("quota_usage_hourly", time_column="hour_ts"),
    )

    id = Column(Integer, primary_key=True, index=True)
    hour_ts = Column(UTCDateTime(), nullable=False, index=True)
    storage_endpoint_id = Column(
        Integer,
        ForeignKey("storage_endpoints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    s3_account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    s3_user_id = Column(
        Integer,
        ForeignKey("s3_users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    used_bytes = Column(BigInteger, nullable=False, default=0, server_default="0")
    used_objects = Column(BigInteger, nullable=False, default=0, server_default="0")
    bucket_count = Column(Integer, nullable=True)
    quota_size_bytes = Column(BigInteger, nullable=True)
    quota_objects = Column(BigInteger, nullable=True)
    usage_ratio_pct = Column(Numeric(8, 3), nullable=True)
    collected_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    storage_endpoint = relationship("StorageEndpoint")
    account = relationship("S3Account")
    s3_user = relationship("S3User")


class QuotaUsageDaily(Base):
    __tablename__ = "quota_usage_daily"
    __table_args__ = (
        subject_kind_check("quota_usage_daily"),
        *subject_query_indexes("quota_usage_daily", time_column="day"),
        *subject_unique_indexes("quota_usage_daily", time_column="day"),
    )

    id = Column(Integer, primary_key=True, index=True)
    day = Column(Date, nullable=False, index=True)
    storage_endpoint_id = Column(
        Integer,
        ForeignKey("storage_endpoints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    s3_account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    s3_user_id = Column(
        Integer,
        ForeignKey("s3_users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    last_used_bytes = Column(BigInteger, nullable=False, default=0, server_default="0")
    last_used_objects = Column(BigInteger, nullable=False, default=0, server_default="0")
    bucket_count = Column(Integer, nullable=True)
    max_ratio_pct = Column(Numeric(8, 3), nullable=True)
    samples_count = Column(Integer, nullable=False, default=1, server_default="1")
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    storage_endpoint = relationship("StorageEndpoint")
    account = relationship("S3Account")
    s3_user = relationship("S3User")


class QuotaAlertState(Base):
    __tablename__ = "quota_alert_states"
    __table_args__ = (
        subject_kind_check("quota_alert_states"),
        *subject_query_indexes("quota_alert_states"),
        *subject_unique_indexes("quota_alert_states"),
    )

    id = Column(Integer, primary_key=True, index=True)
    storage_endpoint_id = Column(
        Integer,
        ForeignKey("storage_endpoints.id", ondelete="CASCADE"),
        nullable=False,
    )
    s3_account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=True,
    )
    s3_user_id = Column(
        Integer,
        ForeignKey("s3_users.id", ondelete="CASCADE"),
        nullable=True,
    )
    last_level = Column(String, nullable=False, default="normal", server_default="normal")
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    storage_endpoint = relationship("StorageEndpoint")
    account = relationship("S3Account")
    s3_user = relationship("S3User")
