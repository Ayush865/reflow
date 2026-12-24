"""Read partition, file and snapshot facts from Iceberg metadata, without Spark or a table scan."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Lock
from typing import Any
from urllib.parse import quote

from pyiceberg.catalog import load_catalog
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.io.pyarrow import PyArrowFileIO

from reflow.domain.errors import InfrastructureError
from reflow.domain.estimation.facts import PartitionStats, TableFacts
from reflow.domain.impact.partitions import WHOLE_TABLE, Grain
from reflow.domain.index import TableVersion
from reflow.registry.manifest import ModelSpec
from reflow.settings import Settings

_CACHE_SIZE = 64


class IcebergMetadata:
    """Everything is read at an exact catalog hash, so results are immutable and cacheable."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache: OrderedDict[tuple[str, str, str], TableFacts] = OrderedDict()
        self._lock = Lock()

    def _table(self, ref: str, identifier: str) -> Any:
        s = self._settings
        props = {
            "s3.endpoint": s.s3_endpoint,
            "s3.access-key-id": s.s3_access_key,
            "s3.secret-access-key": s.s3_secret_key,
            "s3.region": s.s3_region,
        }
        catalog = load_catalog(
            "reflow", type="rest", uri=f"{s.nessie_url}/iceberg/{quote(ref, safe='@')}"
        )
        table = catalog.load_table(identifier)
        # Nessie tells clients to sign requests through it, which PyIceberg only does with s3fs.
        table.io = PyArrowFileIO(props)
        return table

    def pinned(self, catalog_hash: str, branch: str | None = None) -> str:
        return f"{branch or self._settings.production_branch}@{catalog_hash}"

    def facts(
        self, catalog_hash: str, models: Iterable[ModelSpec], branch: str | None = None
    ) -> dict[str, TableFacts]:
        ref = self.pinned(catalog_hash, branch)
        specs = list(models)
        with ThreadPoolExecutor(max_workers=8) as pool:
            return dict(
                zip(
                    (m.model_id for m in specs),
                    pool.map(lambda m: self._facts(ref, m), specs),
                    strict=True,
                )
            )

    def _facts(self, ref: str, model: ModelSpec) -> TableFacts:
        cache_key = (ref, model.model_id, model.partition_type.value)
        with self._lock:
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                return self._cache[cache_key]
        result = self._load(ref, model)
        with self._lock:
            self._cache[cache_key] = result
            while len(self._cache) > _CACHE_SIZE:
                self._cache.popitem(last=False)
        return result

    def _load(self, ref: str, model: ModelSpec) -> TableFacts:
        try:
            table = self._table(ref, model.table_identifier)
        except NoSuchTableError:
            missing = TableVersion(None, "missing", {})
            return TableFacts(model.model_id, model.partition_type, missing, {})
        except OSError as exc:
            raise InfrastructureError(f"The Iceberg catalog is unreachable: {exc}") from exc
        snapshot = table.current_snapshot()
        spec = table.spec()
        version = TableVersion(
            None if snapshot is None else snapshot.snapshot_id,
            f"{spec.spec_id}:" + ",".join(f"{f.name}={f.transform}" for f in spec.fields),
            {f.name: str(f.field_type) for f in table.schema().fields},
        )
        totals: dict[date, list[int]] = {}
        for row in _files(table):
            value = (
                WHOLE_TABLE
                if model.partition_type is Grain.NONE
                else row["partition"][model.partition_column]
            )
            entry = totals.setdefault(value, [0, 0, 0])
            entry[0] += 1
            entry[1] += row["file_size_in_bytes"]
            entry[2] += row["record_count"]
        stats = {p: PartitionStats(*v) for p, v in totals.items()}
        return TableFacts(model.model_id, model.partition_type, version, stats)

    def data_files(self, ref: str, model: ModelSpec) -> dict[str, date]:
        """Data file path → partition. Used to prove which partitions were not touched."""
        table = self._table(ref, model.table_identifier)
        column = model.partition_column
        return {
            row["file_path"]: WHOLE_TABLE if column is None else row["partition"][column]
            for row in _files(table)
        }


def _files(table: Any) -> list[dict[str, Any]]:
    if table.current_snapshot() is None:
        return []
    columns = ["file_path", "partition", "record_count", "file_size_in_bytes"]
    present = table.inspect.files()
    return list(present.select([c for c in columns if c in present.column_names]).to_pylist())
