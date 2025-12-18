# Vectorized Top-K Peeling for PostgreSQL
**Author:** [Your Name / Gemini]
**Target Component:** `src/backend/utils/sort/tuplesort.c`
**Target Workload:** High-Throughput "Leaderboard" Queries (Top-K on Calculated/Derived Columns)

## 1. Executive Summary
This document proposes a novel optimization for `ORDER BY ... LIMIT N` queries in PostgreSQL (and similar row-store engines). 

Currently, PostgreSQL uses a **Binary Heap** (Priority Queue) to find the top $K$ rows. This requires $O(N \log K)$ comparisons. In a row-store, every comparison incurs a **cache miss** because the engine must dereference a `Tuple*` pointer to access the sort key (the "Payload").

**Vectorized Top-K Peeling** replaces the Heap with an **MSD Radix Select** (Bitwise Peeling) algorithm that operates **only** on PostgreSQL's "Abbreviated Keys" (8-byte integer proxies). By keeping the logic entirely in L1 cache and using AVX-512 SIMD instructions, we can identify the top $K$ candidates without touching the actual table data until the final result materialization step.

---

## 2. The Algorithm: Radix Select (Peeling)
The algorithm is a "Bitwise Filter" rather than a sort. It determines which rows belong in the Top $K$ by inspecting bits from Most Significant (MSB) to Least Significant (LSB).

**Complexity:** $O(N)$ (Linear scan), independent of $K$ for small $K$.

### Logic Flow
Assume we are finding the **Top K** (Max) values.
1.  **Load:** Read a vector of 64-bit keys (Abbreviated Keys).
2.  **Scan Bit:** Look at the current bit position $B$ (starting at 63).
3.  **Count:** Count how many keys have bit $B$ set to `1`. Let this be $C_{set}$.
4.  **Decision:**
    * **Case A ($C_{set} > K$):** The Top $K$ are entirely within the "1" bucket. 
        * *Action:* Discard all keys with bit `0`. Recurse on bit $B-1$.
    * **Case B ($C_{set} <= K$):** All keys with bit `1` are guaranteed to be in the result.
        * *Action:* Add all "1" keys to the result set. Update $K = K - C_{set}$. Discard the "1" bucket. Recurse on the "0" bucket with bit $B-1$.

---

## 3. Implementation Guide for PostgreSQL

### 3.1. Prerequisites & Location
You will work primarily in **`src/backend/utils/sort/tuplesort.c`**.

**Key Data Structures:**
* `Tuplesortstate`: The main state machine.
* `SortTuple`: The internal struct representing a row in the sort buffer.
    ```c
    typedef struct SortTuple {
        void       *tuple;          /* Pointer to the heavy external payload (HeapTuple) */
        Datum       datum1;         /* THE GOLD MINE: 8-byte Abbreviated Key */
        bool        isnull1;        /* Is the key NULL? */
        /* ... other fields ... */
    } SortTuple;
    ```
* **Abbreviated Keys:** PostgreSQL already generates `datum1` for types like `TEXT`, `UUID`, and numeric types. This optimization relies on `state->sortKeys->abbrev_converter` being active.

### 3.2. Integration Hook
Locate the function **`tuplesort_performsort`**.

**Current Logic:**
```c
/* Existing Postgres Code */
if (state->bounded) {
    /* Uses a heap */
    make_bounded_heap(state); 
    return;
}