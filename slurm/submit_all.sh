#!/bin/bash
#SBATCH --account=none
#SBATCH --mem=8GB
#SBATCH --time=7-00:00:00
#SBATCH --output=logs/%x-%A_%a.out
#SBATCH --error=logs/%x-%A_%a.err
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --ntasks-per-node=1
#SBATCH --mail-user=darwin.delcastillofernandez@glasgow.ac.uk
#SBATCH --mail-type=ALL,ARRAY_TASKS

# The whole SimPaths pipeline in one file.
#
# Usage: ./slurm/submit_all.sh                       # every scenario in SCENARIOS
#        ./slurm/submit_all.sh hi-only               # just the ones named
#        ./slurm/submit_all.sh --stage summarise X   # one stage in place, e.g. to re-summarise
# 
# Pipeline schema: one job array per stage; task N runs the Nth scenario
#
#   run_1(A) ---%1---> run_2(B) ---%1---> run_3(C)
#     |                  |                  |
#  aftercorr          aftercorr          aftercorr
#     v                  v                  v
#  summarise_1(A)     summarise_2(B)     summarise_3(C)
#     |                  |                  |
#  aftercorr          aftercorr          aftercorr
#     v                  v                  v
#  clean_1(A)         clean_2(B)         clean_3(C)
#
# %1 lets one run go at a time, in index order, because runs share $SIMPATHS_PATH.
# A failed run does not stop the ones after it; only its own summary and clean never start.
# Every summary after baseline's also reads baseline's copied CSVs, so a failed
# baseline makes them fail too.
# clean deletes a scenario's run folders from $SIMPATHS_PATH/output once its summary
# has copied their CSVs out, so the scenarios together stay under the storage quota.

set -euo pipefail

# Run in this order:
SCENARIOS=(baseline youth-guarantee hi-only both-scenarios)

export SIMPATHS_PATH=${SIMPATHS_PATH:-../simpaths-hehta}
export FIRST_YEAR=2023
export LAST_YEAR=2033
export POPULATION=50000
export STARTING_SEED=100
export RUNS_PER_BATCH=5
export BATCHES=10

HPC_LOGIN=dd198b@lochan.hpc.gla.ac.uk
HPC_REPO=/mnt/home/dd198b/src/neets

activate_env() {
    # module and the conda activation hooks are not written for set -eu
    set +eu
    module purge
    module load miniforge
    # neets holds requirements.txt libraries
    source "$(conda info --base)/etc/profile.d/conda.sh"
    conda activate neets
    # java 25 comes from an apptainer image, so it requires the apptainer module
    module load apptainer
    local status=$?
    set -eu
}

stage_run() {
    python3 src/01_run_simpaths.py
}

stage_summarise() {
    local results=data/simpaths_output/$SCENARIO
    local run from to

    if [[ ! -f $results/output_dirs.txt ]]; then
        echo "No manifest at $results/output_dirs.txt: run the run stage for $SCENARIO first" >&2
        exit 1
    fi

    # Copy each run's CSVs out of SimPaths next to the manifest, where
    # src/02_outputs_sum.py looks for them and fails if one is missing.
    # Safe to repeat: a run already copied is kept once SimPaths no longer has it.
    while IFS= read -r run; do
        run=$(basename "$run")
        from=$SIMPATHS_PATH/output/$run/csv
        to=$results/$run/csv
        [[ -f $from/Person.csv ]] || continue

        mkdir -p "$to"
        cp "$from/Person.csv" "$to/"
        # Only written in runs where the NEET programme selected someone
        if [[ -f $from/NeetInterventionParticipants.csv ]]; then
            cp "$from/NeetInterventionParticipants.csv" "$to/"
        fi
    done < "$results/output_dirs.txt"

    python3 src/02_outputs_sum.py
}

stage_clean() {
    python3 src/03_clean_outputs.py
}

submit() {
    (( $# )) || set -- "${SCENARIOS[@]}"

    # #SBATCH --output=logs/%x-%A_%a.out fails the job if this is missing
    mkdir -p logs

    # Runs share $SIMPATHS_PATH, so these queue behind any runs left from an earlier call
    local queued run_id sum_id clean_id scenario i=0
    queued=$(squeue --noheader --user="$USER" --name=run --format=%F | sort -u | paste -sd: -)

    run_id=$(sbatch --parsable ${queued:+--dependency=afterany:$queued} --array="1-$#%1" \
        -J run --time=3-00:00:00 --mem=64G \
        "$SELF" --stage run "$@")

    sum_id=$(sbatch --parsable --array="1-$#" --dependency=aftercorr:"$run_id" \
        -J sum --time=01:00:00 --mem=8G \
        "$SELF" --stage summarise "$@")

    # aftercorr: a scenario's SimPaths output is only deleted once its summary succeeded
    clean_id=$(sbatch --parsable --array="1-$#" --dependency=aftercorr:"$sum_id" \
        -J clean --time=01:00:00 --mem=1G \
        "$SELF" --stage clean "$@")

    for scenario in "$@"; do
        i=$((i + 1))
        printf '%-16s run=%-10s summarise=%-10s clean=%s\n' \
            "$scenario" "${run_id}_$i" "${sum_id}_$i" "${clean_id}_$i"
    done

    echo
    echo "Submitted $# scenarios."
}

download() {
    (( $# )) || set -- "${SCENARIOS[@]}"

    local scenario file files
    for scenario in "$@"; do
        mkdir -p "data/simpaths_output/$scenario"
        # unemployment_18_24.csv and participant_effects.csv are the outcomes src/02_outputs_sum.py writes;
        # baseline is what participants are compared with, so it has no participant_effects.csv
        files=(unemployment_18_24.csv simpaths_config.yml)
        [[ $scenario == baseline ]] || files+=(participant_effects.csv)
        for file in "${files[@]}"; do
            echo "Fetching $scenario/$file"
            scp "$HPC_LOGIN:$HPC_REPO/data/simpaths_output/$scenario/$file" \
                "data/simpaths_output/$scenario/$file"
        done
    done

    echo "Downloaded $# scenarios"
}

# slurm/submit_all_local.sh sources this file for the settings and stages above,
# then runs them itself
[[ ${BASH_SOURCE[0]} == "$0" ]] || return 0

if [[ ${1:-} == --stage ]]; then
    # A job runs a spooled copy of this file, so BASH_SOURCE no longer points into
    # the repo; it starts where it was submitted from, which submit() makes the root
    cd "${SLURM_SUBMIT_DIR:-$(dirname "${BASH_SOURCE[0]}")/..}"
    # Array task N runs the Nth scenario after the stage; a plain call runs the first
    arg=$(( ${SLURM_ARRAY_TASK_ID:-1} + 2 ))
    export SCENARIO=${!arg:?--stage needs a stage and a scenario name}
    activate_env
    case $2 in
        run) stage_run ;;
        summarise) stage_summarise ;;
        clean) stage_clean ;;
        *) echo "Unknown stage: $2 (expected run, summarise or clean)" >&2; exit 1 ;;
    esac
    exit
fi

SELF=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")
cd "$(dirname "$SELF")/.."
# sbatch runs a spooled copy outside the repo: jobs submitted from there cannot write logs/ and fail with no log
[[ -f slurm/submit_all.sh ]] || { echo "Run ./slurm/submit_all.sh on a login node, not with sbatch" >&2; exit 1; }

case ${1:-} in
    --download) shift; download "$@" ;;
    *) submit "$@" ;;
esac
