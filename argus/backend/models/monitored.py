from datetime import UTC, datetime
from typing import Annotated, Optional
from uuid import UUID, uuid1

from coodie import ClusteringKey, PrimaryKey, TimeUUID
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


class ArgusInvestigationQueue(Document):
    day: Annotated[str, PrimaryKey()]
    queued_at: Annotated[UUID, TimeUUID(), ClusteringKey()] = Field(default_factory=uuid1)
    run_id: UUID
    run_type: str
    test_id: Optional[UUID] = None
    build_id: str
    build_url: str
    build_number: Optional[int] = None
    status: str
    end_time: Optional[datetime] = None

    class Settings:
        name = "argus_investigation_queue_v1"
