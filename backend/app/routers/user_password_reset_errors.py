# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from contextlib import contextmanager

from fastapi import HTTPException, status

from app.services.user_invitation_email import InvitationConfigurationError
from app.utils.http_errors import raise_http_error_from_value_error


@contextmanager
def password_reset_route_errors():
    """Map password-reset service errors to controlled HTTP responses."""
    try:
        yield
    except InvitationConfigurationError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "password_reset_configuration",
                "message": "Password reset emails require a configured SMTP relay and a trusted origin.",
            },
        ) from exc
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
