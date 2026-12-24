"""Key-to-partition index: lookup, freshness and storage. Building needs Spark; see `builder`."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from reflow.domain.estimation.facts import TableFacts
from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.index import (
    IndexLookup,
    IndexMeta,
    IndexResolver,
    IndexStatus,
    index_problem,
)
from reflow.domain.keys import NORMALIZATION_VERSION
from reflow.persistence.db import Database
from reflow.persistence.models import KeyIndexEntryRow, KeyIndexRow, new_id, now
from reflow.registry.loader import Registry

_BATCH = 5000


def required_indexes(registry: Registry) -> list[tuple[str, tuple[str, ...]]]:
    """Every (fact model, sorted key columns) that some contract needs an index for."""
    found = set()
    for model in registry.models.values():
        for dep in model.dependencies:
            join = getattr(dep.contract.rule, "join", None)
            if join is not None:
                found.add((join.via_model, tuple(sorted(join.via_columns))))
    return sorted(found)


def to_meta(row: KeyIndexRow) -> IndexMeta:
    return IndexMeta(
        index_id=row.index_id,
        model_id=row.model_id,
        columns=tuple(row.columns),
        status=IndexStatus(row.status),
        snapshot_id=row.snapshot_id,
        partition_spec=row.partition_spec,
        column_types=row.column_types,
        normalization_version=row.normalization_version,
    )


def latest(session: Session, model_id: str, columns: tuple[str, ...]) -> KeyIndexRow | None:
    """Newest index of any status, preferring a COMPLETE one.

    A failed or running rebuild must not hide an older index that still matches the table; and an
    older index that does not match is rejected by `index_problem`, whatever its status.
    """
    rows = session.scalars(
        select(KeyIndexRow)
        .where(KeyIndexRow.model_id == model_id, KeyIndexRow.columns == list(columns))
        .order_by(KeyIndexRow.created_at.desc())
        .limit(20)
    ).all()
    complete = [r for r in rows if r.status == IndexStatus.COMPLETE.value]
    return complete[0] if complete else (rows[0] if rows else None)


def _reorder(key: str, order: list[int]) -> str:
    parts = json.loads(key)
    return json.dumps([parts[i] for i in order], ensure_ascii=False, separators=(",", ":"))


def make_resolver(db: Database, facts: Mapping[str, TableFacts]) -> IndexResolver:
    """Lookups are answered only if the index matches the table exactly at the base hash."""

    def resolve(model_id: str, columns: tuple[str, ...], keys: tuple[str, ...]) -> IndexLookup:
        stored_order = tuple(sorted(columns))
        order = [columns.index(c) for c in stored_order]
        original = {_reorder(k, order): k for k in keys}
        with db.session() as s:
            row = latest(s, model_id, stored_order)
            problem = index_problem(to_meta(row) if row else None, facts[model_id].version)
            if row is None or problem:
                return IndexLookup(
                    model_id,
                    columns,
                    problem,
                    row.index_id if row else None,
                    row.snapshot_id if row else None,
                )
            entries = s.scalars(
                select(KeyIndexEntryRow).where(
                    KeyIndexEntryRow.index_id == row.index_id,
                    KeyIndexEntryRow.normalized_key.in_(list(original)),
                )
            ).all()
        grain = facts[model_id].grain
        return IndexLookup(
            model_id=model_id,
            columns=columns,
            problem=None,
            index_id=row.index_id,
            snapshot_id=row.snapshot_id,
            matches={
                original[e.normalized_key]: PartitionSet.of_ordinals(
                    grain, ((p, p) for p in e.partitions)
                )
                for e in entries
            },
            matched_rows=sum(sum(e.row_counts) for e in entries),
        )

    return resolve


Entries = dict[str, dict[int, int]]
"""Normalized key → partition ordinal → row count."""


class IndexWriter:
    """Persists one index build. It becomes COMPLETE only if every table row is accounted for."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def begin(self, facts: TableFacts, columns: tuple[str, ...], mode: str) -> str:
        with self._db.session() as s:
            row = KeyIndexRow(
                index_id=new_id("idx"),
                model_id=facts.model_id,
                columns=list(columns),
                status=IndexStatus.BUILDING.value,
                snapshot_id=facts.version.snapshot_id,
                partition_spec=facts.version.partition_spec,
                column_types={c: facts.version.column_types[c] for c in columns},
                normalization_version=NORMALIZATION_VERSION,
                build_mode=mode,
            )
            s.add(row)
            return row.index_id

    def complete(self, index_id: str, entries: Entries, null_rows: int, table_rows: int) -> None:
        """Entries and the COMPLETE mark are one transaction: a reader never sees half an index."""
        indexed = sum(sum(p.values()) for p in entries.values())
        if indexed + null_rows != table_rows:
            raise RuntimeError(
                f"Index covers {indexed} rows plus {null_rows} with null keys, but the table "
                f"snapshot has {table_rows}."
            )
        with self._db.session() as s:
            row = s.get_one(KeyIndexRow, index_id)
            for batch in _batches(entries.items(), _BATCH):
                s.execute(
                    insert(KeyIndexEntryRow),
                    [
                        {
                            "index_id": index_id,
                            "normalized_key": key,
                            "partitions": list(parts),
                            "row_counts": list(parts.values()),
                        }
                        for key, parts in batch
                    ],
                )
            row.status = IndexStatus.COMPLETE.value
            row.key_count = len(entries)
            row.entry_count = sum(len(p) for p in entries.values())
            row.indexed_rows, row.null_key_rows = indexed, null_rows
            row.completed_at = now()

    def fail(self, index_id: str, error: str) -> None:
        with self._db.session() as s:
            row = s.get_one(KeyIndexRow, index_id)
            row.status, row.error, row.completed_at = IndexStatus.FAILED.value, error[:2000], now()

    def load(self, index_id: str) -> Entries:
        with self._db.session() as s:
            rows = s.scalars(select(KeyIndexEntryRow).where(KeyIndexEntryRow.index_id == index_id))
            return {
                r.normalized_key: dict(zip(r.partitions, r.row_counts, strict=True)) for r in rows
            }


def _batches[T](items: Iterable[T], size: int) -> Iterable[list[T]]:
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch
