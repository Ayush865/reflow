"""Typed, versioned model manifest. This schema is the only source of partition semantics."""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from reflow.domain.impact.partitions import Grain
from reflow.domain.impact.rules import (
    ImpactRule,
    KeyFilteredJoin,
    KeyFilteredJoinThenPartition,
    UnknownOrUnsupported,
)

MANIFEST_VERSION = 1
_IDENT = r"[a-z][a-z0-9_]*"
_COLUMN = Annotated[str, Field(pattern=rf"^{_IDENT}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Severity(StrEnum):
    BLOCKER = "BLOCKER"
    WARNING = "WARNING"
    INFO = "INFO"


class _Check(_Strict):
    severity: Severity = Severity.BLOCKER


class NotNullCheck(_Check):
    type: Literal["not_null"]
    columns: list[_COLUMN] = Field(min_length=1)


class UniqueCheck(_Check):
    type: Literal["unique"]
    columns: list[_COLUMN] = Field(min_length=1)


class PartitionCompletenessCheck(_Check):
    type: Literal["partition_completeness"]
    allow_empty: bool = False


class RowCountDropCheck(_Check):
    """Fails when a partition loses more than `max_drop_pct` percent of its production rows."""

    type: Literal["row_count_drop"]
    max_drop_pct: float = Field(ge=0, le=100)


class ExpressionCheck(_Check):
    """A boolean SQL expression that must hold for every candidate row."""

    type: Literal["expression"]
    name: str = Field(pattern=rf"^{_IDENT}$")
    expression: str = Field(min_length=1)


class ReferentialCheck(_Check):
    """Every `columns` tuple must exist in the referenced model (read from the candidate)."""

    type: Literal["referential"]
    columns: list[_COLUMN] = Field(min_length=1)
    references_model: str
    references_columns: list[_COLUMN] = Field(min_length=1)

    @model_validator(mode="after")
    def _same_arity(self) -> ReferentialCheck:
        if len(self.columns) != len(self.references_columns):
            raise ValueError("columns and references_columns must have the same length")
        return self


ValidationCheck = Annotated[
    NotNullCheck
    | UniqueCheck
    | PartitionCompletenessCheck
    | RowCountDropCheck
    | ExpressionCheck
    | ReferentialCheck,
    Field(discriminator="type"),
]


class ComparisonMetric(_Strict):
    """An aggregate reported per partition for production and candidate."""

    name: str = Field(pattern=rf"^{_IDENT}$")
    expression: str = Field(min_length=1)


class ColumnSpec(_Strict):
    name: _COLUMN
    type: str = Field(min_length=1)
    nullable: bool = True


class ImpactContract(_Strict):
    """Versioned promise about how an upstream change can affect this model.

    Editing a contract without raising `version` is refused when the registry is synchronized, so a
    plan's recorded (contract_id, version) always identifies one exact text.
    """

    contract_id: str = Field(pattern=rf"^{_IDENT}$")
    version: int = Field(ge=1)
    effective_at: date
    rule: ImpactRule
    columns_used: list[_COLUMN] | None = None
    """Upstream columns the transform reads. When absent, every column is assumed to be used."""

    @property
    def requires_index(self) -> bool:
        return isinstance(self.rule, KeyFilteredJoin | KeyFilteredJoinThenPartition)

    @property
    def supported(self) -> bool:
        return not isinstance(self.rule, UnknownOrUnsupported)


class Dependency(_Strict):
    model_id: str
    contract: ImpactContract


class AllHistory(_Strict):
    type: Literal["ALL_HISTORY"] = "ALL_HISTORY"


class FromEffectiveDate(_Strict):
    type: Literal["FROM_EFFECTIVE_DATE"]
    effective_from: date


class ExplicitPartitionRange(_Strict):
    type: Literal["EXPLICIT_PARTITION_RANGE"]
    start: date
    end: date


class CustomContract(_Strict):
    """Reserved. Reflow cannot evaluate it, so it is treated as ALL_HISTORY with a warning."""

    type: Literal["CUSTOM_CONTRACT"]
    note: str = Field(min_length=1)


LogicScope = Annotated[
    AllHistory | FromEffectiveDate | ExplicitPartitionRange | CustomContract,
    Field(discriminator="type"),
]


class ModelKind(StrEnum):
    SOURCE = "source"
    """Ingested outside Reflow. It can be the changed model, but is never recomputed."""
    TRANSFORM = "transform"


class ModelSpec(_Strict):
    model_id: str = Field(pattern=rf"^{_IDENT}\.{_IDENT}$")
    version: int = Field(default=1, ge=1)
    description: str = Field(min_length=1)
    layer: str = Field(min_length=1)
    owner: str = "data-platform"
    enabled: bool = True
    kind: ModelKind = ModelKind.TRANSFORM
    logic_versions: dict[int, str] = Field(default_factory=dict)
    """Logic version → `package.module:function`. The newest is not automatically the active one."""
    initial_logic_version: int = 1
    logic_change_scope: LogicScope = Field(default_factory=AllHistory)
    output_table: str
    partition_column: _COLUMN | None = None
    partition_type: Grain
    primary_key: list[_COLUMN] = Field(min_length=1)
    columns: list[ColumnSpec] = Field(min_length=1)
    dependencies: list[Dependency] = Field(default_factory=list)
    validation: list[ValidationCheck] = Field(default_factory=list)
    comparison_metrics: list[ComparisonMetric] = Field(default_factory=list)

    @field_validator("output_table")
    @classmethod
    def _qualified(cls, value: str) -> str:
        if not re.fullmatch(rf"lakehouse\.{_IDENT}\.{_IDENT}", value):
            raise ValueError("output_table must look like lakehouse.<namespace>.<table>")
        return value

    @model_validator(mode="after")
    def _coherent(self) -> ModelSpec:
        names = [c.name for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError("columns contain duplicate names")
        if (self.partition_type is Grain.NONE) != (self.partition_column is None):
            raise ValueError("partition_column is required unless partition_type is unpartitioned")
        for column in [*self.primary_key, *filter(None, [self.partition_column])]:
            if column not in names:
                raise ValueError(f"'{column}' is not in columns")
        for check in self.validation:
            for column in getattr(check, "columns", []):
                if column not in names:
                    raise ValueError(f"validation check '{check.type}' uses unknown '{column}'")
        upstream = [d.model_id for d in self.dependencies]
        if len(set(upstream)) != len(upstream):
            raise ValueError("a dependency is declared twice; declare one combined rule per edge")
        if self.kind is ModelKind.SOURCE and (self.dependencies or self.logic_versions):
            raise ValueError("source models cannot have dependencies or logic_versions")
        if self.kind is ModelKind.TRANSFORM:
            if not self.dependencies:
                raise ValueError("transform models need at least one dependency")
            if self.initial_logic_version not in self.logic_versions:
                raise ValueError("initial_logic_version must be one of logic_versions")
        return self

    @property
    def column_types(self) -> dict[str, str]:
        return {c.name: c.type for c in self.columns}

    @property
    def table_identifier(self) -> str:
        """`namespace.table`, without the logical catalog name."""
        return self.output_table.split(".", 1)[1]


class ManifestFile(_Strict):
    version: Literal[1]
    models: list[ModelSpec] = Field(min_length=1)
