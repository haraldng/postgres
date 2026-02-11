# OpenEvolve PostgreSQL

**Evolutionary optimization for PostgreSQL using LLMs**

This project uses [OpenEvolve](https://github.com/codelion/openevolve) to evolve PostgreSQL optimizer functions, improving query performance through automated code evolution.

## Overview

OpenEvolve PostgreSQL extracts target functions from PostgreSQL's optimizer, presents them to an LLM for optimization suggestions, and evaluates the resulting changes using real benchmarks (TPC-H for OLAP, TPC-C for OLTP).

```
┌─────────────────────────────────────────────────────────────┐
│                    OpenEvolve PostgreSQL                     │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  PostgreSQL Source    →   Function Extractor   →   LLM     │
│  (your postgres/)         (config.yaml)            ↓       │
│                                                   Changes   │
│                                                    ↓       │
│  Benchmark Results   ←   Evaluator   ←   Applier          │
│  (TPC-H / TPC-C)                                          │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

## Prerequisites

Before using OpenEvolve PostgreSQL, make sure you have:

- **Python 3.11+** (recommended) or Python 3.9+
- **C build toolchain**: `gcc` (or `clang`), `make`, and standard C headers
- **PostgreSQL source code**: a local checkout of the PostgreSQL repository
- **LLM API key**: an OpenAI-compatible API key (set via `OPENAI_API_KEY`)
- **psycopg2** (optional): required for full TPC-C transactions (`pip install psycopg2-binary`)

On macOS, install build tools with:

```bash
xcode-select --install
```

On Debian/Ubuntu:

```bash
sudo apt install build-essential libreadline-dev zlib1g-dev flex bison
```

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/openevolve/openevolve_postgres.git
cd openevolve_postgres
```

### 2. Install the package

```bash
# Install in development mode (includes openevolve dependency)
pip install -e .

# Or install with full TPC-C support (psycopg2)
pip install -e ".[full]"
```

That's it! OpenEvolve is automatically installed as a dependency.

## Quick Start

The easiest way to run is via the example scripts. Each example bundles its own
configs, initial program generation, and OpenEvolve invocation.

### Run TPC-H evolution (OLAP)

```bash
cd examples/cost_estimation
./run.sh
```

### Run TPC-C evolution (OLTP)

```bash
cd examples/tpcc_optimization
./run.sh
```

Both scripts accept flags:

| Flag | Description |
|------|-------------|
| `--quick` | Skip real benchmarks; only run syntax checks (fast, for testing the pipeline) |
| `--generate-only` | Generate `initial_program.c` and exit without running evolution |
| `--setup` | (TPC-C only) Explicitly set up TPC-C benchmark data before running |

### Running manually (step by step)

If you want more control, you can run each stage yourself:

#### 1. Set your PostgreSQL source directory

```bash
export POSTGRES_SOURCE_DIR=/path/to/your/postgres
```

#### 2. Generate the initial program

This extracts target functions from the PostgreSQL source tree into the virtual
multi-file format that OpenEvolve evolves:

```bash
python -m openevolve_postgres.generate_initial_program \
    --config examples/cost_estimation/config.yaml \
    --output initial_program.c
```

#### 3. Set up the benchmark data

For TPC-H:

```bash
python scripts/setup_tpch.py --postgres-source $POSTGRES_SOURCE_DIR
```

For TPC-C:

```bash
python scripts/setup_tpcc.py --postgres-source $POSTGRES_SOURCE_DIR
```

#### 4. Set config paths and run evolution

```bash
export OPENAI_API_KEY=your_api_key
export POSTGRES_EVOLUTION_CONFIG=examples/cost_estimation/config.yaml
export POSTGRES_BENCHMARK_CONFIG=configs/benchmark_config.yaml

python -m openevolve.cli \
    initial_program.c \
    evaluator_wrapper.py \
    --config examples/cost_estimation/evolution_config.yaml \
    --iterations 10 \
    --output evolution_output
```

Note: the second argument to `openevolve.cli` must be a **file path** to
`evaluator_wrapper.py` (not a Python module path). This wrapper re-exports
the `evaluate()` function from the package.

## How It Works

### The evolution loop

1. **Extraction**: The extractor parses PostgreSQL source files and pulls out
   target functions defined in `config.yaml`. These are combined into a single
   "virtual multi-file" C file with markers:

   ```c
   // === FILE: src/backend/optimizer/path/costsize.c ===
   // === FUNCTION: cost_seqscan ===
   void cost_seqscan(...) { ... }
   // === END FUNCTION ===
   ```

2. **LLM evolution**: OpenEvolve presents the code to an LLM, which suggests
   optimizations. The LLM modifies function bodies while keeping the markers
   intact. OpenEvolve maintains a population of candidates and selects the
   best performers for further variation.

3. **Diff computation**: The evaluator parses the evolved program, diffs each
   function against the original, and converts the changes into SEARCH/REPLACE
   blocks.

4. **Source patching**: The **entire PostgreSQL source tree is copied** to a
   fresh temp directory (`/tmp/pg_evolution_*`), and the diffs are applied to
   the copy. The original source is never modified.

5. **Build**: PostgreSQL is built from scratch in the temp directory
   (`./configure && make -j8 && make install`). This is the most
   time-consuming step per iteration.

6. **Benchmark**: The freshly built PostgreSQL is started, and either TPC-H
   queries or TPC-C transactions are executed against it. The benchmark score
   (query time or tpmC) becomes the fitness value for that candidate.

7. **Cleanup**: The temp directory is removed after evaluation.

**This full cycle (copy source -> build -> start server -> benchmark -> cleanup)
runs for every single candidate the LLM produces.** This is why iterations are
expensive and defaults are relatively conservative (20 for TPC-C, 50 for
TPC-H).

### Snapshots

To avoid re-loading benchmark data into a fresh database on every iteration,
the setup scripts create **database snapshots** — pre-initialized `PGDATA`
directories with all benchmark tables and data already loaded. The evaluator
copies the snapshot instead of running `initdb` + data loading each time.

Snapshot paths are configured in the benchmark config:

```yaml
database:
  snapshot_path: /tmp/pg_evolution_workspace/snapshot        # TPC-H
  # or
  snapshot_path: /tmp/pg_evolution_workspace/tpcc_snapshot   # TPC-C
```

The TPC-C `run.sh` script automatically creates the snapshot if it doesn't
exist. For TPC-H, run `python scripts/setup_tpch.py` first.

### Cascade evaluation (optional)

To avoid wasting a full build+benchmark on broken code, the evaluator supports
3-stage cascade evaluation. Each stage is progressively more expensive and
filters out bad candidates early:

| Stage | What it does | Cost |
|-------|-------------|------|
| **Stage 1** | Syntax check: parses the virtual multi-file format, checks balanced braces/parentheses | ~instant |
| **Stage 2** | Compilation check: verifies the patched PostgreSQL actually compiles | ~minutes |
| **Stage 3** | Full benchmark: builds, starts server, runs TPC-H/TPC-C | ~minutes |

Cascade mode is enabled in the evolution config:

```yaml
evaluator:
  cascade_evaluation: true
  cascade_thresholds: [0.2, 0.5]
```

## Directory Structure

```
openevolve_postgres/
├── src/
│   └── openevolve_postgres/
│       ├── __init__.py
│       ├── evaluator.py              # PostgreSQL build + benchmark runner
│       ├── postgres_evaluator.py     # OpenEvolve adapter (evaluate function)
│       ├── extractor.py              # C function extraction from source
│       ├── applier.py                # Apply SEARCH/REPLACE diffs to source
│       ├── generate_initial_program.py
│       └── cli.py
├── configs/
│   ├── config.yaml                   # Function extraction config
│   ├── benchmark_config.yaml         # TPC-H benchmark config
│   └── benchmark_config_tpcc.yaml    # TPC-C benchmark config
├── scripts/
│   ├── setup_tpch.py                 # TPC-H data + snapshot setup
│   └── setup_tpcc.py                 # TPC-C data + snapshot setup
├── examples/
│   ├── cost_estimation/              # TPC-H evolution example
│   │   ├── config.yaml               # Which functions to evolve
│   │   ├── evolution_config.yaml     # OpenEvolve parameters + LLM settings
│   │   ├── initial_program.c         # Generated starting program
│   │   ├── run.sh                    # One-command runner
│   │   └── run_openevolve.py
│   └── tpcc_optimization/            # TPC-C evolution example
│       ├── config.yaml
│       ├── evolution_config.yaml
│       ├── initial_program.c
│       ├── run.sh
│       └── run_openevolve.py
├── evaluator_wrapper.py              # OpenEvolve entry point (re-exports evaluate())
├── setup_benchmark.py
├── test_evaluator.py                 # Evaluator tests
├── test_full_pipeline.py             # End-to-end pipeline tests
├── setup.py
├── pyproject.toml
├── requirements.txt
└── README.md
```

## Configuration

### Function extraction (`config.yaml`)

Each example has its own `config.yaml` defining which PostgreSQL functions to
evolve. The `configs/config.yaml` provides a default:

```yaml
# Set path to PostgreSQL source, or use POSTGRES_SOURCE_DIR env var
# base_path: /path/to/postgres

targets:
  - id: cost_seqscan
    file: src/backend/optimizer/path/costsize.c
    function_name: cost_seqscan
    description: "Estimates the cost of a sequential scan"
    optimization_hints:
      - "Consider I/O patterns and caching effects"
      - "Account for parallel scan benefits"

context:
  - id: cost_constants
    file: src/backend/optimizer/path/costsize.c
    description: "Cost model constants"
    start_line: 1
    end_line: 150
```

### Benchmark configuration (`configs/benchmark_config.yaml`)

Configure how PostgreSQL is built and benchmarked:

```yaml
build:
  system: make  # or "meson"
  parallel_jobs: 8
  
database:
  port: 5433  # Use non-standard port to avoid conflicts
  snapshot_path: /tmp/pg_evolution_workspace/snapshot
  postgresql_conf:
    shared_buffers: 256MB
    work_mem: 64MB

benchmark:
  type: tpch  # or "tpcc"
  tpch:
    scale_factor: 0.1
    queries: [1, 3, 5, 6, 10, 12]
    queries_dir: /tmp/pg_evolution_workspace/tpch_queries
```

### Evolution configuration (`evolution_config.yaml`)

Each example has its own `evolution_config.yaml` controlling OpenEvolve
parameters, LLM selection, prompt engineering, and population settings.
There is no shared default — you must use one from an example or create your
own:

```yaml
max_iterations: 50
diff_based_evolution: true
language: c

llm:
  api_base: "https://generativelanguage.googleapis.com/v1beta/openai/"
  models:
    - name: "gemini-2.0-flash"
      weight: 1.0
  temperature: 0.7

evaluator:
  timeout: 1200
  cascade_evaluation: true
  cascade_thresholds: [0.2, 0.5]
```

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `POSTGRES_SOURCE_DIR` | Path to PostgreSQL source tree | Auto-detect |
| `POSTGRES_EVOLUTION_CONFIG` | Path to function extraction config | `configs/config.yaml` |
| `POSTGRES_BENCHMARK_CONFIG` | Path to benchmark config | `configs/benchmark_config.yaml` |
| `POSTGRES_QUICK_EVAL` | Skip full benchmark, only check syntax (`true`/`false`) | `false` |
| `POSTGRES_BUILD_ONLY` | Only verify compilation, skip benchmark (`true`/`false`) | `false` |
| `POSTGRES_EVOLUTION_DEBUG` | Enable verbose debug output (`true`/`false`) | `false` |
| `OPENAI_API_KEY` | LLM API key | Required |
| `ITERATIONS` | Override default iteration count in `run.sh` scripts | `50` (TPC-H) / `20` (TPC-C) |

## Benchmark Types

### TPC-H (OLAP)

Analytical queries optimized for data warehousing:
- **Score**: `-query_time_sum` (lower query time = higher score)
- **Setup**: `python scripts/setup_tpch.py --postgres-source $POSTGRES_SOURCE_DIR`
- **Config**: `configs/benchmark_config.yaml`
- **Queries**: Configurable subset of Q1–Q22 (default: Q1, Q3, Q5, Q6, Q10, Q12)

### TPC-C (OLTP)

Transaction processing optimized for online workloads:
- **Score**: `tpmC` (New-Order transactions per minute, higher = better)
- **Setup**: `python scripts/setup_tpcc.py --postgres-source $POSTGRES_SOURCE_DIR`
- **Config**: `configs/benchmark_config_tpcc.yaml`
- **Modes**: pgbench (simple, fast) or full TPC-C with all 5 transaction types (requires psycopg2)

## Troubleshooting

### Build fails during evolution

The most common cause is the LLM producing syntactically invalid C. Check
the error output — if you see `make` errors, the evolved code didn't compile.
The cascade evaluation feature (stage 1 + 2) can filter these out early.

### Disk space issues

Each iteration copies the full PostgreSQL source tree to `/tmp/pg_evolution_*`.
With `cleanup_after_eval: false` (the default), old evaluation directories
accumulate. Either set `cleanup_after_eval: true` in the benchmark config or
periodically clean up:

```bash
rm -rf /tmp/pg_evolution_*
```

### Server fails to start (port conflict)

The evaluator uses port 5433 by default (not 5432) to avoid conflicts with a
system PostgreSQL. If you have something else on 5433, change it in the
benchmark config:

```yaml
database:
  port: 5434  # or any free port
```

### TPC-C pgbench fallback

If you see `psycopg2 not installed, falling back to simple query mode`, the
evaluator is using pgbench or direct SQL queries instead of the full TPC-C
driver. Install `psycopg2-binary` for full transaction support:

```bash
pip install psycopg2-binary
```

### Debugging evaluation

Enable verbose output to see exactly what the evaluator is doing:

```bash
export POSTGRES_EVOLUTION_DEBUG=true
```

This prints details about parsing, diff computation, file application, and
benchmark execution.

## Development

### Running tests

```bash
# Evaluator tests
python test_evaluator.py

# Full pipeline tests
python test_full_pipeline.py
```

### Package installation for development

```bash
pip install -e ".[dev]"
```

## License

Apache 2.0

## Acknowledgments

- [OpenEvolve](https://github.com/codelion/openevolve) - The evolutionary framework
- [PostgreSQL](https://www.postgresql.org/) - The database being optimized
- [TPC-H](http://www.tpc.org/tpch/) and [TPC-C](http://www.tpc.org/tpcc/) - The benchmark standards
