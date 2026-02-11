#!/bin/bash
# =============================================================================
# Run TPC-C Optimization Evolution Example
# =============================================================================
#
# This script runs evolution on PostgreSQL optimizer functions for OLTP workloads.
#
# Prerequisites:
#   1. pip install -e ../../  (install openevolve_postgres)
#   2. pip install -e ../../openevolve  (install openevolve from submodule)
#   3. export OPENAI_API_KEY="your-api-key"
#   4. export POSTGRES_SOURCE_DIR="/path/to/postgres"
#
# Usage:
#   ./run.sh              # Full run
#   ./run.sh --quick      # Quick mode (skip benchmarks)
#   ./run.sh --setup      # Setup TPC-C data first
#   ./run.sh --generate-only  # Just generate initial program

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$SCRIPT_DIR"

# Use Python 3.11+ if available
if command -v python3.11 &> /dev/null; then
    PYTHON="python3.11"
elif command -v python3 &> /dev/null; then
    PYTHON="python3"
else
    PYTHON="python"
fi

# Parse args
QUICK_MODE=""
if [ "$1" == "--quick" ]; then
    export POSTGRES_QUICK_EVAL=true
    QUICK_MODE="(quick mode)"
fi

# Setup TPC-C data if requested or if snapshot doesn't exist
if [ "$1" == "--setup" ] || [ ! -d "/tmp/pg_evolution_workspace/tpcc_snapshot" ]; then
    echo "=========================================="
    echo "Setting up TPC-C Benchmark Data"
    echo "=========================================="
    echo ""
    echo "This will:"
    echo "  1. Generate TPC-C data (9 tables)"
    echo "  2. Build PostgreSQL"
    echo "  3. Load data into database"
    echo "  4. Create snapshot for fast iteration"
    echo ""
    
    $PYTHON "$REPO_ROOT/scripts/setup_tpcc.py" --postgres-source "${POSTGRES_SOURCE_DIR:-}"
    
    if [ "$1" == "--setup" ]; then
        echo ""
        echo "TPC-C setup complete! Run ./run.sh to start evolution."
        exit 0
    fi
fi

# Set config paths for the evaluator
export POSTGRES_EVOLUTION_CONFIG="$SCRIPT_DIR/config.yaml"
export POSTGRES_BENCHMARK_CONFIG="$REPO_ROOT/configs/benchmark_config_tpcc.yaml"

echo "=========================================="
echo "PostgreSQL TPC-C Optimization Evolution $QUICK_MODE"
echo "=========================================="
echo ""
echo "Repo root: $REPO_ROOT"
echo "Config: $POSTGRES_EVOLUTION_CONFIG"
echo "Benchmark: $POSTGRES_BENCHMARK_CONFIG"
echo ""

# Generate initial program
echo "Generating initial program..."
$PYTHON -m openevolve_postgres.generate_initial_program \
    --config config.yaml \
    --output initial_program.c

echo ""
echo "Generated initial_program.c:"
echo "---"
head -50 initial_program.c
echo "..."
echo "---"

# Check if running full evolution or just generating
if [ "$1" == "--generate-only" ]; then
    echo ""
    echo "Initial program generated. View with: cat initial_program.c"
    exit 0
fi

# Number of iterations (can be overridden with ITERATIONS env var)
ITERATIONS=${ITERATIONS:-20}

# Evaluator wrapper file
EVALUATOR_PATH="$REPO_ROOT/evaluator_wrapper.py"

# Run OpenEvolve
echo ""
echo "Starting OpenEvolve with $ITERATIONS iterations..."
echo "Metric: tpmC (transactions per minute - higher is better)"
echo "Evaluator: $EVALUATOR_PATH"
echo ""

# Run OpenEvolve (use openevolve.cli module)
$PYTHON -m openevolve.cli \
    initial_program.c \
    "$EVALUATOR_PATH" \
    --config evolution_config.yaml \
    --iterations $ITERATIONS \
    --output openevolve_output

echo ""
echo "=========================================="
echo "Evolution Complete!"
echo "=========================================="
echo ""
echo "Results in: openevolve_output/"
echo "  - best/best_program.c: Best evolved code"
echo "  - best/best_program_info.json: Best metrics (tpmC, latencies)"
echo "  - logs/: Detailed evolution logs"
