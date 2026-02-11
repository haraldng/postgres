#!/bin/bash
# =============================================================================
# Run Cost Estimation Evolution Example
# =============================================================================
#
# This script runs evolution on PostgreSQL cost estimation functions.
#
# Prerequisites:
#   1. pip install -e ../../  (install openevolve_postgres)
#   2. pip install -e ../../openevolve  (install openevolve from submodule)
#   3. export OPENAI_API_KEY="your-api-key"
#   4. export POSTGRES_SOURCE_DIR="/path/to/postgres"  (optional if base_path set in config)
#
# Usage:
#   ./run.sh              # Full run
#   ./run.sh --quick      # Quick mode (skip benchmarks)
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

# Set config paths for the evaluator
export POSTGRES_EVOLUTION_CONFIG="$SCRIPT_DIR/config.yaml"
export POSTGRES_BENCHMARK_CONFIG="$REPO_ROOT/configs/benchmark_config.yaml"

echo "=========================================="
echo "PostgreSQL Cost Estimation Evolution $QUICK_MODE"
echo "=========================================="
echo "Repo root: $REPO_ROOT"
echo "Config: $POSTGRES_EVOLUTION_CONFIG"
echo "Benchmark config: $POSTGRES_BENCHMARK_CONFIG"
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

# Determine evaluator path - OpenEvolve needs a file path, not a module name
EVALUATOR_PATH="$REPO_ROOT/evaluator_wrapper.py"

# Run OpenEvolve
echo ""
echo "Starting OpenEvolve..."
echo "Evaluator: $EVALUATOR_PATH"

# Run OpenEvolve (use openevolve.cli module)
$PYTHON -m openevolve.cli \
    initial_program.c \
    "$EVALUATOR_PATH" \
    --config evolution_config.yaml \
    --iterations ${ITERATIONS:-50} \
    --output openevolve_output

echo ""
echo "Evolution complete! Results in: openevolve_output/"
