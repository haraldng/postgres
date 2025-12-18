# PostgreSQL Sorting Algorithms Guide

This document explains how PostgreSQL handles `ORDER BY` queries and how the presence of `LIMIT` affects the sorting strategy.

## Overview

PostgreSQL uses multiple sorting algorithms depending on:
- **Data size** relative to available memory (`work_mem`)
- **Presence of LIMIT** clause
- **Data types** being sorted

## Sorting Algorithms

PostgreSQL implements **four distinct sorting methods**:

| Method | Use Case | Complexity | Memory |
|--------|----------|------------|--------|
| **Quicksort** | Small data, no LIMIT | O(N log N) | O(N) |
| **Top-N Heapsort** | Any size with small LIMIT | O(N log K) | O(K) |
| **External Sort** | Large data, single merge pass | O(N log N) + I/O | O(work_mem) |
| **External Merge** | Large data, multiple merge passes | O(N log N) + I/O | O(work_mem) |

These are defined as an enum in [`src/include/utils/tuplesort.h`](src/include/utils/tuplesort.h) (lines 76-83):

```c
typedef enum
{
    SORT_TYPE_STILL_IN_PROGRESS = 0,
    SORT_TYPE_TOP_N_HEAPSORT = 1 << 0,
    SORT_TYPE_QUICKSORT = 1 << 1,
    SORT_TYPE_EXTERNAL_SORT = 1 << 2,
    SORT_TYPE_EXTERNAL_MERGE = 1 << 3,
} TuplesortMethod;
```

---

## 1. Quicksort (In-Memory Sort)

### When Used
- All tuples fit within `work_mem`
- No LIMIT clause, or LIMIT is large relative to data

### Implementation Details

The core sorting logic is in [`src/backend/utils/sort/tuplesort.c`](src/backend/utils/sort/tuplesort.c).

From lines 9-12:
> *"This module works efficiently for both small and large amounts of data. Small amounts are sorted in-memory using qsort(). Large amounts are sorted using temporary files and a standard external sort algorithm."*

The quicksort implementation is based on **Bentley-McIlroy's "Engineering a Sort Function"** (1993), with PostgreSQL-specific optimizations. The template is in [`src/include/lib/sort_template.h`](src/include/lib/sort_template.h) (lines 112-127).

### Specialized Comparators

PostgreSQL generates specialized sort functions for common data types to maximize performance. From `tuplesort.c` (lines 2682-2704):

```c
if (state->base.sortKeys[0].comparator == ssup_datum_unsigned_cmp)
{
    qsort_tuple_unsigned(state->memtuples, state->memtupcount, state);
    return;
}
else if (state->base.sortKeys[0].comparator == ssup_datum_signed_cmp)
{
    qsort_tuple_signed(state->memtuples, state->memtupcount, state);
    return;
}
else if (state->base.sortKeys[0].comparator == ssup_datum_int32_cmp)
{
    qsort_tuple_int32(state->memtuples, state->memtupcount, state);
    return;
}
```

### Small Array Optimization

For arrays smaller than 7 elements, the algorithm falls back to **insertion sort** (more efficient due to lower overhead). See `sort_template.h` lines 312-319.

---

## 2. Top-N Heapsort (Bounded Sort with LIMIT)

### When Used
- Query has `ORDER BY ... LIMIT N`
- Input tuple count exceeds 2× the limit, OR
- Memory limit reached but enough tuples exist to satisfy the bound

### Why It's Faster

Instead of sorting all N tuples O(N log N), Top-N heapsort:
1. Maintains a **max-heap** of only K tuples (where K = LIMIT + OFFSET)
2. Processes each input tuple in O(log K) time
3. Total complexity: **O(N log K)** instead of O(N log N)
4. Memory usage: **O(K)** instead of O(N)

### Implementation

The bound is set via `tuplesort_set_bound()` in [`src/backend/utils/sort/tuplesort.c`](src/backend/utils/sort/tuplesort.c) (lines 833-874):

```c
void
tuplesort_set_bound(Tuplesortstate *state, int64 bound)
{
    /* Assert we're called before loading any tuples */
    Assert(state->status == TSS_INITIAL && state->memtupcount == 0);
    Assert(state->base.sortopt & TUPLESORT_ALLOWBOUNDED);
    
    state->bounded = true;
    state->bound = (int) bound;
    // ...
}
```

The executor sets this bound in [`src/backend/executor/nodeSort.c`](src/backend/executor/nodeSort.c) (lines 123-124):

```c
if (node->bounded)
    tuplesort_set_bound(tuplesortstate, node->bound);
```

### Switching to Bounded Heap

The switch happens during tuple insertion. From `tuplesort.c` (lines 1237-1248):

```c
/*
 * Check if it's time to switch over to a bounded heapsort. We do
 * so if the input tuple count exceeds twice the desired tuple
 * count (this is a heuristic for where heapsort becomes cheaper
 * than a quicksort), or if we've just filled workMem and have
 * enough tuples to meet the bound.
 */
if (state->bounded &&
    (state->memtupcount > state->bound * 2 ||
     (state->memtupcount > state->bound && LACKMEM(state))))
{
    make_bounded_heap(state);
    // ...
}
```

### Heap Operations

The bounded heap uses a **max-heap** (largest element at root) so that oversized elements can be efficiently discarded. From `tuplesort.c` (lines 2582-2594):

```c
/*
 * When working with a bounded heap, we want to keep the largest entry
 * at the root (array entry zero), instead of the smallest as in the normal
 * sort case.  This allows us to discard the largest entry cheaply.
 * Therefore, we temporarily reverse the sort direction.
 */
static void
make_bounded_heap(Tuplesortstate *state)
{
    // ...
    /* Reverse sort direction so largest entry will be at root */
    reversedirection(state);
    // ...
}
```

---

## 3. External Sort (Disk-Based)

### When Used
- Data exceeds `work_mem`
- Used for large datasets that cannot fit in memory

### Implementation

PostgreSQL uses a **balanced k-way merge** algorithm. From `tuplesort.c` (lines 14-24):

> *"The algorithm we use is a balanced k-way merge. Before PostgreSQL 15, we used the polyphase merge algorithm (Knuth's Algorithm 5.4.2D), but with modern hardware, a straightforward balanced merge is better."*

### Process

1. **Run Generation**: Sort chunks of data that fit in memory using quicksort
2. **Write to Tape**: Write sorted runs to "logical tapes" (temp files)
3. **Merge**: Merge runs using a heap to track the smallest element from each tape

From `tuplesort.c` (lines 2344-2358):

```c
/*
 * Sort all tuples accumulated within the allowed amount of memory for
 * this run using quicksort
 */
tuplesort_sort_memtuples(state);

// ... write tuples to tape ...
for (i = 0; i < memtupwrite; i++)
{
    SortTuple  *stup = &state->memtuples[i];
    WRITETUP(state, state->destTape, stup);
}
```

### Merge Order

The number of tapes used for merging is calculated based on available memory. From `tuplesort.c` (lines 1773-1817):

```c
int
tuplesort_merge_order(int64 allowedMem)
{
    int mOrder;
    
    mOrder = allowedMem / (2 * TAPE_BUFFER_OVERHEAD + MERGE_BUFFER_SIZE);
    
    mOrder = Max(mOrder, MINORDER);  // minimum 6
    mOrder = Min(mOrder, MAXORDER);  // maximum 500
    
    return mOrder;
}
```

---

## 4. Cost Estimation

The query planner estimates sort costs differently based on the expected algorithm. See [`src/backend/optimizer/path/costsize.c`](src/backend/optimizer/path/costsize.c) (lines 1904-1948):

### External Sort Cost
```c
if (output_bytes > sort_mem_bytes)
{
    /* Disk-based sort: N log2 N comparisons + disk I/O */
    *startup_cost = comparison_cost * tuples * LOG2(tuples);
    // ... add disk access costs ...
}
```

### Top-N Heapsort Cost
```c
else if (tuples > 2 * output_tuples || input_bytes > sort_mem_bytes)
{
    /*
     * We'll use a bounded heap-sort keeping just K tuples in memory, for
     * a total number of tuple comparisons of N log2 K
     */
    *startup_cost = comparison_cost * tuples * LOG2(2.0 * output_tuples);
}
```

### Quicksort Cost
```c
else
{
    /* Plain quicksort on all input tuples */
    *startup_cost = comparison_cost * tuples * LOG2(tuples);
}
```

---

## Key Source Files

| File | Purpose |
|------|---------|
| [`src/backend/utils/sort/tuplesort.c`](src/backend/utils/sort/tuplesort.c) | Core sorting implementation |
| [`src/include/utils/tuplesort.h`](src/include/utils/tuplesort.h) | Public API and type definitions |
| [`src/include/lib/sort_template.h`](src/include/lib/sort_template.h) | Quicksort template (Bentley-McIlroy) |
| [`src/backend/executor/nodeSort.c`](src/backend/executor/nodeSort.c) | Sort executor node |
| [`src/backend/optimizer/path/costsize.c`](src/backend/optimizer/path/costsize.c) | Cost estimation for sort paths |
| [`src/backend/utils/sort/logtape.c`](src/backend/utils/sort/logtape.c) | Logical tape implementation for external sort |

---

## Practical Examples

### Example 1: Small Table, No LIMIT
```sql
SELECT * FROM small_table ORDER BY id;
-- Uses: Quicksort (if fits in work_mem)
```

### Example 2: Large Table with Small LIMIT
```sql
SELECT * FROM large_table ORDER BY created_at DESC LIMIT 10;
-- Uses: Top-N Heapsort
-- Only keeps 10 tuples in memory, processes all rows in O(N log 10)
```

### Example 3: Large Table, No LIMIT
```sql
SELECT * FROM large_table ORDER BY id;
-- Uses: External Sort/Merge (if exceeds work_mem)
-- Creates sorted runs on disk, then merges them
```

### Viewing Sort Method in EXPLAIN

```sql
EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM table ORDER BY col LIMIT 10;
```

Output will show:
- `Sort Method: top-N heapsort` - bounded sort was used
- `Sort Method: quicksort` - in-memory quicksort
- `Sort Method: external sort` - single-pass disk sort
- `Sort Method: external merge` - multi-pass disk sort

---

## Configuration Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `work_mem` | 4MB | Memory for sort operations before spilling to disk |
| `trace_sort` | off | Enable detailed sort logging (DEBUG level) |

---

## Summary

PostgreSQL intelligently selects sorting algorithms:

1. **With LIMIT**: Top-N heapsort provides O(N log K) performance and O(K) memory
2. **Without LIMIT, small data**: Quicksort with specialized comparators
3. **Without LIMIT, large data**: External merge sort with balanced k-way merge

The key optimization is that **LIMIT transforms an O(N log N) sort into an O(N log K) bounded heap operation**, which can be dramatically faster when K << N.

