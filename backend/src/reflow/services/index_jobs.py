"""Worker-side index builds: full on request, incremental after a publish."""

from __future__ import annotations

from typing import Any

from pyspark.sql import SparkSession

from reflow.domain.errors import NotFoundError
from reflow.domain.planning.document import PlanDocument
from reflow.index.builder import build_full, refresh
from reflow.index.service import IndexWriter, latest
from reflow.persistence.db import audit
from reflow.persistence.models import RunRow
from reflow.services.container import Services
from reflow.spark.session import Catalogs


def build_index(services: Services, spark: SparkSession, payload: dict[str, Any]) -> dict[str, Any]:
    registry = services.registry()
    model = registry.get(payload["model_id"])
    columns = tuple(sorted(payload["columns"]))
    catalog_hash = payload.get("catalog_hash") or services.nessie.head(
        services.settings.production_branch
    )
    facts = services.facts(catalog_hash, [model])[model.model_id]
    if facts.version.snapshot_id is None:
        raise NotFoundError(f"{model.model_id} has no data to index.", model_id=model.model_id)
    catalog = Catalogs(spark, services.settings).pinned(catalog_hash)
    writer = IndexWriter(services.db)
    run_id = payload.get("after_run")
    if run_id is None:
        index_id = build_full(spark, writer, catalog, model, columns, facts)
    else:
        with services.db.session() as s:
            run = s.get_one(RunRow, run_id)
            old = latest(s, model.model_id, columns)
        planned = PlanDocument.model_validate(run.document).model(model.model_id)
        assert planned is not None
        index_id = refresh(
            spark,
            writer,
            catalog,
            model,
            columns,
            old,
            services.facts(run.base_hash, [model])[model.model_id],
            facts,
            planned.rewrite.to_set(),
        )
    with services.db.session() as s:
        audit(s, "index.built", run_id=run_id, index_id=index_id, model_id=model.model_id)
    return {"index_id": index_id}
