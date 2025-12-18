#!/bin/bash
#
# TPC-H Benchmark Script for PostgreSQL built from source
# Usage: ./run_tpch_benchmark.sh [--rebuild] [--scale N] [--queries "1 3 5"]
#

set -e

# Configuration
PG_SOURCE_DIR="$HOME/code/postgres"
PG_INSTALL_DIR="$HOME/pg-tpch"
PG_DATA_DIR="$HOME/pg-tpch/data"
PG_PORT=5433  # Use different port to avoid conflict with system PostgreSQL
TPCH_DIR="$HOME/code/pg_tpch"
DBGEN_DIR="$TPCH_DIR/tpch-dbgen"
TPCH_DATA_DIR="$TPCH_DIR/dss/data"
SCALE_FACTOR=1
QUERIES="1 3 5 6 14 18"  # Sort-heavy queries by default
REBUILD=false
RELOAD_DATA=false
RESULTS_DIR="$PG_SOURCE_DIR/tpch_results"
REPEAT=1
SHOW_PROGRESS=false

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --rebuild)
            REBUILD=true
            shift
            ;;
        --reload)
            RELOAD_DATA=true
            shift
            ;;
        --scale)
            SCALE_FACTOR="$2"
            shift 2
            ;;
        --queries)
            QUERIES="$2"
            shift 2
            ;;
        --repeat)
            REPEAT="$2"
            shift 2
            ;;
        --progress|--watch-progress)
            SHOW_PROGRESS=true
            shift
            ;;
        --all-queries)
            QUERIES="1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22"
            shift
            ;;
        --help)
            echo "Usage: $0 [options]"
            echo "Options:"
            echo "  --rebuild       Force rebuild PostgreSQL from source"
            echo "  --reload        Force reload TPC-H data (drop and recreate)"
            echo "  --scale N       TPC-H scale factor (default: 1 = 1GB)"
            echo "                  Scale ~= GB of data: SF1=1GB, SF10=10GB, SF100=100GB"
            echo "                  Data is auto-generated if scale changes"
            echo "  --queries \"...\" Space-separated query numbers (default: \"1 3 5 6 14 18\")"
            echo "  --repeat N      Run each query N times (default: 1)"
            echo "  --progress      Show file-size progress (uses 'watch' if available)"
            echo "  --all-queries   Run all 22 TPC-H queries"
            echo ""
            echo "Examples:"
            echo "  $0                        # Run with SF=1, default queries"
            echo "  $0 --scale 10             # Run with 10GB dataset"
            echo "  $0 --scale 10 --repeat 3  # 10GB, run each query 3 times"
            echo "  $0 --all-queries          # Run all 22 TPC-H queries"
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Create results directory
mkdir -p "$RESULTS_DIR"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RESULT_FILE="$RESULTS_DIR/tpch_results_$TIMESTAMP.txt"

echo "========================================" | tee "$RESULT_FILE"
echo "TPC-H Benchmark Run: $(date)" | tee -a "$RESULT_FILE"
echo "Scale Factor: $SCALE_FACTOR" | tee -a "$RESULT_FILE"
echo "Queries: $QUERIES" | tee -a "$RESULT_FILE"
echo "Repeat per query: $REPEAT" | tee -a "$RESULT_FILE"
echo "========================================" | tee -a "$RESULT_FILE"

#############################################
# Step 0: Generate TPC-H data
#############################################
generate_tpch_data() {
    # Check if we need to regenerate data
    SCALE_MARKER="$TPCH_DATA_DIR/.scale_factor"
    CURRENT_SCALE=""
    if [ -f "$SCALE_MARKER" ]; then
        CURRENT_SCALE=$(cat "$SCALE_MARKER")
    fi
    
    if [ "$CURRENT_SCALE" = "$SCALE_FACTOR" ] && [ -f "$TPCH_DATA_DIR/lineitem.csv" ] && [ "$RELOAD_DATA" != true ]; then
        log_info "TPC-H data for SF=$SCALE_FACTOR already exists"
        return 0
    fi
    
    # Check dbgen exists
    if [ ! -x "$DBGEN_DIR/dbgen" ]; then
        log_error "dbgen not found at $DBGEN_DIR/dbgen"
        log_error "Please build it first: cd $DBGEN_DIR && make"
        exit 1
    fi
    
    log_info "Generating TPC-H data for scale factor $SCALE_FACTOR..."
    cd "$DBGEN_DIR"
    
    # Clean old data files
    rm -f *.tbl *.csv

    # Optional progress watcher (requires watch)
    PROGRESS_WATCH_PID=""
    if [ "$SHOW_PROGRESS" = true ] && command -v watch >/dev/null 2>&1; then
        log_info "Starting progress watcher (watching *.tbl sizes)..."
        watch -n5 "ls -lh $DBGEN_DIR/*.tbl" &
        PROGRESS_WATCH_PID=$!
    fi
    
    # Generate data
    ./dbgen -s "$SCALE_FACTOR" -f
    
    log_info "Converting to PostgreSQL CSV format..."
    for i in *.tbl; do
        sed 's/|$//' "$i" > "${i/tbl/csv}"
        echo "  Converted $i"
    done
    
    # Move to data directory
    mkdir -p "$TPCH_DATA_DIR"
    rm -f "$TPCH_DATA_DIR"/*.csv
    mv *.csv "$TPCH_DATA_DIR/"
    rm -f *.tbl
    
    # Create symlink for loader
    ln -sfn "$TPCH_DATA_DIR" /tmp/dss-data
    
    # Record scale factor
    echo "$SCALE_FACTOR" > "$SCALE_MARKER"
    
    # Stop progress watcher if running
    if [ -n "$PROGRESS_WATCH_PID" ]; then
        kill "$PROGRESS_WATCH_PID" >/dev/null 2>&1 || true
    fi
    
    log_success "TPC-H data generated for SF=$SCALE_FACTOR"
    
    # Show data sizes
    log_info "Data sizes:"
    ls -lh "$TPCH_DATA_DIR"/*.csv | awk '{print "  "$NF": "$5}'
}

#############################################
# Step 1: Build PostgreSQL from source
#############################################
build_postgres() {
    log_info "Building PostgreSQL from source..."
    cd "$PG_SOURCE_DIR"
    
    # Set up ICU paths for macOS Homebrew
    if [ -d "/opt/homebrew/opt/icu4c" ]; then
        export PKG_CONFIG_PATH="/opt/homebrew/opt/icu4c/lib/pkgconfig:$PKG_CONFIG_PATH"
        export LDFLAGS="-L/opt/homebrew/opt/icu4c/lib $LDFLAGS"
        export CPPFLAGS="-I/opt/homebrew/opt/icu4c/include $CPPFLAGS"
    fi
    
    # Configure if needed
    if [ ! -f "config.status" ] || [ "$REBUILD" = true ]; then
        log_info "Running configure..."
        ./configure --prefix="$PG_INSTALL_DIR" \
            --enable-debug \
            --enable-cassert \
            CFLAGS="-O2 -g"
    fi
    
    # Build
    log_info "Compiling (this may take a few minutes)..."
    if [ "$REBUILD" = true ]; then
        make -j$(sysctl -n hw.ncpu 2>/dev/null || nproc) clean
    fi
    make -j$(sysctl -n hw.ncpu 2>/dev/null || nproc)
    make install
    
    log_success "PostgreSQL built and installed to $PG_INSTALL_DIR"
}

#############################################
# Step 2: Initialize and start PostgreSQL
#############################################
start_postgres() {
    export PATH="$PG_INSTALL_DIR/bin:$PATH"
    export LD_LIBRARY_PATH="$PG_INSTALL_DIR/lib:$LD_LIBRARY_PATH"
    export DYLD_LIBRARY_PATH="$PG_INSTALL_DIR/lib:$DYLD_LIBRARY_PATH"
    
    # Stop any existing instance
    if [ -f "$PG_DATA_DIR/postmaster.pid" ]; then
        log_info "Stopping existing PostgreSQL instance..."
        "$PG_INSTALL_DIR/bin/pg_ctl" -D "$PG_DATA_DIR" stop -m fast 2>/dev/null || true
        sleep 2
    fi
    
    # Initialize if needed
    if [ ! -d "$PG_DATA_DIR" ]; then
        log_info "Initializing database cluster..."
        "$PG_INSTALL_DIR/bin/initdb" -D "$PG_DATA_DIR" --no-locale -E UTF8
        
        # Configure for benchmarking
        cat >> "$PG_DATA_DIR/postgresql.conf" << EOF

# Use different port to avoid conflict
port = $PG_PORT

# TPC-H benchmark settings
shared_buffers = 1GB
effective_cache_size = 3GB
maintenance_work_mem = 512MB
work_mem = 256MB
random_page_cost = 1.1
effective_io_concurrency = 200
max_parallel_workers_per_gather = 4
max_parallel_workers = 8
max_parallel_maintenance_workers = 4
EOF
        
        # Trust local connections
        echo "local all all trust" > "$PG_DATA_DIR/pg_hba.conf"
        echo "host all all 127.0.0.1/32 trust" >> "$PG_DATA_DIR/pg_hba.conf"
        echo "host all all ::1/128 trust" >> "$PG_DATA_DIR/pg_hba.conf"
    fi
    
    # Start PostgreSQL
    log_info "Starting PostgreSQL..."
    "$PG_INSTALL_DIR/bin/pg_ctl" -D "$PG_DATA_DIR" -l "$PG_DATA_DIR/logfile" start
    sleep 3
    
    # Verify it's running
    "$PG_INSTALL_DIR/bin/pg_isready" -h localhost -p $PG_PORT
    log_success "PostgreSQL is running on port $PG_PORT"
    
    # Show version
    "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT -c "SELECT version();" postgres | tee -a "$RESULT_FILE"
}

#############################################
# Step 3: Load TPC-H data
#############################################
load_tpch_data() {
    export PATH="$PG_INSTALL_DIR/bin:$PATH"
    
    # Check if database exists and has data for the right scale
    DB_SCALE_MARKER="$PG_DATA_DIR/.tpch_scale_factor"
    DB_SCALE=""
    if [ -f "$DB_SCALE_MARKER" ]; then
        DB_SCALE=$(cat "$DB_SCALE_MARKER")
    fi
    
    NEED_RELOAD=false
    if [ "$RELOAD_DATA" = true ]; then
        NEED_RELOAD=true
    elif [ "$DB_SCALE" != "$SCALE_FACTOR" ]; then
        log_info "Scale factor changed ($DB_SCALE -> $SCALE_FACTOR), reloading data..."
        NEED_RELOAD=true
    fi
    
    if "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT -lqt | cut -d \| -f 1 | grep -qw tpch; then
        if [ "$NEED_RELOAD" = true ]; then
            log_info "Dropping existing tpch database..."
            "$PG_INSTALL_DIR/bin/dropdb" -h localhost -p $PG_PORT tpch || true
        else
            ROW_COUNT=$("$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT -t -c "SELECT count(*) FROM lineitem;" tpch 2>/dev/null || echo "0")
            if [ "$ROW_COUNT" -gt 0 ]; then
                log_info "TPC-H database already loaded with $ROW_COUNT lineitem rows (SF=$DB_SCALE)"
                return 0
            fi
        fi
    fi
    
    log_info "Creating TPC-H database..."
    "$PG_INSTALL_DIR/bin/createdb" -h localhost -p $PG_PORT tpch 2>/dev/null || true
    
    log_info "Loading schema and data (this may take a few minutes for SF=$SCALE_FACTOR)..."
    # tpch-load.sql contains both CREATE TABLE and COPY commands
    "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT tpch -f "$TPCH_DIR/dss/tpch-load.sql"
    
    log_info "Creating indexes..."
    "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT tpch -f "$TPCH_DIR/dss/tpch-index.sql"
    
    log_info "Running VACUUM ANALYZE..."
    "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT tpch -c "VACUUM ANALYZE;"
    
    # Record loaded scale factor
    echo "$SCALE_FACTOR" > "$DB_SCALE_MARKER"
    
    log_success "TPC-H data loaded successfully (SF=$SCALE_FACTOR)"
}

#############################################
# Step 4: Run TPC-H queries
#############################################
run_queries() {
    export PATH="$PG_INSTALL_DIR/bin:$PATH"
    
    log_info "Running TPC-H queries..."
    echo "" >> "$RESULT_FILE"
    echo "========================================" >> "$RESULT_FILE"
    echo "Query Results" >> "$RESULT_FILE"
    echo "========================================" >> "$RESULT_FILE"
    
    # Warm up
    log_info "Warming up with a simple query..."
    "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT tpch -c "SELECT count(*) FROM lineitem;" > /dev/null
    
    for q in $QUERIES; do
        QUERY_FILE="$TPCH_DIR/dss/queries/${q}.sql"
        
        if [ ! -f "$QUERY_FILE" ]; then
            log_warn "Query file not found: $QUERY_FILE, skipping..."
            continue
        fi
        
        for run in $(seq 1 $REPEAT); do
            echo "" | tee -a "$RESULT_FILE"
            echo "----------------------------------------" | tee -a "$RESULT_FILE"
            echo "Query Q$q (run $run/$REPEAT)" | tee -a "$RESULT_FILE"
            echo "----------------------------------------" | tee -a "$RESULT_FILE"
            
            # Run with timing and EXPLAIN ANALYZE
            START_TIME=$(date +%s.%N)
            
            # First run EXPLAIN ANALYZE for detailed stats and capture output
            QTMP=$(mktemp)
            "$PG_INSTALL_DIR/bin/psql" -h localhost -p $PG_PORT tpch << EOF | tee -a "$RESULT_FILE" | tee "$QTMP" >/dev/null
\timing on
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
$(cat "$QUERY_FILE")
EOF
            
            END_TIME=$(date +%s.%N)
            ELAPSED=$(echo "$END_TIME - $START_TIME" | bc)
            PLANNING=$(grep "Planning Time" "$QTMP" | tail -1 | awk '{print $(NF-1)" "$NF}')
            EXECUTION=$(grep "Execution Time" "$QTMP" | tail -1 | awk '{print $(NF-1)" "$NF}')
            echo "Total elapsed: ${ELAPSED}s" | tee -a "$RESULT_FILE"
            echo "SUMMARY Q$q run=$run Planning=${PLANNING:-n/a} Execution=${EXECUTION:-n/a} Elapsed=${ELAPSED}s" | tee -a "$RESULT_FILE"
            rm -f "$QTMP"
        done
    done
    
    log_success "Benchmark complete! Results saved to: $RESULT_FILE"
}

#############################################
# Step 5: Summary
#############################################
print_summary() {
    echo "" | tee -a "$RESULT_FILE"
    echo "========================================" | tee -a "$RESULT_FILE"
    echo "Summary" | tee -a "$RESULT_FILE"
    echo "========================================" | tee -a "$RESULT_FILE"
    
    echo "Per-query timings:" | tee -a "$RESULT_FILE"
    grep "SUMMARY Q" "$RESULT_FILE" | tee -a "$RESULT_FILE"
    
    echo "" | tee -a "$RESULT_FILE"
    echo "Results saved to: $RESULT_FILE" | tee -a "$RESULT_FILE"
    echo "PostgreSQL data dir: $PG_DATA_DIR" | tee -a "$RESULT_FILE"
    echo "PostgreSQL port: $PG_PORT" | tee -a "$RESULT_FILE"
    echo "" | tee -a "$RESULT_FILE"
    echo "To connect manually:" | tee -a "$RESULT_FILE"
    echo "  $PG_INSTALL_DIR/bin/psql -h localhost -p $PG_PORT tpch" | tee -a "$RESULT_FILE"
}

#############################################
# Main execution
#############################################

# Check prerequisites
if [ ! -d "$PG_SOURCE_DIR/src" ]; then
    log_error "PostgreSQL source not found at $PG_SOURCE_DIR"
    exit 1
fi

if [ ! -d "$TPCH_DIR" ]; then
    log_error "pg_tpch not found at $TPCH_DIR"
    exit 1
fi

if [ ! -x "$DBGEN_DIR/dbgen" ]; then
    log_error "dbgen not found at $DBGEN_DIR/dbgen"
    log_error "Please build it first: cd $DBGEN_DIR && make"
    exit 1
fi

# Run benchmark steps
# Only rebuild if --rebuild specified or PostgreSQL not installed
if [ "$REBUILD" = true ] || [ ! -x "$PG_INSTALL_DIR/bin/postgres" ]; then
    build_postgres
else
    log_info "Using existing PostgreSQL installation at $PG_INSTALL_DIR"
    # Still need ICU paths for library loading
    if [ -d "/opt/homebrew/opt/icu4c" ]; then
        export LDFLAGS="-L/opt/homebrew/opt/icu4c/lib $LDFLAGS"
        export DYLD_LIBRARY_PATH="/opt/homebrew/opt/icu4c/lib:$DYLD_LIBRARY_PATH"
    fi
fi
generate_tpch_data
start_postgres
load_tpch_data
run_queries
print_summary

log_success "Done! Check $RESULT_FILE for full results."

