"""Domain errors. Each carries a stable machine code surfaced by the API and CLI."""

from __future__ import annotations

from typing import Any


class ReflowError(Exception):
    code = "reflow_error"
    http_status = 400
    retryable = False

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class InvalidPartitionError(ReflowError):
    code = "invalid_partition"
    http_status = 422


class ManifestError(ReflowError):
    code = "invalid_manifest"
    http_status = 422


class CycleError(ManifestError):
    code = "cyclic_model_graph"


class PlanningError(ReflowError):
    code = "planning_error"
    http_status = 422


class NotFoundError(ReflowError):
    code = "not_found"
    http_status = 404


class ConflictError(ReflowError):
    code = "conflict"
    http_status = 409


class InvalidTransitionError(ConflictError):
    code = "invalid_state_transition"


class StaleHeadError(ConflictError):
    code = "stale_main_head"


class GateError(ConflictError):
    code = "publish_gate_failed"


class InfrastructureError(ReflowError):
    """Transient dependency failure; safe to retry."""

    code = "infrastructure_error"
    http_status = 503
    retryable = True


class SparkJobError(ReflowError):
    code = "spark_job_error"
    http_status = 500


class LeaseLostError(ReflowError):
    """Another worker owns the job now; this worker must stop writing."""

    code = "lease_lost"
    http_status = 409
