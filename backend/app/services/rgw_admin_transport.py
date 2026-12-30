# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from threading import Lock
from time import perf_counter
from typing import Any, Dict, Optional
from urllib.parse import urljoin, urlsplit

import requests
from requests_aws4auth import AWS4Auth

from app.core.config import get_settings
from app.core.sensitive_data import sanitize_error_detail, sanitized_error_log_detail

settings = get_settings()
logger = logging.getLogger(__name__)


class RGWAdminError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


@dataclass(frozen=True)
class RGWAdminOperationResponse:
    status_code: int
    success: bool
    error_code: Optional[str]
    message: Optional[str]
    result: Any


class RGWAdminTransport:
    def __init__(
        self,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        endpoint: Optional[str] = None,
        region: Optional[str] = None,
        verify_tls: bool = True,
        request_timeout_seconds: Optional[float] = None,
        bucket_list_stats_timeout_seconds: Optional[float] = None,
    ) -> None:
        resolved_endpoint = endpoint
        if not resolved_endpoint:
            raise RGWAdminError("RGW admin endpoint is not configured")
        self.endpoint = resolved_endpoint.rstrip("/") if resolved_endpoint else ""
        self.region = region or settings.seed_s3_region
        self.access_key = access_key
        self.secret_key = secret_key
        self.verify_tls = bool(verify_tls)
        if not self.access_key or not self.secret_key:
            raise RGWAdminError("RGW admin credentials are not configured")
        self.auth = AWS4Auth(self.access_key, self.secret_key, self.region, "s3")
        self.session = requests.Session()
        self.request_timeout_seconds = (
            float(request_timeout_seconds)
            if request_timeout_seconds is not None
            else settings.rgw_admin_timeout_seconds
        )
        self.bucket_list_stats_timeout_seconds = (
            float(bucket_list_stats_timeout_seconds)
            if bucket_list_stats_timeout_seconds is not None
            else settings.rgw_admin_bucket_list_stats_timeout_seconds
        )
        self._account_api_support_state = "unknown"
        self._account_api_support_lock = Lock()

    @property
    def account_api_supported(self) -> Optional[bool]:
        if self._account_api_support_state == "supported":
            return True
        if self._account_api_support_state == "unsupported":
            return False
        return None

    def _mark_account_api_support(self, supported: bool) -> None:
        self._account_api_support_state = "supported" if supported else "unsupported"

    def server_release(self) -> str:
        """Return the RGW release advertised in the Server response header.

        RGW attaches its release to every response, including authorization
        failures, so this probe confirms the release without reading multisite
        configuration and without requiring any capability beyond authentication.
        The response body is never parsed.
        """
        response = self._send_request(
            "GET",
            "/admin/user",
            params={"access-key": self.access_key or "", "format": "json"},
        )
        release = response.headers.get("Server")
        if not release:
            raise RGWAdminError("RGW did not advertise its release in the Server header.")
        return release

    @staticmethod
    def _merge_extra_params(
        params: Dict[str, Any],
        extra_params: Optional[Dict[str, Any]],
    ) -> None:
        if not isinstance(extra_params, dict):
            return
        for key, value in extra_params.items():
            normalized_key = str(key or "").strip()
            if not normalized_key or value is None:
                continue
            params[normalized_key] = value

    def _send_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        max_response_bytes: Optional[int] = None,
    ) -> requests.Response:
        url = f"{self.endpoint}{path}"
        start = perf_counter()
        try:
            resp = self.session.request(
                method,
                url,
                params=params,
                data=data,
                headers=self._request_headers(method, url),
                auth=self.auth,
                timeout=self.request_timeout_seconds if timeout is None else timeout,
                verify=self.verify_tls,
                allow_redirects=False,
                **({"stream": True} if max_response_bytes is not None else {}),
            )
            logger.debug(
                "RGW request method=%s path=%s status=%s duration_ms=%.2f",
                method.upper(),
                path,
                resp.status_code,
                (perf_counter() - start) * 1000,
            )
            self._reject_redirect(resp, request_url=url, method=method, path=path)
            if max_response_bytes is not None:
                self._consume_bounded_response(resp, max_response_bytes=max_response_bytes)
        except requests.RequestException as exc:
            safe_detail = sanitized_error_log_detail(exc)
            logger.warning(
                "RGW request failed method=%s path=%s duration_ms=%.2f error=%s",
                method.upper(),
                path,
                (perf_counter() - start) * 1000,
                safe_detail,
            )
            raise RGWAdminError(f"RGW admin request failed: {safe_detail}") from exc
        return resp

    @staticmethod
    def _request_headers(method: str, url: str) -> Dict[str, str]:
        # Sign the authority actually sent to RGW, including non-default ports.
        # Without an explicit header requests-aws4auth drops the port.
        host = urlsplit(url).netloc.rsplit("@", 1)[-1]
        headers = {"Host": host}
        if method.upper() in {"POST", "PUT", "DELETE"}:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        return headers

    @staticmethod
    def _reject_redirect(
        resp: requests.Response,
        *,
        request_url: str,
        method: str,
        path: str,
    ) -> None:
        if not 300 <= resp.status_code < 400:
            return

        location = str(resp.headers.get("Location") or "").strip()
        source_scheme = urlsplit(request_url).scheme.lower()
        target_scheme = urlsplit(urljoin(request_url, location)).scheme.lower() if location else ""
        if source_scheme == "http" and target_scheme == "https":
            message = (
                "RGW Admin Ops endpoint redirects from HTTP to HTTPS. "
                "Configure the HTTPS endpoint directly; signed Admin Ops requests cannot use redirects."
            )
        else:
            message = (
                "RGW Admin Ops endpoint returned a redirect. Configure the final Admin Ops endpoint directly; "
                "signed Admin Ops requests cannot use redirects."
            )
        logger.warning(
            "RGW admin redirect rejected method=%s path=%s status=%s source_scheme=%s target_scheme=%s",
            method.upper(),
            path,
            resp.status_code,
            source_scheme or "unknown",
            target_scheme or "unknown",
        )
        raise RGWAdminError(
            message,
            status_code=resp.status_code,
            error_code="RedirectNotAllowed",
        )

    @staticmethod
    def _consume_bounded_response(resp: requests.Response, *, max_response_bytes: int) -> None:
        # Diagnostic lists can stream an unbounded body after a successful header.
        # Require the complete document within the byte budget.
        chunks: list[bytes] = []
        received = 0
        try:
            for chunk in resp.iter_content(chunk_size=65536):
                received += len(chunk)
                if received > max_response_bytes:
                    raise RGWAdminError(
                        "RGW diagnostic response exceeds its byte limit",
                        status_code=resp.status_code,
                        error_code="ResponseTooLarge",
                    )
                chunks.append(chunk)
            resp._content = b"".join(chunks)
            resp._content_consumed = True
        finally:
            resp.close()

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        allow_conflict: bool = False,
        allow_not_found: bool = False,
        allow_not_implemented: bool = False,
        allow_forbidden: bool = False,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        resp = self._send_request(
            method,
            path,
            params=params,
            data=data,
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return self._request_error_result(
                resp,
                allow_conflict=allow_conflict,
                allow_not_found=allow_not_found,
                allow_not_implemented=allow_not_implemented,
                allow_forbidden=allow_forbidden,
            )
        return self._request_success_result(resp)

    def _request_error_result(
        self,
        resp: requests.Response,
        *,
        allow_conflict: bool,
        allow_not_found: bool,
        allow_not_implemented: bool,
        allow_forbidden: bool,
    ) -> Dict[str, Any]:
        error_code, safe_detail = self._safe_response_error_details(resp)
        if resp.status_code == 409 and allow_conflict:
            return {
                "conflict": True,
                "status_code": resp.status_code,
                "error_code": error_code,
                "detail": safe_detail,
            }
        if resp.status_code == 404 and allow_not_found:
            return {
                "not_found": True,
                "status_code": resp.status_code,
                "error_code": error_code,
                "detail": safe_detail,
            }
        if resp.status_code in (405, 501) and allow_not_implemented:
            return {
                "not_implemented": True,
                "status_code": resp.status_code,
                "error_code": error_code,
                "detail": safe_detail,
            }
        # RGW Squid (19.2.x) answers AccessDenied instead of NotFound for an
        # account that does not exist, even for admin identities. Callers
        # probing API availability with a placeholder account id opt in so the
        # 403 is reported as absence instead of failing the request.
        if resp.status_code == 403 and allow_forbidden:
            return {
                "forbidden": True,
                "status_code": resp.status_code,
                "error_code": error_code,
                "detail": safe_detail,
            }
        logger.warning(
            "RGW admin error status=%s code=%s detail=%s",
            resp.status_code,
            error_code or "unknown",
            safe_detail,
        )
        raise RGWAdminError(
            f"RGW admin error {resp.status_code} "
            f"code={error_code or 'unknown'} detail={safe_detail}",
            status_code=resp.status_code,
            error_code=error_code,
        )

    def _request_success_result(self, resp: requests.Response) -> Dict[str, Any]:
        if not self._response_has_body(resp):
            return {}
        try:
            return resp.json()
        except ValueError:
            _, safe_detail = self._safe_response_error_details(resp)
            raise RGWAdminError(
                f"Unexpected RGW admin response format status={resp.status_code} "
                f"detail={safe_detail}"
            )

    @staticmethod
    def _xml_tag(value: str) -> str:
        return value.rsplit("}", 1)[-1]

    @classmethod
    def _xml_to_value(cls, element: ET.Element) -> Any:
        children = list(element)
        if not children:
            return (element.text or "").strip()
        value: Dict[str, Any] = {}
        for child in children:
            key = cls._xml_tag(child.tag)
            child_value = cls._xml_to_value(child)
            existing = value.get(key)
            if existing is None:
                value[key] = child_value
            elif isinstance(existing, list):
                existing.append(child_value)
            else:
                value[key] = [existing, child_value]
        return value

    @classmethod
    def _parse_operation_payload(cls, resp: requests.Response) -> Any:
        if not cls._response_has_body(resp):
            return None
        try:
            return sanitize_error_detail(resp.json())
        except ValueError:
            pass
        raw_text = resp.text.strip()
        if raw_text.startswith("<"):
            try:
                root = ET.fromstring(raw_text)
                return sanitize_error_detail(
                    {cls._xml_tag(root.tag): cls._xml_to_value(root)}
                )
            except ET.ParseError:
                pass
        return sanitize_error_detail(raw_text)

    @staticmethod
    def _response_has_body(resp: requests.Response) -> bool:
        return bool(getattr(resp, "content", b"") or getattr(resp, "text", ""))

    @staticmethod
    def _unwrap_operation_error_payload(payload: Any) -> Any:
        candidate = payload
        if isinstance(candidate, dict) and len(candidate) == 1:
            nested = next(iter(candidate.values()))
            if isinstance(nested, dict):
                candidate = nested
        if isinstance(candidate, dict):
            nested_error = candidate.get("Error") or candidate.get("error")
            if isinstance(nested_error, dict):
                candidate = nested_error
        return candidate

    @staticmethod
    def _operation_error_field(candidate: dict[str, Any], *keys: str) -> Optional[str]:
        raw_value: Any = None
        for key in keys:
            raw_value = candidate.get(key)
            if raw_value:
                break
        return str(raw_value).strip() if raw_value is not None else None

    @classmethod
    def _operation_error_details(cls, payload: Any) -> tuple[Optional[str], Optional[str]]:
        candidate = cls._unwrap_operation_error_payload(payload)
        if not isinstance(candidate, dict):
            return None, candidate if isinstance(candidate, str) and candidate else None
        return (
            cls._operation_error_field(
                candidate,
                "Code",
                "code",
                "error_code",
            ),
            cls._operation_error_field(
                candidate,
                "Message",
                "message",
                "error_message",
            ),
        )

    @classmethod
    def _safe_response_error_details(
        cls,
        resp: requests.Response,
    ) -> tuple[Optional[str], str]:
        payload = cls._parse_operation_payload(resp)
        error_code, upstream_message = cls._operation_error_details(payload)
        detail_source = upstream_message or payload or "Upstream service error."
        return error_code, sanitized_error_log_detail(detail_source)

    def _request_operation(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> RGWAdminOperationResponse:
        resp = self._send_request(
            method,
            path,
            params=params,
            data=data,
            timeout=timeout,
        )
        result = self._parse_operation_payload(resp)
        error_code, upstream_message = self._operation_error_details(result)
        success = 200 <= resp.status_code < 300
        message = upstream_message
        if not message:
            message = (
                "RGW Admin Ops operation completed."
                if success
                else "RGW Admin Ops operation failed."
            )
        return RGWAdminOperationResponse(
            status_code=resp.status_code,
            success=success,
            error_code=None if success else error_code,
            message=message,
            result=result,
        )
