"""
Run the SimPaths microsimulation in batches for one scenario.

"""

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# On the cluster Java 25 comes from this image; without it, java on PATH
JAVA_IMAGE = REPO_ROOT / "openjdk25.sif"


def timestamp(suffix):
    now = datetime.now().strftime("%a %b %d %H:%M:%S %Y")
    print(f"##------ {now} ------##{suffix}", flush=True)


def env_str(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


def env_int(name):
    return int(float(env_str(name)))


def list_output_dirs(path):
    return set(path.iterdir()) if path.is_dir() else set()


def run_java(args, cwd):
    java = ["java"]
    if JAVA_IMAGE.is_file():
        java = ["apptainer", "run", "--bind", str(cwd.resolve()), str(JAVA_IMAGE)]
    subprocess.run([*java, "-jar", "multirun.jar", *args], cwd=cwd, check=True)


def main():
    scenario = env_str("SCENARIO")
    first_year = env_int("FIRST_YEAR")
    last_year = env_int("LAST_YEAR")
    population = env_int("POPULATION")
    starting_seed = env_int("STARTING_SEED")
    runs_per_batch = env_int("RUNS_PER_BATCH")
    batches = env_int("BATCHES")

    config_path = REPO_ROOT / "config" / f"{scenario}.yml"
    if not config_path.is_file():
        known = sorted(path.stem for path in config_path.parent.glob("*.yml"))
        sys.exit(
            f"Unknown scenario: {scenario}\n"
            f"Known scenarios: {', '.join(known)}\n"
            f"Write {config_path} to run it."
        )

    simpaths_path = Path(env_str("SIMPATHS_PATH"))

    simpaths_input_path = simpaths_path / "input"
    simpaths_output_path = simpaths_path / "output"
    db_files = [simpaths_input_path / name for name in ("input.mv.db", "input.mv.db.lock")]

    results_path = REPO_ROOT / "data" / "simpaths_output" / scenario
    results_path.mkdir(parents=True, exist_ok=True)

    # multirun.jar only reads configs from its own config folder, the folder is always shipped with the machinery
    shutil.copy(config_path, simpaths_path / "config" / config_path.name)
    # Keep a copy with the results
    shutil.copy(config_path, results_path / "simpaths_config.yml")

    # These flags override the same settings at the top of the config
    common_args = ["-config", config_path.name, "-s", str(first_year), "-g", "false"]

    timestamp(f" - Started scenario {scenario}")

    try:
        # Force -DBSetup to rebuild from the current inputs, even after a killed
        # job skipped the cleanup below
        for path in db_files:
            path.unlink(missing_ok=True)

        output_dirs_before = list_output_dirs(simpaths_output_path)

        print("Running SimPaths setup", flush=True)
        run_java([*common_args, "-DBSetup"], cwd=simpaths_path)

        for batch in range(1, batches + 1):
            print(f"Running SimPaths simulation, batch {batch} of {batches}", flush=True)
            batch_seed = starting_seed + (batch - 1) * runs_per_batch
            run_java([
                *common_args,
                "-r", str(batch_seed),
                "-p", str(population),
                "-n", str(runs_per_batch),
                "-e", str(last_year),
                "--bootstrap true",
                "-P", "none",
            ], cwd=simpaths_path)

        new_output_dirs = sorted(
            path for path in list_output_dirs(simpaths_output_path) - output_dirs_before
            if not path.name.endswith("logs")
        )
        # multirun.jar also exits 0 without running when it rejects its arguments
        if not new_output_dirs:
            sys.exit(f"SimPaths wrote no new output under {simpaths_output_path}")

        (results_path / "output_dirs.txt").write_text(
            "".join(f"{path}\n" for path in new_output_dirs)
        )

        timestamp(f" - Finished scenario {scenario}")
    finally:
        # Delete heavy files
        for path in db_files:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
