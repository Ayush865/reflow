"""Used by `make show`. Prints rows of one published table: show_table.py <table> [partition]"""

import sys

from reflow.domain.errors import ReflowError
from reflow.domain.impact.partitions import Grain, PartitionSet, parse_partition
from reflow.services.container import Services
from reflow.settings import get_settings
from reflow.spark.session import Catalogs, create_session, partition_filter

try:
    services = Services(get_settings())
    model = services.registry().get(sys.argv[1])
    where = "true"
    if len(sys.argv) > 2 and model.partition_type is not Grain.NONE:
        day = parse_partition(sys.argv[2], model.partition_type)
        where = partition_filter(model, PartitionSet.from_values(model.partition_type, [day]))
except ReflowError as exc:
    sys.exit(f"Problem: {exc.message}")
spark = create_session(services.settings)
catalog = Catalogs(spark, services.settings).branch(services.settings.production_branch)
name = f"{catalog}.{model.table_identifier}"
if not spark.catalog.tableExists(name):
    sys.exit(f"Problem: {model.model_id} has no data yet. 'make seed' fills the practice tables.")
rows = spark.table(name).where(where)
rows.orderBy(model.partition_column or model.primary_key[0], *model.primary_key).show(40, False)
print(f"{rows.count()} rows in {model.model_id}, at most 40 shown")
