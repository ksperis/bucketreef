# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import json
import logging
from typing import Any, Optional
from urllib.parse import parse_qsl

from app.core.domain_enums import StorageProvider
from app.models.topic import Topic
from app.services import sns_client
from app.services.s3_execution_client import require_s3_execution_credentials_with_error
from app.services.s3_execution_context import S3ExecutionContext
from app.services.sns_client import SNSOperationError
from app.services.s3_client_options import resolve_s3_client_options

logger = logging.getLogger(__name__)


class TopicsService:
    _CONFIG_EXCLUDED_KEYS = {
        "TopicArn",
        "TopicName",
        "Name",
        "Owner",
        "Policy",
        "Version",
        "Statement",
        "Id",
        "User",
        "EndPoint",
        "EndpointAddress",
        "EndpointArgs",
        "EndpointTopic",
        "SubscriptionsConfirmed",
        "SubscriptionsPending",
        "SubscriptionsDeleted",
        "EffectiveDeliveryPolicy",
        "HasStoredSecret",
    }
    _CEPH_NOTIFICATION_BINDING_KEYS = {
        "EndPoint",
        "EndpointAddress",
        "endpoint_address",
        "EndpointArgs",
        "endpoint_args",
        "EndpointTopic",
        "endpoint_topic",
        "push-endpoint",
        "push_endpoint",
        "Persistent",
        "persistent",
    }
    _CEPH_NOTIFICATION_ENDPOINT_KEYS = {"EndpointAddress", "EndpointArgs", "EndpointTopic"}

    def _context_credentials(self, context: S3ExecutionContext) -> tuple[str, str]:
        return require_s3_execution_credentials_with_error(
            context,
            error_message="Execution context is missing SNS credentials",
            error_type=SNSOperationError,
        )

    def _client_kwargs(self, context: S3ExecutionContext) -> dict:
        endpoint, region, _, verify_tls = resolve_s3_client_options(context)
        if not endpoint:
            raise SNSOperationError("S3 endpoint is not configured for this context")
        return {
            "endpoint": endpoint,
            "region": region,
            "verify_tls": verify_tls,
        }

    def _topic_name_from_arn(self, arn: str) -> str:
        if ":" in arn:
            return arn.split(":")[-1]
        return arn

    def _is_ceph_endpoint(self, context: S3ExecutionContext) -> bool:
        endpoint = context.storage_endpoint
        return endpoint is not None and endpoint.provider == StorageProvider.CEPH.value

    def _parse_configurable_attributes(self, attributes: dict) -> Optional[dict]:
        configuration: dict[str, Any] = {}
        configuration.update(self._parse_endpoint_configuration(attributes.get("EndPoint")))
        for key, value in attributes.items():
            if not isinstance(key, str):
                continue
            if key in self._CONFIG_EXCLUDED_KEYS:
                continue
            parsed = self._coerce_attribute_value(value)
            if parsed is None or parsed == "":
                continue
            configuration[key] = parsed
        return configuration or None

    def _parse_endpoint_configuration(self, value: Any) -> dict[str, Any]:
        endpoint = self._coerce_attribute_value(value)
        if not isinstance(endpoint, dict):
            return {}

        configuration: dict[str, Any] = {}
        endpoint_address = endpoint.get("EndpointAddress")
        if endpoint_address:
            configuration["push-endpoint"] = str(endpoint_address)

        for key, raw_arg_value in self._parse_endpoint_args(endpoint.get("EndpointArgs")).items():
            if not isinstance(key, str) or not key:
                continue
            if key in self._CONFIG_EXCLUDED_KEYS:
                continue
            parsed = self._coerce_attribute_value(raw_arg_value)
            if parsed is None or parsed == "":
                continue
            configuration[key] = parsed

        return configuration

    def _parse_endpoint_args(self, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        parsed = self._coerce_attribute_value(value)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            args: dict[str, Any] = {}
            for item in parsed:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    key, arg_value = item
                    if isinstance(key, str):
                        args[key] = arg_value
            return args
        if isinstance(parsed, str):
            return {key: arg_value for key, arg_value in parse_qsl(parsed, keep_blank_values=True) if key}
        return {}

    def _coerce_attribute_value(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (int, float, bool, dict, list)):
            return value
        if isinstance(value, str):
            trimmed = value.strip()
            if not trimmed:
                return ""
            try:
                return json.loads(trimmed)
            except json.JSONDecodeError:
                return value
        return value

    def _topic_from_attributes(
        self,
        arn: str,
        attributes: dict,
        *,
        name: Optional[str] = None,
    ) -> Topic:
        return Topic(
            name=name or self._topic_name_from_arn(arn),
            arn=arn,
            configuration=self._parse_configurable_attributes(attributes),
        )

    def _entry_arn(self, entry: dict[str, Any]) -> Optional[str]:
        arn = entry.get("TopicArn") or entry.get("Arn") or entry.get("topic_arn")
        return str(arn) if arn else None

    def _entry_name(self, entry: dict[str, Any], arn: str) -> str:
        name = entry.get("Name") or entry.get("TopicName")
        if name:
            return str(name)
        return self._topic_name_from_arn(arn)

    def _has_non_empty_ceph_notification_value(self, value: Any) -> bool:
        parsed = self._coerce_attribute_value(value)
        if parsed is None or parsed == "":
            return False
        if isinstance(parsed, (dict, list)):
            return bool(parsed)
        return True

    def _is_ceph_notification_entry(self, entry: dict[str, Any], _arn: str) -> bool:
        endpoint = self._coerce_attribute_value(entry.get("EndPoint"))
        if isinstance(endpoint, dict) and any(
            self._has_non_empty_ceph_notification_value(endpoint.get(key)) for key in self._CEPH_NOTIFICATION_ENDPOINT_KEYS
        ):
            return True
        if not isinstance(endpoint, dict) and self._has_non_empty_ceph_notification_value(endpoint):
            return True
        return any(
            self._has_non_empty_ceph_notification_value(entry.get(key))
            for key in self._CEPH_NOTIFICATION_BINDING_KEYS
            if key != "EndPoint"
        )

    def _list_standard_topics(self, access_key: str, secret_key: str, client_kwargs: dict) -> list[Topic]:
        raw_topics = sns_client.list_topics(access_key=access_key, secret_key=secret_key, **client_kwargs)
        items: list[Topic] = []
        for entry in raw_topics:
            arn = self._entry_arn(entry)
            if not arn:
                logger.debug("Skipping malformed SNS topic entry: %s", entry)
                continue
            attrs = sns_client.get_topic_attributes(
                arn, access_key=access_key, secret_key=secret_key, **client_kwargs
            )
            items.append(self._topic_from_attributes(arn, attrs))
        return items

    def _list_ceph_topics(self, access_key: str, secret_key: str, client_kwargs: dict) -> list[Topic]:
        raw_topics = sns_client.list_topics_raw(access_key=access_key, secret_key=secret_key, **client_kwargs)
        ordered_arns: list[str] = []
        topic_names: dict[str, str] = {}
        for entry in raw_topics:
            arn = self._entry_arn(entry)
            if not arn:
                logger.debug("Skipping malformed Ceph SNS topic entry: %s", entry)
                continue
            if arn not in ordered_arns:
                ordered_arns.append(arn)
            if self._is_ceph_notification_entry(entry, arn):
                continue
            topic_names.setdefault(arn, self._entry_name(entry, arn))

        items: list[Topic] = []
        for arn in ordered_arns:
            attrs = sns_client.get_topic_attributes(
                arn, access_key=access_key, secret_key=secret_key, **client_kwargs
            )
            items.append(
                self._topic_from_attributes(
                    arn,
                    attrs,
                    name=topic_names.get(arn),
                )
            )
        return items

    def list_topics(self, context: S3ExecutionContext) -> list[Topic]:
        access_key, secret_key = self._context_credentials(context)
        client_kwargs = self._client_kwargs(context)
        if self._is_ceph_endpoint(context):
            return self._list_ceph_topics(access_key, secret_key, client_kwargs)
        return self._list_standard_topics(access_key, secret_key, client_kwargs)

    def count_visible_topics(self, context: S3ExecutionContext) -> int:
        # Mirror list_topics so callers proving an account empty (the RGW
        # account deletion guard) count exactly the topics the listing shows,
        # including the Ceph notification-entry handling.
        access_key, secret_key = self._context_credentials(context)
        client_kwargs = self._client_kwargs(context)
        if self._is_ceph_endpoint(context):
            return len(self._list_ceph_topics(access_key, secret_key, client_kwargs))
        return len(sns_client.list_topics(
            access_key=access_key, secret_key=secret_key, **client_kwargs,
        ))

    def _serialize_configuration(self, configuration: Optional[dict]) -> dict[str, str]:
        serialized: dict[str, str] = {}
        if not configuration:
            return serialized
        for key, value in configuration.items():
            if not isinstance(key, str) or not key:
                continue
            if key in self._CONFIG_EXCLUDED_KEYS:
                continue
            if value is None:
                serialized[key] = ""
            elif isinstance(value, str):
                serialized[key] = value
            else:
                serialized[key] = json.dumps(value)
        return serialized

    def create_topic(
        self,
        context: S3ExecutionContext,
        name: str,
        configuration: Optional[dict] = None,
    ) -> Topic:
        access_key, secret_key = self._context_credentials(context)
        attributes = self._serialize_configuration(configuration)
        resp = sns_client.create_topic(
            name,
            attributes=attributes,
            access_key=access_key,
            secret_key=secret_key,
            **self._client_kwargs(context),
        )
        arn = resp.get("TopicArn") or ""
        if not arn:
            raise SNSOperationError("SNS topic was created but ARN was not returned by the gateway")
        attrs = sns_client.get_topic_attributes(
            arn, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context)
        )
        return self._topic_from_attributes(arn, attrs)

    def delete_topic(self, context: S3ExecutionContext, topic_arn: str) -> None:
        access_key, secret_key = self._context_credentials(context)
        sns_client.delete_topic(topic_arn, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context))

    def get_topic_policy(self, context: S3ExecutionContext, topic_arn: str) -> Optional[dict]:
        access_key, secret_key = self._context_credentials(context)
        return sns_client.get_topic_policy(
            topic_arn, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context)
        )

    def set_topic_policy(self, context: S3ExecutionContext, topic_arn: str, policy: dict) -> dict:
        access_key, secret_key = self._context_credentials(context)
        sns_client.set_topic_policy(
            topic_arn, policy, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context)
        )
        updated = self.get_topic_policy(context, topic_arn)
        return updated or {}

    def get_topic_configuration(self, context: S3ExecutionContext, topic_arn: str) -> dict:
        access_key, secret_key = self._context_credentials(context)
        attrs = sns_client.get_topic_attributes(
            topic_arn, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context)
        )
        configuration = self._parse_configurable_attributes(attrs or {})
        return configuration or {}

    def set_topic_configuration(
        self,
        context: S3ExecutionContext,
        topic_arn: str,
        configuration: Optional[dict],
    ) -> dict:
        access_key, secret_key = self._context_credentials(context)
        current = self.get_topic_configuration(context, topic_arn)
        serialized_current = self._serialize_configuration(current)
        serialized_desired = self._serialize_configuration(configuration)
        changes: dict[str, str] = {}

        for key, value in serialized_desired.items():
            if serialized_current.get(key) != value:
                changes[key] = value

        for key, value in serialized_current.items():
            if key not in serialized_desired and value != "":
                changes[key] = ""

        if not changes:
            return current or {}

        sns_client.set_topic_attributes(
            topic_arn, changes, access_key=access_key, secret_key=secret_key, **self._client_kwargs(context)
        )
        updated = self.get_topic_configuration(context, topic_arn)
        return updated or {}
