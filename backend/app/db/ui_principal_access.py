# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy import Boolean, Column


class UiPrincipalAccessMixin:
    can_access_ceph_admin = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_storage_ops = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_compare = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_integrity_check = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_migration = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_feature_rules = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_purge = Column(Boolean, default=False, nullable=False, server_default="0")
    can_create_manual_private_connections = Column(Boolean, default=False, nullable=False, server_default="0")
    can_provision_managed_private_connections = Column(Boolean, default=False, nullable=False, server_default="0")
    allow_multisite_endpoint_switching = Column(Boolean, default=False, nullable=False, server_default="0")
    browser_advanced_features_enabled = Column(Boolean, default=False, nullable=False, server_default="0")
