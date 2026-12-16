# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from app.core.domain_errors import CompensationFailureError


class RGWIAMError(RuntimeError):
    """Raised when an expected RGW IAM operation or protocol exchange fails."""


class RGWIAMCompensationError(RGWIAMError, CompensationFailureError):
    """Raised when IAM workflow compensation fails after a provider mutation."""


class RGWIAMGroupAlreadyExistsError(RGWIAMError):
    """Raised when IAM reports a concurrent group-name conflict."""


class RGWIAMPaginationError(RGWIAMError):
    """Raised when RGW IAM returns an invalid pagination contract."""
