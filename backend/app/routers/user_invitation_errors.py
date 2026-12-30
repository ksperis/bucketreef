# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from contextlib import contextmanager

from fastapi import HTTPException, status

from app.services.user_invitation_email import InvitationConfigurationError
from app.services.user_invitation_service import InvitationAlreadyAcceptedError
from app.utils.http_errors import raise_http_error_from_value_error


@contextmanager
def invitation_route_errors():
    try:
        yield
    except InvitationConfigurationError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "invitation_configuration",
                "message": "Email invitations require a configured SMTP relay and a trusted invitation origin.",
            },
        ) from exc
    except InvitationAlreadyAcceptedError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "invitation_already_accepted",
                "message": "This invitation has already been accepted.",
            },
        ) from exc
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
