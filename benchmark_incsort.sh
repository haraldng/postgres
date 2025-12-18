#!/bin/bash
# Benchmark script to compare original vs modified incremental sort
# Usage: ./benchmark_incsort.sh

set -e

PGDATA="${PGDATA:-/tmp/pgdata_bench}"
PGPORT="${PGPORT:-5433}"
RESULTS_DIR="./incsort_benchmark_results"
mkdir -p "$RESULTS_DIR"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log() { echo -e "${GREEN}[BENCH]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }

# Function to build PostgreSQL
build_postgres() {
    log "Building PostgreSQL..."
    make -j8 -s
    make install -s
}

# Function to initialize database if needed
init_db() {
    if [ ! -d "$PGDATA" ]; then
        log "Initializing database cluster at $PGDATA..."
        initdb -D "$PGDATA" --no-locale -E UTF8
        echo "port = $PGPORT" >> "$PGDATA/postgresql.conf"
        echo "shared_buffers = 256MB" >> "$PGDATA/postgresql.conf"
        echo "work_mem = 4MB" >> "$PGDATA/postgresql.conf"
    fi
}

# Function to start PostgreSQL
start_postgres() {
    log "Starting PostgreSQL on port $PGPORT..."
    pg_ctl -D "$PGDATA" -l "$PGDATA/logfile" start -w
    sleep 2
}

# Function to stop PostgreSQL
stop_postgres() {
    log "Stopping PostgreSQL..."
    pg_ctl -D "$PGDATA" stop -m fast 2>/dev/null || true
    sleep 1
}

# Function to create test data
create_test_data() {
    log "Creating test data..."
    psql -p $PGPORT -d postgres <<'EOF'
-- Drop if exists
DROP TABLE IF EXISTS orders_test;
DROP TABLE IF EXISTS lineitem_test;

-- Create orders table (simulating TPC-H)
CREATE TABLE orders_test (
    o_orderkey BIGINT PRIMARY KEY,
    o_custkey BIGINT,
    o_orderstatus CHAR(1),
    o_totalprice DECIMAL(15,2),
    o_orderdate DATE,
    o_orderpriority CHAR(15),
    o_shippriority INTEGER
);

-- Create lineitem table
CREATE TABLE lineitem_test (
    l_orderkey BIGINT,
    l_partkey BIGINT,
    l_suppkey BIGINT,
    l_linenumber INTEGER,
    l_quantity DECIMAL(15,2),
    l_extendedprice DECIMAL(15,2),
    l_discount DECIMAL(15,2),
    l_tax DECIMAL(15,2),
    l_shipdate DATE,
    PRIMARY KEY (l_orderkey, l_linenumber)
);

-- Generate ~100K orders
INSERT INTO orders_test
SELECT 
    g as o_orderkey,
    (g % 10000) + 1 as o_custkey,
    CASE (g % 3) WHEN 0 THEN 'F' WHEN 1 THEN 'O' ELSE 'P' END as o_orderstatus,
    (random() * 500000)::decimal(15,2) as o_totalprice,
    '1992-01-01'::date + (random() * 2500)::int as o_orderdate,
    CASE (g % 5) 
        WHEN 0 THEN '1-URGENT' 
        WHEN 1 THEN '2-HIGH' 
        WHEN 2 THEN '3-MEDIUM'
        WHEN 3 THEN '4-NOT SPECIFIED'
        ELSE '5-LOW' 
    END as o_orderpriority,
    (g % 3) as o_shippriority
FROM generate_series(1, 100000) g;

-- Generate ~400K lineitems (avg 4 per order)
INSERT INTO lineitem_test
SELECT 
    (g / 4) + 1 as l_orderkey,
    (random() * 200000)::bigint as l_partkey,
    (random() * 10000)::bigint as l_suppkey,
    (g % 4) + 1 as l_linenumber,
    (random() * 50 + 1)::decimal(15,2) as l_quantity,
    (random() * 100000)::decimal(15,2) as l_extendedprice,
    (random() * 0.1)::decimal(15,2) as l_discount,
    (random() * 0.08)::decimal(15,2) as l_tax,
    '1992-01-01'::date + (random() * 2800)::int as l_shipdate
FROM generate_series(1, 400000) g;

-- Create index for incremental sort scenario
CREATE INDEX idx_lineitem_orderkey ON lineitem_test(l_orderkey);
CREATE INDEX idx_orders_orderkey ON orders_test(o_orderkey);

-- Analyze
ANALYZE orders_test;
ANALYZE lineitem_test;

\echo 'Test data created successfully'
EOF
}

# Function to run benchmark queries
run_benchmark() {
    local version_name=$1
    local output_file="$RESULTS_DIR/${version_name}_$(date +%Y%m%d_%H%M%S).txt"
    
    log "Running benchmark for: $version_name"
    log "Results will be saved to: $output_file"
    
    {
        echo "=========================================="
        echo "Benchmark: $version_name"
        echo "Date: $(date)"
        echo "=========================================="
        echo ""
        
        # Query 1: TPC-H Q3 style (LIMIT 10)
        echo "=== Query 1: Q3-style ORDER BY ... LIMIT 10 ==="
        for i in 1 2 3; do
            echo "--- Run $i ---"
            psql -p $PGPORT -d postgres <<'QUERY'
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT l.l_orderkey, 
       SUM(l.l_extendedprice * (1 - l.l_discount)) as revenue,
       o.o_orderdate, 
       o.o_shippriority
FROM orders_test o
JOIN lineitem_test l ON o.o_orderkey = l.l_orderkey
WHERE o.o_orderdate < '1995-03-15'
  AND l.l_shipdate > '1995-03-15'
GROUP BY l.l_orderkey, o.o_orderdate, o.o_shippriority
ORDER BY revenue DESC, o_orderdate
LIMIT 10;
QUERY
            echo ""
        done
        
        # Query 2: Larger LIMIT
        echo "=== Query 2: ORDER BY ... LIMIT 100 ==="
        for i in 1 2 3; do
            echo "--- Run $i ---"
            psql -p $PGPORT -d postgres <<'QUERY'
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT l.l_orderkey, 
       SUM(l.l_extendedprice * (1 - l.l_discount)) as revenue,
       o.o_orderdate
FROM orders_test o
JOIN lineitem_test l ON o.o_orderkey = l.l_orderkey
WHERE o.o_orderdate < '1995-06-15'
GROUP BY l.l_orderkey, o.o_orderdate
ORDER BY revenue DESC, o_orderdate
LIMIT 100;
QUERY
            echo ""
        done
        
        # Query 3: Very small LIMIT (where optimization shines)
        echo "=== Query 3: ORDER BY ... LIMIT 5 ==="
        for i in 1 2 3; do
            echo "--- Run $i ---"
            psql -p $PGPORT -d postgres <<'QUERY'
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT l.l_orderkey, 
       SUM(l.l_extendedprice) as total,
       o.o_orderdate
FROM orders_test o
JOIN lineitem_test l ON o.o_orderkey = l.l_orderkey
GROUP BY l.l_orderkey, o.o_orderdate
ORDER BY total DESC, o_orderdate
LIMIT 5;
QUERY
            echo ""
        done
        
        # Query 4: No LIMIT (should be unchanged)
        echo "=== Query 4: No LIMIT (control - should be same) ==="
        psql -p $PGPORT -d postgres <<'QUERY'
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT o_orderpriority, COUNT(*) as order_count
FROM orders_test
WHERE o_orderdate >= '1993-07-01' AND o_orderdate < '1993-10-01'
GROUP BY o_orderpriority
ORDER BY o_orderpriority;
QUERY
        
    } > "$output_file" 2>&1
    
    log "Results saved to: $output_file"
    
    # Extract key metrics
    echo ""
    echo "=== Key Metrics for $version_name ==="
    grep -E "(Execution Time|Sort Method|Memory|Incremental Sort)" "$output_file" | head -20
    echo ""
}

# Main execution
main() {
    log "PostgreSQL Incremental Sort Benchmark"
    log "======================================"
    
    # Check if we're in postgres source directory
    if [ ! -f "src/backend/executor/nodeIncrementalSort.c" ]; then
        echo "Error: Run this script from the PostgreSQL source root directory"
        exit 1
    fi
    
    # Stop any existing instance
    stop_postgres
    
    # Step 1: Benchmark MODIFIED version (current state)
    log "Step 1: Building and benchmarking MODIFIED version"
    build_postgres
    init_db
    start_postgres
    
    # Create test data only once
    if ! psql -p $PGPORT -d postgres -c "SELECT 1 FROM orders_test LIMIT 1" 2>/dev/null; then
        create_test_data
    fi
    
    run_benchmark "modified"
    stop_postgres
    
    # Step 2: Stash changes and benchmark ORIGINAL version
    log "Step 2: Stashing changes and building ORIGINAL version"
    git stash push -m "incsort-optimization" src/backend/executor/nodeIncrementalSort.c
    
    build_postgres
    start_postgres
    run_benchmark "original"
    stop_postgres
    
    # Step 3: Restore changes
    log "Step 3: Restoring modified version"
    git stash pop
    build_postgres
    
    # Step 4: Compare results
    log "Step 4: Comparison Summary"
    echo ""
    echo "=========================================="
    echo "COMPARISON SUMMARY"
    echo "=========================================="
    
    ORIG_FILE=$(ls -t "$RESULTS_DIR"/original_*.txt | head -1)
    MOD_FILE=$(ls -t "$RESULTS_DIR"/modified_*.txt | head -1)
    
    echo ""
    echo "Original version results: $ORIG_FILE"
    echo "Modified version results: $MOD_FILE"
    echo ""
    echo "To compare in detail:"
    echo "  diff $ORIG_FILE $MOD_FILE"
    echo ""
    echo "Or view side-by-side:"
    echo "  sdiff -w 200 $ORIG_FILE $MOD_FILE | less"
    echo ""
    
    log "Benchmark complete!"
}

main "$@"



