from time import time
from typing import Optional

from pydantic import Field

from coodie.usertype import UserType


class CloudInstanceDetails(UserType):
    provider: Optional[str] = None
    instance_type: Optional[str] = None
    region: Optional[str] = None
    public_ip: Optional[str] = None
    private_ip: Optional[str] = None
    dc_name: Optional[str] = None
    rack_name: Optional[str] = None
    creation_time: int = Field(default_factory=lambda: int(time()))
    termination_time: int = 0
    termination_reason: str = ""
    shards_amount: int = 0

    class Settings:
        __type_name__ = "cloudinstancedetails_v3"


class CloudNodesInfo(UserType):
    image_id: Optional[str] = None
    instance_type: Optional[str] = None
    node_amount: Optional[int] = None
    post_behaviour: Optional[str] = None

    class Settings:
        __type_name__ = "cloudnodesinfo"


class CloudSetupDetails(UserType):
    db_node: CloudNodesInfo
    loader_node: Optional[CloudNodesInfo] = None
    monitor_node: Optional[CloudNodesInfo] = None
    backend: Optional[str] = None

    class Settings:
        __type_name__ = "cloudsetupdetails"


class NodeDescription(UserType):
    name: str
    ip: Optional[str] = None
    shards: Optional[int] = None

    class Settings:
        __type_name__ = "nodedescription"
