"""
Summarise one scenario's SimPaths runs, by seed and run, into:
- unemployment_18_24.csv: the unemployment rate among 18-24 year olds, by year
- participant_effects.csv: the effect on participants, person to person. Each person the scenario
  selected is compared with the same person in the baseline run of the same seed and run, by year,
  among the people selected so far. Baseline treats no one, so it has no file of its own and must be
  summarised first.

"""
import os
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent

# The ages the intervention selects participants from
MIN_AGE, MAX_AGE = 18, 24
LABOUR_FORCE = ["EmployedOrSelfEmployed", "NotEmployed"]
MODULES = {"MAIN": "n_main", "ANCILLARY": "n_ancillary"}
BASELINE = "baseline"

scenario = os.environ.get("SCENARIO")
if not scenario:
    sys.exit("SCENARIO env var not set")

results_path = REPO_ROOT / "data" / "simpaths_output" / scenario
output_file = results_path / "unemployment_18_24.csv"
effects_file = results_path / "participant_effects.csv"
output_dirs = (results_path / "output_dirs.txt").read_text().splitlines()


def run_key(run_dir):
    # What follows the timestamp, so a run pairs with the baseline run of the same seed and run
    return run_dir.name.partition("_")[2]


def read_persons(person_path):
    if not person_path.is_file():
        sys.exit(f"Person.csv not found at {person_path}")
    # JAS-mine writes missing values as the literal "null"
    person = pd.read_csv(
        person_path,
        usecols=["run", "time", "id_Person", "demAge", "labC4", "healthMentalMcs"],
        na_values="null",
    )
    # The participants file has no run column, so it only matches a folder holding one run
    if person["run"].nunique() != 1:
        sys.exit(f"Expected one run in {person_path}, found {sorted(person['run'].unique().tolist())}")
    return person.assign(time=person["time"].astype(int), employed=person["labC4"] == "EmployedOrSelfEmployed")


baseline_path = REPO_ROOT / "data" / "simpaths_output" / BASELINE
baseline_dirs = {} if scenario == BASELINE else {
    run_key(Path(output_dir)): baseline_path / Path(output_dir).name
    for output_dir in (baseline_path / "output_dirs.txt").read_text().splitlines()
}

rates = []
effects = []

for output_dir in output_dirs:
    # Setting out outputs dir
    run_dir = results_path / Path(output_dir).name
    # Multirun folders are <timestamp>_<seed>_<run>. Single runs are <timestamp>
    name_parts = run_dir.name.split("_")
    seed = name_parts[1] if len(name_parts) > 1 else "606"
    print(f"Reading output directory {run_dir} assuming seed is {seed}")

    person = read_persons(run_dir / "csv" / "Person.csv")

    youth = person[person["demAge"].between(MIN_AGE, MAX_AGE) & person["labC4"].isin(LABOUR_FORCE)]
    rate = (
        youth.assign(unemployed=youth["labC4"] == "NotEmployed")
        .groupby(["run", "time"], as_index=False)
        .agg(n_labour_force=("unemployed", "size"), n_unemployed=("unemployed", "sum"))
    )

    # SimPaths only writes it in years it selected someone, so it is missing if it never selected the person
    participants_path = run_dir / "csv" / "NeetInterventionParticipants.csv"
    participants = (
        pd.read_csv(participants_path, usecols=["year", "personId", "module"])
        if participants_path.is_file()
        else pd.DataFrame({
            "year": pd.Series(dtype=int), "personId": pd.Series(dtype=int), "module": pd.Series(dtype=str),
        })
    )
    counts = (
        pd.crosstab(participants["year"], participants["module"])
        .reindex(columns=list(MODULES), fill_value=0)
        .rename(columns=MODULES)
    )
    rate = rate.merge(counts, left_on="time", right_index=True, how="left")
    rates.append(rate.fillna({column: 0 for column in MODULES.values()}).assign(seed=seed))

    if scenario == BASELINE or participants.empty:
        continue
    baseline_dir = baseline_dirs.get(run_key(run_dir))
    if baseline_dir is None:
        sys.exit(f"No baseline run with the seed and run of {run_dir.name}: run baseline with the same seeds first")
    baseline = read_persons(baseline_dir / "csv" / "Person.csv")

    # The runs match until the programme starts; an ID given out after that can be another person in baseline
    present_before = person.loc[person["time"] < participants["year"].min(), "id_Person"]
    paired = (
        participants[participants["personId"].isin(present_before)]
        .rename(columns={"personId": "id_Person"})
        .merge(person, on="id_Person")
        .merge(baseline, on=["id_Person", "time"], suffixes=("", "_baseline"))
    )
    paired = paired.assign(
        employed_diff=paired["employed"].astype(int) - paired["employed_baseline"].astype(int),
        mcs_diff=paired["healthMentalMcs"] - paired["healthMentalMcs_baseline"],
    )
    effects.append(
        # A person joins the participants in the year SimPaths selects them
        paired[paired["time"] >= paired["year"]]
        .groupby(["run", "time"], as_index=False)
        .agg(
            n_participants=("employed_diff", "size"),
            employed_diff=("employed_diff", "mean"),
            mcs_diff=("mcs_diff", "mean"),
        )
        .assign(seed=seed)
    )

rates = pd.concat(rates, ignore_index=True)
rates = rates.assign(
    scenario=scenario,
    unemp_rate=rates["n_unemployed"] / rates["n_labour_force"],
    **{column: rates[column].astype(int) for column in MODULES.values()},
)[["scenario", "seed", "run", "time", "n_labour_force", "n_unemployed", "unemp_rate", *MODULES.values()]]

print(f"Saving {len(rates)} run-years for scenario {scenario}; mean over runs by year:")
print(rates.groupby("time")[["unemp_rate", *MODULES.values()]].mean().round(3).to_string())
rates.to_csv(output_file, index=False)

if scenario != BASELINE:
    if not effects:
        sys.exit(f"No run of {scenario} selected anyone, so there are no participants to compare with baseline")
    effects = pd.concat(effects, ignore_index=True).assign(scenario=scenario)[
        ["scenario", "seed", "run", "time", "n_participants", "employed_diff", "mcs_diff"]
    ]
    print(f"Saving participant effects for scenario {scenario}; participant minus same person in baseline, mean over runs:")
    print(effects.groupby("time")[["n_participants", "employed_diff", "mcs_diff"]].mean().round(3).to_string())
    effects.to_csv(effects_file, index=False)
