# WAL Recovery Optimization Guide

This guide categorizes files relevant for optimizing PostgreSQL WAL recovery, organized by performance impact vs correctness requirements.

## Core Recovery Pipeline

### **Critical Performance Files** 🔥

These files control the main performance bottlenecks in recovery:

#### 1. **WAL Reading & Prefetching** (Highest Performance Impact)
- **`src/backend/access/transam/xlogprefetcher.c`** ⭐⭐⭐
  - **Purpose**: Prefetches blocks referenced in future WAL records to hide I/O latency
  - **Optimization opportunities**:
    - Look-ahead distance tuning (`XLOGPREFETCHER_DISTANCE_MULTIPLIER`)
    - IO concurrency management (`LsnReadQueue`)
    - Sequential window size (`XLOGPREFETCHER_SEQ_WINDOW_SIZE`)
  - **Key functions**: `XLogPrefetcherReadRecord()`, `XLogPrefetchReconfigure()`
  - **Related GUCs**: `recovery_prefetch`, `maintenance_io_concurrency`, `wal_decode_buffer_size`

- **`src/backend/access/transam/xlogreader.c`** ⭐⭐⭐
  - **Purpose**: Low-level WAL record parsing and decoding
  - **Optimization opportunities**:
    - Decode buffer size management (`DEFAULT_DECODE_BUFFER_SIZE`)
    - Oversized record handling
    - Page read batching
  - **Key functions**: `XLogReadRecord()`, `XLogDecodeNextRecord()`, `ReadPageInternal()`

- **`src/backend/access/transam/xlogrecovery.c`** ⭐⭐⭐
  - **Purpose**: Main recovery loop and orchestration
  - **Optimization opportunities**:
    - Main redo loop optimization (lines 1761-1854)
    - Record reading batching
    - Progress reporting overhead
  - **Key functions**: `PerformWalRecovery()`, `ReadRecord()`, `ApplyWalRecord()`

#### 2. **Buffer Management During Recovery**
- **`src/backend/access/transam/xlogutils.c`** ⭐⭐
  - **Purpose**: Buffer reading and management for redo operations
  - **Optimization opportunities**:
    - `XLogReadBufferForRedo()` - fast path optimizations
    - Recent buffer hint caching (`ReadRecentBuffer()`)
    - Buffer pool efficiency
  - **Key functions**: `XLogReadBufferForRedo()`, `XLogReadBufferExtended()`

- **`src/backend/storage/buffer/bufmgr.c`** ⭐⭐
  - **Purpose**: Shared buffer pool management
  - **Optimization opportunities**:
    - Buffer allocation strategies during recovery
    - Pin/unpin patterns
    - Buffer replacement policy tuning
  - **Key functions**: `ReadBufferWithoutRelcache()`, `PrefetchBuffer()`

#### 3. **Resource Manager Redo Routines** (Per-AM Performance)
- **`src/backend/access/heap/heapam_xlog.c`** ⭐⭐
  - **Purpose**: Heap table WAL redo routines
  - **Optimization opportunities**:
    - Bulk operations batching
    - Tuple reconstruction efficiency
    - Page layout optimizations
  - **Key functions**: `heap_xlog_*()` functions

- **`src/backend/access/nbtree/nbtxlog.c`** ⭐⭐
  - **Purpose**: B-tree index WAL redo routines
  - **Optimization opportunities**:
    - Page split optimization
    - Key reconstruction
    - Index page operations
  - **Key functions**: `btree_redo()`, `btree_xlog_*()` functions

- **`src/backend/access/gin/ginxlog.c`** ⭐
  - **Purpose**: GIN index redo routines

- **`src/backend/access/gist/gistxlog.c`** ⭐
  - **Purpose**: GiST index redo routines

- **Other AM-specific redo files** (SP-GiST, BRIN, hash, etc.)

### **Critical Correctness Files** 🛡️

These files ensure recovery correctness - **modify with extreme caution**:

#### 1. **Consistency Checking**
- **`src/backend/access/transam/xlogrecovery.c`** (lines 2485-2620) ⚠️
  - **Purpose**: Verifies backup pages match replayed pages
  - **Correctness critical**: `verifyBackupPageConsistency()`
  - **Optimization**: Can be disabled for performance (`wal_consistency_checking` GUC)

- **`src/backend/access/transam/xloginsert.c`** ⚠️
  - **Purpose**: WAL record generation with consistency flags
  - **Correctness critical**: Consistency check flag setting

#### 2. **Invalid Page Tracking**
- **`src/backend/access/transam/xlogutils.c`** (lines 65-260) ⚠️
  - **Purpose**: Tracks references to invalid/non-existent pages
  - **Correctness critical**: `report_invalid_page()`, `log_invalid_page()`
  - **Optimization**: Hash table management efficiency

#### 3. **Recovery State Management**
- **`src/backend/access/transam/xlogrecovery.c`** (lines 1929-2060) ⚠️
  - **Purpose**: Single WAL record application logic
  - **Correctness critical**: `ApplyWalRecord()`, transaction ID advancement, timeline handling
  - **Key invariants**: LSN tracking, transaction state

- **`src/backend/access/transam/xlog.c`** (lines 5480-6200) ⚠️
  - **Purpose**: Startup orchestration and checkpoint handling
  - **Correctness critical**: `StartupXLOG()`, checkpoint processing, control file updates

#### 4. **Hot Standby Conflict Resolution**
- **`src/backend/storage/ipc/standby.c`** ⚠️
  - **Purpose**: Manages recovery conflicts with query backends
  - **Correctness critical**: Lock tracking, conflict resolution, deadlock detection
  - **Performance impact**: Can delay recovery but necessary for correctness
  - **Key functions**: `ResolveRecoveryConflictWithVirtualXIDs()`, `LogAccessExclusiveLocks()`

#### 5. **Transaction State Recovery**
- **`src/backend/access/transam/xact.c`** ⚠️
  - **Purpose**: Transaction commit/abort redo
  - **Correctness critical**: Transaction state reconstruction

- **`src/backend/access/transam/twophase.c`** ⚠️
  - **Purpose**: Two-phase commit recovery
  - **Correctness critical**: Prepared transaction state

#### 6. **Checkpoint and Timeline Handling**
- **`src/backend/access/transam/xlogrecovery.c`** (lines 500-650) ⚠️
  - **Purpose**: Recovery initialization and checkpoint location finding
  - **Correctness critical**: `InitWalRecovery()`, checkpoint record reading

### **Performance-Enabled Correctness Files** ⚡

Files that affect both performance and correctness:

- **`src/backend/access/transam/xlogarchive.c`** ⚡
  - **Purpose**: WAL archive fetching
  - **Performance**: Archive retrieval latency
  - **Correctness**: Must fetch correct WAL segments

- **`src/backend/access/transam/xlogwait.c`** ⚡
  - **Purpose**: Waiting for WAL during streaming replication
  - **Performance**: Wait time affects recovery latency
  - **Correctness**: Must wait for complete records

### **Orchestration Files** (Lower Optimization Priority)

- **`src/backend/postmaster/startup.c`**
  - **Purpose**: Startup process main loop
  - **Optimization**: Signal handling overhead

- **`src/backend/access/transam/rmgr.c`**
  - **Purpose**: Resource manager registration
  - **Optimization**: Dispatch overhead (minimal)

## Optimization Strategies by Category

### **High-Impact Performance Optimizations**

1. **WAL Prefetching** (`xlogprefetcher.c`)
   - Tune look-ahead distance based on storage latency
   - Optimize IO concurrency queues
   - Reduce redundant prefetches

2. **Decode Buffer Management** (`xlogreader.c`)
   - Increase `wal_decode_buffer_size` for large records
   - Optimize oversized record handling
   - Batch page reads

3. **Redo Loop Optimization** (`xlogrecovery.c`)
   - Reduce per-record overhead
   - Batch progress updates
   - Optimize signal checking frequency

4. **Buffer Pool Efficiency** (`xlogutils.c`, `bufmgr.c`)
   - Optimize buffer hint caching
   - Improve recent buffer tracking
   - Tune buffer replacement during recovery

### **Correctness-Critical Areas (Do Not Break)**

1. **Transaction ID Tracking** (`xlogrecovery.c:1944`)
   - Must advance correctly: `AdvanceNextFullTransactionIdPastXid()`
   - Timeline switching must be atomic
   - LSN tracking must be accurate

2. **Page Consistency** (`xlogrecovery.c:2485-2620`)
   - Backup page verification logic
   - Mask function application
   - Page LSN comparisons

3. **Invalid Page Tracking** (`xlogutils.c:65-260`)
   - Must track all invalid page references
   - Must verify drops/truncates occur

4. **Hot Standby Coordination** (`standby.c`)
   - Lock conflict resolution
   - Snapshot isolation guarantees
   - Deadlock detection

## Configuration Parameters for Optimization

### Performance Tuning
- `recovery_prefetch` - Enable/disable prefetching
- `maintenance_io_concurrency` - IO queue depth for prefetching
- `wal_decode_buffer_size` - Decode buffer size
- `recovery_min_apply_delay` - Delay recovery (for testing)

### Correctness (Usually Keep Enabled)
- `wal_consistency_checking` - Consistency verification (expensive but safe)
- `ignore_invalid_pages` - Skip invalid pages (risky)

## Testing Recommendations

1. **Performance Testing**
   - Measure recovery time with large WAL volumes
   - Profile CPU and I/O during recovery
   - Test with different workload patterns

2. **Correctness Testing**
   - Run full test suite after any changes
   - Test crash recovery scenarios
   - Test hot standby conflict scenarios
   - Test timeline switching

## File Modification Risk Assessment

### ✅ **Safe to Optimize** (Performance-focused)
- `xlogprefetcher.c` - Prefetching heuristics
- `xlogreader.c` - Decoding efficiency (not record structure)
- Buffer caching logic in `xlogutils.c`

### ⚠️ **High Risk** (Correctness-critical)
- `ApplyWalRecord()` in `xlogrecovery.c`
- Transaction ID advancement logic
- Consistency checking code
- Timeline switching logic
- Hot standby conflict resolution

### 🔄 **Medium Risk** (Performance + Correctness)
- Record reading logic
- Buffer allocation during recovery
- Resource manager redo routines (AM-specific)

## Key Metrics to Monitor

- **Recovery throughput**: Records/second or MB/second
- **I/O wait time**: Time spent waiting for WAL pages/blocks
- **CPU utilization**: Per-record processing overhead
- **Buffer pool hit rate**: Effectiveness of prefetching
- **Checkpoint completion time**: End-of-recovery checkpoint

## References

- Main recovery loop: `xlogrecovery.c:1663-1924`
- Prefetching implementation: `xlogprefetcher.c`
- Buffer reading: `xlogutils.c:230-430`
- Consistency checking: `xlogrecovery.c:2485-2620`






