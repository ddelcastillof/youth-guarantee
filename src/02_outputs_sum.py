"""
Summarise one scenario's SimPaths runs into the primary outcome: the unemployment
rate among 18-24 year olds, by seed, run and year.

"""
import os
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent

# The ages NeetInterventionManager selects participants from
MIN_AGE, MAX_AGE = 18, 24
LABOUR_FORCE = ["EmployedOrSelfEmployed", "NotEmployed"]
MODULES = {"MAIN": "n_main", "ANCILLARY": "n_ancillary"}

scenario = os.environ.get("SCENARIO")
if not scenario:
    sys.exit("SCENARIO env var not set")

results_path = REPO_ROOT / "data" / "simpaths_output" / scenario
output_file = results_path / "unemployment_18_24.csv"
output_dirs = (results_path / "output_dirs.txt").read_text().splitlines()

rates = []

for output_dir in output_dirs:
    # The summarise stage copies each run next to the manifest, so resolving by
    # name works on the cluster and on a machine the results were copied to
    run_dir = results_path / Path(output_dir).name
    person_path = run_dir / "csv" / "Person.csv"
    if not person_path.is_file():
        sys.exit(f"Person.csv not found at {person_path}")
    # Multirun folders are <timestamp>_<seed>_<run>; single runs are <timestamp>
    # only and always use singlerun.jar's fixed seed, so every scenario pairs up
    name_parts = run_dir.name.split("_")
    seed = name_parts[1] if len(name_parts) > 1 else "606"
    print(f"Reading output directory {run_dir} assuming seed is {seed}")

    # JAS-mine writes missing values as the literal "null"
    person = pd.read_csv(person_path, usecols=["run", "time", "demAge", "labC4"], na_values="null")
    # The participants file has no run column, so it only matches a folder holding one run
    if person["run"].nunique() != 1:
        sys.exit(f"Expected one run in {person_path}, found {sorted(person['run'].unique().tolist())}")

    youth = person[person["demAge"].between(MIN_AGE, MAX_AGE) & person["labC4"].isin(LABOUR_FORCE)]
    rate = (
        youth.assign(time=youth["time"].astype(int), unemployed=youth["labC4"] == "NotEmployed")
        .groupby(["run", "time"], as_index=False)
        .agg(n_labour_force=("unemployed", "size"), n_unemployed=("unemployed", "sum"))
    )

    # SimPaths only writes it in years it selected someone, so it is missing if it never did
    participants_path = run_dir / "csv" / "NeetInterventionParticipants.csv"
    participants = (
        pd.read_csv(participants_path, usecols=["year", "module"])
        if participants_path.is_file()
        else pd.DataFrame({"year": pd.Series(dtype=int), "module": pd.Series(dtype=str)})
    )
    counts = (
        pd.crosstab(participants["year"], participants["module"])
        .reindex(columns=list(MODULES), fill_value=0)
        .rename(columns=MODULES)
    )
    rate = rate.merge(counts, left_on="time", right_index=True, how="left")
    rates.append(rate.fillna({column: 0 for column in MODULES.values()}).assign(seed=seed))

rates = pd.concat(rates, ignore_index=True)
rates = rates.assign(
    scenario=scenario,
    unemp_rate=rates["n_unemployed"] / rates["n_labour_force"],
    **{column: rates[column].astype(int) for column in MODULES.values()},
)[["scenario", "seed", "run", "time", "n_labour_force", "n_unemployed", "unemp_rate", *MODULES.values()]]

print(f"Saving {len(rates)} run-years for scenario {scenario}; mean over runs by year:")
print(rates.groupby("time")[["unemp_rate", *MODULES.values()]].mean().round(3).to_string())
rates.to_csv(output_file, index=False)
