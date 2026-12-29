# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Shared error translation for the organization routers."""

from contextlib import contextmanager

from app.services.rgw_admin import RGWAdminError
from app.utils.http_errors import raise_bad_gateway_from_runtime, raise_http_error_from_value_error


@contextmanager
def organization_route_errors():
    """Translate organization route failures into HTTP errors.

    Value errors become 4xx responses; RGW admin and timeout failures become
    sanitized gateway responses through the shared upstream translation.
    """
    try:
        yield
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except (RGWAdminError, TimeoutError) as exc:
        raise_bad_gateway_from_runtime(exc)
