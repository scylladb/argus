from datetime import UTC, datetime
from typing import Annotated, Optional
from uuid import UUID

from coodie import PrimaryKey
from coodie.aio import Document
from pydantic import Field


class ArgusMonitoredTest(Document):
    test_id: Annotated[UUID, PrimaryKey()]
    added_by: Optional[UUID] = None
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = ""
    excluded: bool = False

    class Settings:
        name = "argus_monitored_test_v1"


class ArgusMonitoredGroup(Document):
    group_id: Annotated[UUID, PrimaryKey()]
    added_by: Optional[UUID] = None
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = ""

    class Settings:
        name = "argus_monitored_group_v1"
