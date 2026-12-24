#!/usr/bin/env bash
# Add your own tables from a folder that holds tables.yaml, steps.py and one CSV file per source.
# Run it again after editing a CSV file. Usage: scripts/add-tables.sh examples/lemonade
set -euo pipefail
cd "$(dirname "$0")/.."

from=${1:-}; from=${from%/}; name=$(basename "$from")
[[ -f "$from/tables.yaml" && -f "$from/steps.py" ]] || {
  echo "Usage: $0 <folder with tables.yaml, steps.py and CSV files>"; exit 2; }
[[ $name =~ ^[a-z][a-z0-9_]*$ ]] || { echo "Use only a-z, 0-9 and _ in the folder name."; exit 2; }

manifest=config/models/$name.yaml steps=demo/reflow_demo/transforms/$name.py
# Yours are always installed as a pair, so only one of them means that the name is a built-in one.
if [[ -f $manifest && ! -f $steps ]] || [[ ! -f $manifest && -f $steps ]]; then
  echo "The name '$name' is already used by Reflow. Rename the folder."; exit 2
fi
backup=$(mktemp -d)
for file in "$manifest" "$steps"; do [[ ! -f $file ]] || cp "$file" "$backup/"; done
undo() {
  # Spark's own chatter is only worth reading when something unexpected went wrong.
  if [[ -s $backup/log ]]; then
    grep '^Problem:' "$backup/log" || tail -n 30 "$backup/log"
  fi
  # A broken folder must not stay installed: the API would refuse all models.
  for file in "$manifest" "$steps"; do
    if [[ -f $backup/$(basename "$file") ]]; then cp "$backup/$(basename "$file")" "$file"; else rm -f "$file"; fi
  done
  echo "Nothing was installed."
}
trap undo ERR

cp "$from/tables.yaml" "$manifest"
cp "$from/steps.py" "$steps"
docker compose build --quiet api worker
docker compose run --rm -T --no-deps -e REFLOW_SPARK_DRIVER_MEMORY=1g \
  -v "$(cd "$from" && pwd):/tables:ro" worker python - < scripts/load_tables.py 2> "$backup/log"
trap - ERR
docker compose up --detach --wait api worker 2> /dev/null || { docker compose ps; exit 1; }
echo "Ready. Look at Lineage and Tables in the UI."
