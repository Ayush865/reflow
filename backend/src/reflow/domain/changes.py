"""What changed. Every plan starts from one of these, never from a bare date range."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from reflow.domain.errors import ReflowError
from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.keys import normalize_key
from reflow.registry.manifest import LogicScope, ModelKind, ModelSpec


class InvalidChangeError(ReflowError):
    code = "invalid_change_request"
    http_status = 422


class ChangeType(StrEnum):
    SOURCE_PARTITION_CORRECTION = "SOURCE_PARTITION_CORRECTION"
    BUSINESS_KEY_CORRECTION = "BUSINESS_KEY_CORRECTION"
    DIMENSION_ATTRIBUTE_CORRECTION = "DIMENSION_ATTRIBUTE_CORRECTION"
    TRANSFORMATION_LOGIC_CHANGE = "TRANSFORMATION_LOGIC_CHANGE"
    SCHEMA_CHANGE = "SCHEMA_CHANGE"
    LATE_ARRIVING_DATA = "LATE_ARRIVING_DATA"


PARTITION_CHANGES = {ChangeType.SOURCE_PARTITION_CORRECTION, ChangeType.LATE_ARRIVING_DATA}
KEY_CHANGES = {ChangeType.BUSINESS_KEY_CORRECTION, ChangeType.DIMENSION_ATTRIBUTE_CORRECTION}
MAX_CHANGED_KEYS = 10_000


class PartitionRange(BaseModel):
    """Inclusive. `*` to `*` for an unpartitioned table."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    start: str
    end: str


class ChangeMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ticket: str | None = Field(default=None, max_length=200)
    source_system: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)


class ScopeOverride(BaseModel):
    """Replaces the model's declared logic-change scope. The reason goes to the audit trail."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    scope: LogicScope
    reason: str = Field(min_length=10, max_length=2000)


class ChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    change_type: ChangeType
    source_model: str
    reason: str = Field(min_length=3, max_length=2000)
    source_snapshot_id: int | None = None
    changed_partitions: list[PartitionRange] | None = Field(default=None, max_length=1000)
    changed_keys: list[dict[str, Any]] | None = Field(default=None, max_length=MAX_CHANGED_KEYS)
    changed_columns: list[str] | None = None
    target_logic_version: int | None = None
    scope_override: ScopeOverride | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    requested_by: str = Field(default="local-user", max_length=200)
    metadata: ChangeMetadata = Field(default_factory=ChangeMetadata)

    @model_validator(mode="after")
    def _shape(self) -> ChangeRequest:
        """Each type has required fields, and fields that would be silently ignored are refused."""
        kind = self.change_type
        rules = {
            "changed_partitions": (PARTITION_CHANGES, PARTITION_CHANGES),
            "changed_keys": (KEY_CHANGES, KEY_CHANGES),
            "changed_columns": (
                {ChangeType.DIMENSION_ATTRIBUTE_CORRECTION, ChangeType.SCHEMA_CHANGE},
                {*KEY_CHANGES, ChangeType.SCHEMA_CHANGE},
            ),
            "target_logic_version": (
                {ChangeType.TRANSFORMATION_LOGIC_CHANGE},
                {ChangeType.TRANSFORMATION_LOGIC_CHANGE},
            ),
            "scope_override": (set(), {ChangeType.TRANSFORMATION_LOGIC_CHANGE}),
        }
        for name, (required, allowed) in rules.items():
            value = getattr(self, name)
            if kind in required and not value:
                raise ValueError(f"{kind} requires {name}")
            if value is not None and kind not in allowed:
                raise ValueError(f"{name} has no meaning for {kind}; remove it")
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("effective_from is after effective_to")
        return self

    def check_against(self, model: ModelSpec) -> None:
        """Reject anything that does not fit the source model, before planning."""
        if not model.enabled:
            raise InvalidChangeError(f"{model.model_id} is disabled.")
        types = model.column_types
        unknown = set(self.changed_columns or []) - set(types)
        if unknown:
            raise InvalidChangeError(f"{model.model_id} has no column {sorted(unknown)}.")
        if self.changed_partitions:
            self.partitions(model.partition_type)
        if self.changed_keys:
            self.normalized_keys(model)
        if self.change_type is ChangeType.TRANSFORMATION_LOGIC_CHANGE:
            if model.kind is not ModelKind.TRANSFORM:
                raise InvalidChangeError(f"{model.model_id} is a source; it has no logic.")
            if self.target_logic_version not in model.logic_versions:
                raise InvalidChangeError(
                    f"{model.model_id} declares logic versions {sorted(model.logic_versions)}, "
                    f"not {self.target_logic_version}."
                )

    def partitions(self, grain: Grain) -> PartitionSet:
        return PartitionSet.from_pairs(
            grain, [(p.start, p.end) for p in self.changed_partitions or []]
        )

    @property
    def key_columns(self) -> tuple[str, ...]:
        return tuple(sorted(self.changed_keys[0])) if self.changed_keys else ()

    def normalized_keys(self, model: ModelSpec) -> tuple[str, ...]:
        """Sorted, distinct, typed. Component order follows `key_columns`."""
        columns = self.key_columns
        if not columns:
            raise InvalidChangeError("A changed key must name at least one column.")
        missing = [c for c in columns if c not in model.column_types]
        if missing:
            raise InvalidChangeError(f"{model.model_id} has no key column {missing}.")
        keys = set()
        for key in self.changed_keys or []:
            if tuple(sorted(key)) != columns:
                raise InvalidChangeError("Every changed key must use the same columns.")
            keys.add(normalize_key([key[c] for c in columns], columns, model.column_types))
        return tuple(sorted(keys))
