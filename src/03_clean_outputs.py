"""
Delete one scenario's run folders from $SIMPATHS_PATH/output once the summarise
stage has copied their CSVs, so scenarios do not fill the storage quota.

Only the folders in the scenario's manifest go: the next scenario's run may be
writing to the same output folder.

"""

import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

scenario = os.environ.get("SCENARIO")
simpaths_path = os.environ.get("SIMPATHS_PATH")
if not scenario or not simpaths_path:
    sys.exit("SCENARIO and SIMPATHS_PATH env vars must be set")

results_path = REPO_ROOT / "data" / "simpaths_output" / scenario
manifest = results_path / "output_dirs.txt"
if not manifest.is_file():
    sys.exit(f"No manifest at {manifest}: run the run stage for {scenario} first")

deleted = 0
for line in manifest.read_text().splitlines():
    name = Path(line).name
    run_dir = Path(simpaths_path) / "output" / name
    if not run_dir.is_dir():
        continue
    copied = results_path / name / "csv" / "Person.csv"
    if not copied.is_file():
        sys.exit(f"Keeping {run_dir}: no copy at {copied}. Run the summarise stage for {scenario} first")
    shutil.rmtree(run_dir)
    deleted += 1
    print(f"Deleted {run_dir}", flush=True)

print(f"Deleted {deleted} SimPaths output folders for {scenario}")
