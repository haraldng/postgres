# Cost Estimation Evolution Example

This example demonstrates how to use `openevolve_postgres` with OpenEvolve to evolve PostgreSQL's cost estimation functions, evaluated with the **TPC-H** (OLAP) benchmark.

## Files

```
cost_estimation/
├── config.yaml           # Which functions to evolve (cost_tuplesort, cost_seqscan)
├── evolution_config.yaml # OpenEvolve parameters, LLM settings, prompt engineering
├── initial_program.c     # Generated virtual multi-file (input to OpenEvolve)
├── run.sh               # One-command runner
├── run_openevolve.py    # Python wrapper that calls openevolve.cli
└── README.md            # This file
```

## Target Functions

This example targets two key cost estimation functions in the optimizer:

1. **`cost_tuplesort`**: Estimates CPU and I/O cost for sorting tuples
   - Tune I/O ratio for modern SSDs (current 75/25 seq/random is HDD-era)
   - Consider CPU cache effects for in-memory sorts
   - The LOG2 constant calculations may be optimizable

2. **`cost_seqscan`**: Estimates cost of sequential table scans
   - Account for OS prefetching on sequential reads
   - Consider buffer cache hit rate estimation
   - Modern NVMe drives have different characteristics than SATA SSDs

These functions directly impact query plan selection and are prime candidates
for optimization on modern hardware (SSDs, large caches).

## How It Works

### 1. The Config (`config.yaml`)

Defines which PostgreSQL functions to evolve:

```yaml
targets:
  - id: "cost_tuplesort"
    file: "src/backend/optimizer/path/costsize.c"
    function_name: "cost_tuplesort"
    optimization_hints:
      - "Tune I/O ratio for modern SSDs"
      
  - id: "cost_seqscan"
    file: "src/backend/optimizer/path/costsize.c"
    function_name: "cost_seqscan"
```

### 2. Generated Initial Program (`initial_program.c`)

The generator creates a "virtual multi-file" format that OpenEvolve can process:

```c
// === FILE: src/backend/optimizer/path/costsize.c ===
// === FUNCTION: cost_tuplesort ===
// Description: Estimates CPU and I/O cost for sorting tuples
// Hints: Tune I/O ratio for modern SSDs
static void
cost_tuplesort(Cost *startup_cost, Cost *run_cost,
               double tuples, int width, ...)
{
    // ... actual function body from PostgreSQL source ...
    
    /* Assume 3/4ths of accesses are sequential, 1/4th are not */
    *startup_cost += npageaccesses *
        (seq_page_cost * 0.75 + random_page_cost * 0.25);
    
    // ...
}
// === END FUNCTION ===

// === FILE: src/backend/optimizer/path/costsize.c ===  
// === FUNCTION: cost_seqscan ===
void
cost_seqscan(Path *path, PlannerInfo *root, ...)
{
    // ... function body ...
}
// === END FUNCTION ===
```

Key features:
- **File markers**: `// === FILE: path ===` indicates the source file
- **Function markers**: `// === FUNCTION: name ===` marks each function
- **Hints embedded**: Optimization hints guide the LLM
- **Context included**: Read-only constants shown for reference

### 3. Evolution Process

When OpenEvolve runs:

1. **LLM receives** the initial program with context
2. **LLM generates** SEARCH/REPLACE diffs:
   ```
   <<<<<<< SEARCH
       /* Assume 3/4ths of accesses are sequential, 1/4th are not */
       *startup_cost += npageaccesses *
           (seq_page_cost * 0.75 + random_page_cost * 0.25);
   =======
       /* EVOLVED: Adjusted for SSD I/O characteristics */
       double seq_ratio = (npages > 1000) ? 0.70 : 0.60;
       *startup_cost += npageaccesses *
           (seq_page_cost * seq_ratio + random_page_cost * (1.0 - seq_ratio));
   >>>>>>> REPLACE
   ```
3. **Evaluator parses** the evolved program, extracts changes
4. **Evaluator copies** the entire PostgreSQL source tree to a temp directory
5. **Evaluator applies** the SEARCH/REPLACE diffs to the copy
6. **Evaluator builds** PostgreSQL from scratch (`configure && make`)
7. **Evaluator runs** TPC-H queries against the freshly built instance
8. **Metrics returned**: `{combined_score: -5.2, query_1_time: 1.3, ...}`
9. **OpenEvolve evolves** population based on fitness (lower total query time = better)

This full cycle runs for every candidate. See the
[main README](../../README.md#how-it-works) for details on snapshots and
cascade evaluation.

## Prerequisites

Before running this example, set up TPC-H benchmark data:

```bash
export POSTGRES_SOURCE_DIR=/path/to/your/postgres
python3 ../../scripts/setup_tpch.py --postgres-source $POSTGRES_SOURCE_DIR
```

This builds PostgreSQL, loads TPC-H data, and creates a database snapshot
for fast iteration.

## Running the Example

```bash
# 1. Set API key
export OPENAI_API_KEY="your-api-key"

# 2. Generate initial program only (no evolution)
./run.sh --generate-only

# 3. Run quick evolution (syntax checks only, no benchmarks)
./run.sh --quick

# 4. Run full evolution with TPC-H benchmarks
./run.sh
```

### Running manually

```bash
export OPENAI_API_KEY="your-api-key"
export POSTGRES_EVOLUTION_CONFIG="$(pwd)/config.yaml"
export POSTGRES_BENCHMARK_CONFIG="$(pwd)/../../configs/benchmark_config.yaml"

python3 -m openevolve.cli \
    initial_program.c \
    ../../evaluator_wrapper.py \
    --config evolution_config.yaml \
    --iterations 10 \
    --output openevolve_output
```

## Expected Optimizations

The LLM might discover:

1. **SSD I/O Ratios**: Change `0.75/0.25` seq/random to `0.60/0.40` for SSDs
2. **Cache Awareness**: Add width-based penalties for cache misses
3. **Early Exits**: Skip expensive calculations for trivial cases
4. **Adaptive Thresholds**: Adjust constants based on data size

Example evolved code:
```c
// Original:
comparison_cost += 2.0 * cpu_operator_cost;

// Evolved:
/* EVOLVED: Add cache miss penalty for wide tuples */
double cache_factor = (width > 128) ? 1.15 : 1.0;
comparison_cost += 2.0 * cpu_operator_cost * cache_factor;
```

## Interpreting Results

After evolution, check `openevolve_output/best/`:

- `best_program.c` - The best evolved virtual program
- `best_program_info.json` - Metrics and metadata

The `combined_score` is `-query_time_sum`, so a score of `-5.2` means the
total time across all TPC-H queries was 5.2 seconds. Less negative = faster.

Compare the evolved functions to originals to see what changed:
```bash
diff -u initial_program.c openevolve_output/best/best_program.c
```
