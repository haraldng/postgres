# TPC-C Optimization Example

This example demonstrates evolving PostgreSQL optimizer functions for **OLTP** (Online Transaction Processing) workloads using the TPC-C benchmark.

## Files

```
tpcc_optimization/
├── config.yaml           # Which functions to evolve (clamp_row_est, cost_seqscan)
├── evolution_config.yaml # OpenEvolve parameters, LLM settings, prompt engineering
├── initial_program.c     # Generated virtual multi-file (input to OpenEvolve)
├── run.sh               # One-command runner with setup, generate, and evolve
├── run_openevolve.py    # Python wrapper that calls openevolve.cli
└── README.md            # This file
```

## TPC-C Overview

TPC-C simulates a wholesale supplier with:
- **9 tables**: warehouse, district, customer, history, orders, order_line, new_order, item, stock
- **5 transaction types**:
  - New-Order (45%): Create a new order with 5-15 items
  - Payment (43%): Record a customer payment
  - Order-Status (4%): Query last order for a customer
  - Delivery (4%): Process pending deliveries
  - Stock-Level (4%): Check for low-stock items

**Key metric**: tpmC (New-Order transactions per minute)

## Target Functions

This example targets optimizer functions critical for OLTP performance:

1. **`clamp_row_est`** (~15 lines): Clamps row count estimates to sane values
   - Affects ALL row estimations in the planner
   - TPC-C often has small result sets (1-10 rows)
   - Point lookups should estimate exactly 1 row

2. **`cost_seqscan`** (~65 lines): Estimates cost of sequential table scans
   - TPC-C rarely uses seq scans (prefers indexes)
   - Making seq scan slightly more expensive favors index scans
   - Modern SSDs change the I/O cost model

## Why TPC-C Matters

TPC-C represents real-world OLTP workloads:
- High concurrency (many simultaneous users)
- Short transactions with quick response times
- Mix of reads and writes
- Index-heavy access patterns

Optimizing for TPC-C improves:
- E-commerce checkout systems
- Banking transaction processing
- Inventory management systems
- Any high-volume transactional application

## Quick Start

### 1. Set up TPC-C data

```bash
# Generate TPC-C data and create database snapshot
python3 ../../scripts/setup_tpcc.py --postgres-source $POSTGRES_SOURCE_DIR

# Or let run.sh do it automatically (it detects missing snapshots)
```

### 2. Run evolution

```bash
# Full run (sets up data if needed, generates initial program, runs evolution)
./run.sh

# Quick mode - skip benchmarks, only check syntax (for testing the pipeline)
./run.sh --quick

# Just generate initial_program.c without running evolution
./run.sh --generate-only

# Explicitly re-setup TPC-C data
./run.sh --setup
```

### 3. Run manually (if you want more control)

```bash
export OPENAI_API_KEY="your-api-key"
export POSTGRES_EVOLUTION_CONFIG="$(pwd)/config.yaml"
export POSTGRES_BENCHMARK_CONFIG="$(pwd)/../../configs/benchmark_config_tpcc.yaml"

python3 -m openevolve.cli \
    initial_program.c \
    ../../evaluator_wrapper.py \
    --config evolution_config.yaml \
    --iterations 10 \
    --output openevolve_output
```

### 4. Check results

Results are saved in `openevolve_output/`:
- `best/best_program.c`: Best evolved code
- `best/best_program_info.json`: Metrics including tpmC
- `logs/`: Detailed evolution logs

## Configuration

### `config.yaml`
Defines which functions to evolve and optimization hints. Also specifies
read-only context (cost constants) shown to the LLM for reference.

### `evolution_config.yaml`
OpenEvolve settings:
- LLM model selection and prompt engineering
- Population size and island count
- Cascade evaluation thresholds
- Mutation parameters

### `../../configs/benchmark_config_tpcc.yaml`
TPC-C benchmark settings:
- Number of warehouses
- Benchmark duration (default: 30s)
- Terminal count (default: 4)
- Database configuration (port, memory settings)
- Whether to use pgbench (simple) or full TPC-C (requires psycopg2)

## Understanding Results

### tpmC (Transactions Per Minute - C)
The primary metric. Higher is better.

Example output:
```
Iteration 5: tpm_c=1250.5, new_order_latency=12.3ms
```

### Transaction Latencies
Average latency per transaction type in milliseconds:
- Lower is better
- New-Order latency is most important (45% of workload)

### Improvement Strategies

The LLM might discover optimizations like:
- Better index page prefetch estimates for point lookups
- Reduced CPU cost assumptions for simple predicates
- Cache-aware cost adjustments for hot data
- SSD-optimized I/O cost ratios

## TPC-C vs TPC-H

| Aspect | TPC-C (OLTP) | TPC-H (OLAP) |
|--------|--------------|--------------|
| Transaction size | Small, frequent | Large, complex |
| Primary metric | tpmC | Query time |
| Access pattern | Point lookups | Full scans, joins |
| Concurrency | High | Low |
| Read/Write | Mixed | Read-heavy |
| Typical optimization | Index efficiency | Join ordering |

## Troubleshooting

### "psycopg2 not found"
```bash
pip install psycopg2-binary
```
Without psycopg2, the evaluator falls back to pgbench or direct SQL queries
instead of the full TPC-C transaction driver.

### "Database tpcc does not exist"
Run the setup script first:
```bash
python3 ../../scripts/setup_tpcc.py --postgres-source $POSTGRES_SOURCE_DIR
```
Or run `./run.sh --setup`.

### Low tpmC scores
- Increase `duration` in benchmark config for more stable measurements
- Reduce `terminals` if CPU-bound
- Ensure database is properly vacuumed/analyzed
