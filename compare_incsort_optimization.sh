#!/bin/bash
#
# A/B Comparison Script for Incremental Sort Optimization
# Compares ORIGINAL PostgreSQL vs MODIFIED version with adaptive batch sizing
#
# Usage: ./compare_incsort_optimization.sh [--scale N] [--queries "3 18"] [--repeat N]
#

set -e

PG_SOURCE_DIR="$HOME/code/postgres"
PG_INSTALL_DIR="$HOME/pg-tpch"
PG_DATA_DIR="$HOME/pg-tpch/data"
PG_PORT=5433
RESULTS_DIR="$PG_SOURCE_DIR/incsort_comparison"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

# Default settings - focus on LIMIT queries where optimization matters
SCALE_FACTOR="${SCALE_FACTOR:-1}"
QUERIES="${QUERIES:-3 18}"  # Q3 (LIMIT 10) and Q18 (LIMIT 100)
REPEAT="${REPEAT:-3}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

log() { echo -e "${BLUE}[COMPARE]${NC} $1"; }
success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; }
header() { echo -e "\n${BOLD}${CYAN}$1${NC}\n"; }

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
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
        --help)
            echo "Usage: $0 [options]"
            echo ""
            echo "A/B comparison of PostgreSQL incremental sort optimization."
            echo "Tests both ORIGINAL and MODIFIED versions using TPC-H queries."
            echo ""
            echo "Options:"
            echo "  --scale N       TPC-H scale factor (default: 1)"
            echo "  --queries \"...\" Query numbers to run (default: \"3 18\")"
            echo "  --repeat N      Runs per query (default: 3)"
            echo ""
            echo "Best queries for testing this optimization:"
            echo "  Q3  - ORDER BY revenue DESC, o_orderdate LIMIT 10"
            echo "  Q18 - ORDER BY o_totalprice DESC, o_orderdate LIMIT 100"
            echo ""
            echo "Example:"
            echo "  $0 --scale 1 --queries \"3 18\" --repeat 5"
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

mkdir -p "$RESULTS_DIR"
cd "$PG_SOURCE_DIR"

# Verify prerequisites
if [ ! -x "./run_tpch_benchmark.sh" ]; then
    error "run_tpch_benchmark.sh not found or not executable"
    exit 1
fi

if [ ! -f "src/backend/executor/nodeIncrementalSort.c" ]; then
    error "Not in PostgreSQL source directory"
    exit 1
fi

# Check for modifications
HAS_MODIFICATIONS=false
if ! git diff --quiet src/backend/executor/nodeIncrementalSort.c 2>/dev/null; then
    HAS_MODIFICATIONS=true
    log "✓ Detected modifications to nodeIncrementalSort.c"
    echo ""
    echo "Changes detected:"
    git diff --stat src/backend/executor/nodeIncrementalSort.c
    echo ""
else
    warn "No modifications detected in nodeIncrementalSort.c"
    warn "Apply the optimization first, or this will compare identical versions."
    read -p "Continue anyway? (y/n) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# Result files
ORIGINAL_FILE="$RESULTS_DIR/original_${TIMESTAMP}.txt"
MODIFIED_FILE="$RESULTS_DIR/modified_${TIMESTAMP}.txt"
REPORT_FILE="$RESULTS_DIR/comparison_report_${TIMESTAMP}.txt"

header "═══════════════════════════════════════════════════════════"
echo "   INCREMENTAL SORT OPTIMIZATION - A/B COMPARISON"
header "═══════════════════════════════════════════════════════════"
echo "Scale Factor:  $SCALE_FACTOR"
echo "Queries:       $QUERIES"
echo "Repeat:        $REPEAT times each"
echo "Results dir:   $RESULTS_DIR"
echo ""

#############################################
# Helper: Run benchmark and save results
#############################################
run_benchmark() {
    local version_name=$1
    local output_file=$2
    
    log "Running TPC-H benchmark for $version_name..."
    
    # Use the existing benchmark script
    ./run_tpch_benchmark.sh --rebuild --scale "$SCALE_FACTOR" --queries "$QUERIES" --repeat "$REPEAT"
    
    # Copy the most recent result
    local latest=$(ls -t "$PG_SOURCE_DIR/tpch_results"/tpch_results_*.txt 2>/dev/null | head -1)
    if [ -n "$latest" ]; then
        cp "$latest" "$output_file"
        log "Results saved to: $output_file"
    else
        error "No results found!"
        exit 1
    fi
}

#############################################
# Helper: Extract metrics from result file
#############################################
extract_metrics() {
    local file=$1
    local query=$2
    
    # Extract execution times for this query
    grep "SUMMARY Q$query " "$file" 2>/dev/null | while read line; do
        echo "$line" | grep -oE 'Execution=[0-9.]+' | cut -d= -f2
    done
}

extract_memory_usage() {
    local file=$1
    # Extract memory from Incremental Sort nodes
    grep -A3 "Incremental Sort" "$file" 2>/dev/null | grep -oE 'Memory: [0-9]+kB' | grep -oE '[0-9]+' | head -5
}

extract_sort_groups() {
    local file=$1
    # Extract Full-sort Groups count
    grep -oE 'Full-sort Groups: [0-9]+' "$file" 2>/dev/null | grep -oE '[0-9]+' | head -5
}

#############################################
# PHASE 1: Benchmark MODIFIED version
#############################################
header "PHASE 1: Benchmarking MODIFIED version (with optimization)"

run_benchmark "MODIFIED" "$MODIFIED_FILE"

#############################################
# PHASE 2: Stash changes, benchmark ORIGINAL
#############################################
header "PHASE 2: Benchmarking ORIGINAL version (without optimization)"

if [ "$HAS_MODIFICATIONS" = true ]; then
    log "Stashing modifications..."
    git stash push -m "incsort-optimization-$TIMESTAMP" src/backend/executor/nodeIncrementalSort.c
    
    run_benchmark "ORIGINAL" "$ORIGINAL_FILE"
    
    log "Restoring modifications..."
    git stash pop
    
    # Rebuild with optimization
    log "Rebuilding with optimization restored..."
    make -j$(sysctl -n hw.ncpu 2>/dev/null || nproc) -s
    make install -s
else
    # No modifications - just run again for comparison (will be same)
    run_benchmark "ORIGINAL" "$ORIGINAL_FILE"
fi

#############################################
# PHASE 3: Generate comparison report
#############################################
header "PHASE 3: Generating Comparison Report"

{
    echo "╔══════════════════════════════════════════════════════════════════╗"
    echo "║     INCREMENTAL SORT OPTIMIZATION - A/B COMPARISON REPORT        ║"
    echo "╚══════════════════════════════════════════════════════════════════╝"
    echo ""
    echo "Date:         $(date)"
    echo "Scale Factor: $SCALE_FACTOR"
    echo "Queries:      $QUERIES"  
    echo "Repeat:       $REPEAT runs per query"
    echo ""
    
    echo "┌──────────────────────────────────────────────────────────────────┐"
    echo "│                    EXECUTION TIME COMPARISON                      │"
    echo "└──────────────────────────────────────────────────────────────────┘"
    echo ""
    printf "%-8s │ %-15s │ %-15s │ %-10s │ %-12s\n" "Query" "Original (ms)" "Modified (ms)" "Speedup" "Improvement"
    echo "─────────┼─────────────────┼─────────────────┼────────────┼─────────────"
    
    for q in $QUERIES; do
        # Get all execution times
        ORIG_TIMES=$(extract_metrics "$ORIGINAL_FILE" "$q" | tr '\n' ' ')
        MOD_TIMES=$(extract_metrics "$MODIFIED_FILE" "$q" | tr '\n' ' ')
        
        if [ -n "$ORIG_TIMES" ] && [ -n "$MOD_TIMES" ]; then
            # Calculate averages
            ORIG_AVG=$(echo "$ORIG_TIMES" | awk '{sum=0; for(i=1;i<=NF;i++) sum+=$i; if(NF>0) print sum/NF; else print 0}')
            MOD_AVG=$(echo "$MOD_TIMES" | awk '{sum=0; for(i=1;i<=NF;i++) sum+=$i; if(NF>0) print sum/NF; else print 0}')
            
            # Calculate min/max for each
            ORIG_MIN=$(echo "$ORIG_TIMES" | awk '{min=$1; for(i=2;i<=NF;i++) if($i<min) min=$i; print min}')
            ORIG_MAX=$(echo "$ORIG_TIMES" | awk '{max=$1; for(i=2;i<=NF;i++) if($i>max) max=$i; print max}')
            MOD_MIN=$(echo "$MOD_TIMES" | awk '{min=$1; for(i=2;i<=NF;i++) if($i<min) min=$i; print min}')
            MOD_MAX=$(echo "$MOD_TIMES" | awk '{max=$1; for(i=2;i<=NF;i++) if($i>max) max=$i; print max}')
            
            if [ "$(echo "$MOD_AVG > 0" | bc -l 2>/dev/null || echo 0)" = "1" ]; then
                SPEEDUP=$(echo "scale=2; $ORIG_AVG / $MOD_AVG" | bc -l 2>/dev/null || echo "N/A")
                DIFF=$(echo "scale=1; $ORIG_AVG - $MOD_AVG" | bc -l 2>/dev/null || echo "0")
                PERCENT=$(echo "scale=1; ($ORIG_AVG - $MOD_AVG) / $ORIG_AVG * 100" | bc -l 2>/dev/null || echo "0")
                
                if [ "$(echo "$DIFF > 0" | bc -l 2>/dev/null || echo 0)" = "1" ]; then
                    RESULT="${PERCENT}% faster"
                elif [ "$(echo "$DIFF < 0" | bc -l 2>/dev/null || echo 0)" = "1" ]; then
                    RESULT="${PERCENT#-}% slower"
                else
                    RESULT="same"
                fi
                
                printf "Q%-7s │ %15.2f │ %15.2f │ %10sx │ %s\n" "$q" "$ORIG_AVG" "$MOD_AVG" "$SPEEDUP" "$RESULT"
            else
                printf "Q%-7s │ %15.2f │ %15s │ %10s │ %s\n" "$q" "$ORIG_AVG" "N/A" "N/A" "N/A"
            fi
        else
            printf "Q%-7s │ %15s │ %15s │ %10s │ %s\n" "$q" "N/A" "N/A" "N/A" "N/A"
        fi
    done
    
    echo ""
    echo "┌──────────────────────────────────────────────────────────────────┐"
    echo "│                    MEMORY USAGE COMPARISON                        │"
    echo "└──────────────────────────────────────────────────────────────────┘"
    echo ""
    echo "Incremental Sort node memory (from EXPLAIN ANALYZE):"
    echo ""
    
    ORIG_MEM=$(extract_memory_usage "$ORIGINAL_FILE" | head -1)
    MOD_MEM=$(extract_memory_usage "$MODIFIED_FILE" | head -1)
    
    echo "  Original: ${ORIG_MEM:-N/A} kB"
    echo "  Modified: ${MOD_MEM:-N/A} kB"
    
    if [ -n "$ORIG_MEM" ] && [ -n "$MOD_MEM" ] && [ "$ORIG_MEM" -gt 0 ]; then
        MEM_REDUCTION=$(echo "scale=1; (($ORIG_MEM - $MOD_MEM) / $ORIG_MEM) * 100" | bc -l 2>/dev/null || echo "N/A")
        echo "  Reduction: ${MEM_REDUCTION}%"
    fi
    
    echo ""
    echo "Full-sort Groups:"
    ORIG_GROUPS=$(extract_sort_groups "$ORIGINAL_FILE" | head -1)
    MOD_GROUPS=$(extract_sort_groups "$MODIFIED_FILE" | head -1)
    echo "  Original: ${ORIG_GROUPS:-N/A}"
    echo "  Modified: ${MOD_GROUPS:-N/A}"
    
    echo ""
    echo "┌──────────────────────────────────────────────────────────────────┐"
    echo "│                  DETAILED EXPLAIN OUTPUT                          │"
    echo "└──────────────────────────────────────────────────────────────────┘"
    echo ""
    echo "=== ORIGINAL Incremental Sort nodes ==="
    grep -B2 -A8 "Incremental Sort" "$ORIGINAL_FILE" 2>/dev/null | head -40 || echo "(none found)"
    echo ""
    echo "=== MODIFIED Incremental Sort nodes ==="
    grep -B2 -A8 "Incremental Sort" "$MODIFIED_FILE" 2>/dev/null | head -40 || echo "(none found)"
    
    echo ""
    echo "┌──────────────────────────────────────────────────────────────────┐"
    echo "│                         RAW SUMMARIES                             │"
    echo "└──────────────────────────────────────────────────────────────────┘"
    echo ""
    echo "=== ORIGINAL ==="
    grep "SUMMARY" "$ORIGINAL_FILE" 2>/dev/null || echo "(none)"
    echo ""
    echo "=== MODIFIED ==="
    grep "SUMMARY" "$MODIFIED_FILE" 2>/dev/null || echo "(none)"
    
    echo ""
    echo "┌──────────────────────────────────────────────────────────────────┐"
    echo "│                           FILES                                   │"
    echo "└──────────────────────────────────────────────────────────────────┘"
    echo ""
    echo "Original results: $ORIGINAL_FILE"
    echo "Modified results: $MODIFIED_FILE"
    echo "This report:      $REPORT_FILE"
    
} | tee "$REPORT_FILE"

#############################################
# Print summary to console
#############################################
header "═══════════════════════════════════════════════════════════"
echo "                    COMPARISON COMPLETE"
header "═══════════════════════════════════════════════════════════"

echo ""
echo "Key files:"
echo "  📄 Original results: $ORIGINAL_FILE"
echo "  📄 Modified results: $MODIFIED_FILE"  
echo "  📊 Comparison report: $REPORT_FILE"
echo ""
echo "Quick commands:"
echo "  # View the comparison report"
echo "  cat $REPORT_FILE"
echo ""
echo "  # Side-by-side diff of raw results"
echo "  diff -y --width=180 $ORIGINAL_FILE $MODIFIED_FILE | less"
echo ""
echo "  # View just Incremental Sort differences"
echo "  diff <(grep -A10 'Incremental Sort' $ORIGINAL_FILE) \\"
echo "       <(grep -A10 'Incremental Sort' $MODIFIED_FILE)"
echo ""

success "Done! Check the report above for performance comparison."
