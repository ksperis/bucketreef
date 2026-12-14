# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime


def owns_current_lease(
    owner: str | None,
    deadline: datetime | None,
    worker_id: str,
    now: datetime,
) -> bool:
    return owner == worker_id and deadline is not None and deadline > now
