-- Direct test of Incremental Sort optimization
-- This query is designed to USE Incremental Sort

\echo '============================================='
\echo 'Testing Incremental Sort Optimization'
\echo '============================================='

-- Disable parallel to make plans deterministic
SET max_parallel_workers_per_gather = 0;

-- Create test table with known distribution
DROP TABLE IF EXISTS incsort_test;

CREATE TABLE incsort_test (
    prefix_key INTEGER,      -- Already sorted (will be index scan)
    sort_key NUMERIC,        -- Need to sort this
    payload TEXT
);

-- Insert 100K rows: 1000 distinct prefix values, ~100 rows each
INSERT INTO incsort_test
SELECT 
    (g / 100) as prefix_key,
    random() * 10000 as sort_key,
    repeat('x', 50) as payload
FROM generate_series(1, 100000) g;

-- Create index on prefix_key to enable presorted input
CREATE INDEX idx_incsort_prefix ON incsort_test(prefix_key);

ANALYZE incsort_test;

\echo ''
\echo '=== Test 1: ORDER BY prefix, sort_key LIMIT 10 ==='
\echo 'This should use Incremental Sort with our optimization!'
\echo ''

EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 10;

\echo ''
\echo '=== Test 2: LIMIT 5 (smaller limit = bigger optimization impact) ==='
\echo ''

EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 5;

\echo ''
\echo '=== Test 3: LIMIT 50 ==='
\echo ''

EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 50;

\echo ''
\echo '=== Test 4: LIMIT 100 ==='
\echo ''

EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 100;

\echo ''
\echo '=== Test 5: No LIMIT (control - optimization should not affect this) ==='
\echo ''

EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT prefix_key, AVG(sort_key) as avg_val
FROM incsort_test
GROUP BY prefix_key
ORDER BY prefix_key
LIMIT 20;

\echo ''
\echo 'Look for "Incremental Sort" in the plans above.'
\echo 'Compare "Full-sort Groups" and "Memory" between ORIGINAL and MODIFIED.'
\echo ''



