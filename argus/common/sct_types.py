from typing import TypedDict


class RawEventPayload(TypedDict):
    run_id: str
    severity: str
    ts: float
    message: str
    event_type: str
    received_timestamp: str | None
    nemesis_name: str | None
    duration: float | None
    node: str | None
    target_node: str | None
    known_issue: str | None
    nemesis_status: str | None


class GeminiResultsRequest(TypedDict):
    oracle_nodes_count: int
    oracle_node_ami_id: str
    oracle_node_instance_type: str
    oracle_node_scylla_version: str
    gemini_command: str
    gemini_version: str
    gemini_status: str
    gemini_seed: str
    gemini_write_ops: int
    gemini_write_errors: int
    gemini_read_ops: int
    gemini_read_errors: int


class InstanceInfoUpdateRequest(TypedDict):
    provider: str
    region: str
    public_ip: str
    private_ip: str
    dc_name: str
    rack_name: str
    creation_time: int
    termination_time: int
    termination_reason: str
    shards_amount: int


class ResourceUpdateRequest(TypedDict):
    state: str
    instance_info: InstanceInfoUpdateRequest
