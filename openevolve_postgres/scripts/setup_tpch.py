#!/usr/bin/env python3
"""
TPC-H Benchmark Setup for PostgreSQL Evolution

Sets up TPC-H benchmark data using the PostgreSQL we build ourselves.

Usage:
    python setup_tpch.py --postgres-source /path/to/postgres
    
Or set environment variable:
    export POSTGRES_SOURCE_DIR=/path/to/postgres
    python setup_tpch.py
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Configuration
WORKSPACE = Path("/tmp/pg_evolution_workspace")
TPCH_DIR = WORKSPACE / "tpch"
DATA_DIR = WORKSPACE / "tpch_data"
QUERIES_DIR = WORKSPACE / "tpch_queries"
PG_PORT = 5433  # Use different port to avoid conflicts

# Scale factor: 0.01 = ~10MB, 0.1 = ~100MB, 1 = 1GB
SCALE_FACTOR = float(os.environ.get("TPCH_SCALE", "0.1"))


def get_postgres_source():
    """Get PostgreSQL source directory from args or environment."""
    # First check command line args
    parser = argparse.ArgumentParser(description="Set up TPC-H benchmark")
    parser.add_argument("--postgres-source", default=None, 
                       help="Path to PostgreSQL source directory")
    parser.add_argument("--scale", type=float, default=SCALE_FACTOR,
                       help="TPC-H scale factor")
    args, _ = parser.parse_known_args()
    
    if args.postgres_source:
        return Path(args.postgres_source), args.scale
    
    # Check environment variable
    env_path = os.environ.get("POSTGRES_SOURCE_DIR")
    if env_path:
        return Path(env_path), args.scale
    
    # Try to find postgres in common locations
    candidates = [
        Path.cwd().parent,  # Parent of current directory
        Path.cwd(),         # Current directory
        Path.home() / "code" / "postgres",
        Path.home() / "postgres",
    ]
    
    for path in candidates:
        if (path / "src/backend/optimizer").exists():
            return path, args.scale
    
    print("ERROR: PostgreSQL source directory not found.")
    print("Please specify with --postgres-source or set POSTGRES_SOURCE_DIR")
    sys.exit(1)


def run_cmd(cmd, cwd=None, env=None, check=True):
    """Run a command and return output."""
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True
    )
    if check and result.returncode != 0:
        print(f"Command failed: {' '.join(cmd)}")
        print(f"stderr: {result.stderr}")
        raise RuntimeError(result.stderr)
    return result


def setup_directories():
    """Create necessary directories."""
    print("Setting up directories...")
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    QUERIES_DIR.mkdir(parents=True, exist_ok=True)


def download_tpch_tools():
    """Download and build TPC-H dbgen."""
    if (TPCH_DIR / "dbgen").exists():
        print("  ✓ TPC-H tools already exist")
        return
    
    print("Downloading TPC-H tools...")
    
    if TPCH_DIR.exists():
        shutil.rmtree(TPCH_DIR)
    
    # Clone tpch-dbgen
    run_cmd(["git", "clone", "https://github.com/electrum/tpch-dbgen.git", str(TPCH_DIR)])
    
    # Build
    print("Building dbgen...")
    run_cmd(["make", "-j4"], cwd=TPCH_DIR)
    
    print("  ✓ TPC-H tools ready")


def generate_data(scale_factor):
    """Generate TPC-H data files."""
    if (DATA_DIR / "lineitem.tbl").exists():
        print(f"  ✓ Data files already exist (scale={scale_factor})")
        return
    
    print(f"Generating TPC-H data (scale={scale_factor})...")
    
    # Generate data
    run_cmd(["./dbgen", "-s", str(scale_factor), "-f"], cwd=TPCH_DIR)
    
    # Move to data directory
    for tbl_file in TPCH_DIR.glob("*.tbl"):
        shutil.move(str(tbl_file), str(DATA_DIR / tbl_file.name))
    
    print("  ✓ Data generated:")
    for f in DATA_DIR.glob("*.tbl"):
        size = f.stat().st_size / 1024 / 1024
        print(f"    {f.name}: {size:.1f} MB")


def create_queries():
    """Create all 22 TPC-H query files."""
    print("Creating TPC-H query files...")
    
    queries = {
        "q1.sql": '''-- TPC-H Query 1: Pricing Summary Report
SELECT
    l_returnflag, l_linestatus,
    SUM(l_quantity) AS sum_qty,
    SUM(l_extendedprice) AS sum_base_price,
    SUM(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
    SUM(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
    AVG(l_quantity) AS avg_qty,
    AVG(l_extendedprice) AS avg_price,
    AVG(l_discount) AS avg_disc,
    COUNT(*) AS count_order
FROM lineitem
WHERE l_shipdate <= DATE '1998-12-01' - INTERVAL '90 day'
GROUP BY l_returnflag, l_linestatus
ORDER BY l_returnflag, l_linestatus;
''',
        "q2.sql": '''-- TPC-H Query 2: Minimum Cost Supplier
SELECT s_acctbal, s_name, n_name, p_partkey, p_mfgr, s_address, s_phone, s_comment
FROM part, supplier, partsupp, nation, region
WHERE p_partkey = ps_partkey AND s_suppkey = ps_suppkey
    AND p_size = 15 AND p_type LIKE '%BRASS'
    AND s_nationkey = n_nationkey AND n_regionkey = r_regionkey AND r_name = 'EUROPE'
    AND ps_supplycost = (
        SELECT MIN(ps_supplycost) FROM partsupp, supplier, nation, region
        WHERE p_partkey = ps_partkey AND s_suppkey = ps_suppkey
            AND s_nationkey = n_nationkey AND n_regionkey = r_regionkey AND r_name = 'EUROPE')
ORDER BY s_acctbal DESC, n_name, s_name, p_partkey LIMIT 100;
''',
        "q3.sql": '''-- TPC-H Query 3: Shipping Priority
SELECT l_orderkey, SUM(l_extendedprice * (1 - l_discount)) AS revenue, o_orderdate, o_shippriority
FROM customer, orders, lineitem
WHERE c_mktsegment = 'BUILDING' AND c_custkey = o_custkey AND l_orderkey = o_orderkey
    AND o_orderdate < DATE '1995-03-15' AND l_shipdate > DATE '1995-03-15'
GROUP BY l_orderkey, o_orderdate, o_shippriority
ORDER BY revenue DESC, o_orderdate LIMIT 10;
''',
        "q4.sql": '''-- TPC-H Query 4: Order Priority Checking
SELECT o_orderpriority, COUNT(*) AS order_count
FROM orders
WHERE o_orderdate >= DATE '1993-07-01' AND o_orderdate < DATE '1993-10-01'
    AND EXISTS (SELECT * FROM lineitem WHERE l_orderkey = o_orderkey AND l_commitdate < l_receiptdate)
GROUP BY o_orderpriority ORDER BY o_orderpriority;
''',
        "q5.sql": '''-- TPC-H Query 5: Local Supplier Volume
SELECT n_name, SUM(l_extendedprice * (1 - l_discount)) AS revenue
FROM customer, orders, lineitem, supplier, nation, region
WHERE c_custkey = o_custkey AND l_orderkey = o_orderkey AND l_suppkey = s_suppkey
    AND c_nationkey = s_nationkey AND s_nationkey = n_nationkey AND n_regionkey = r_regionkey
    AND r_name = 'ASIA' AND o_orderdate >= DATE '1994-01-01' AND o_orderdate < DATE '1995-01-01'
GROUP BY n_name ORDER BY revenue DESC;
''',
        "q6.sql": '''-- TPC-H Query 6: Forecasting Revenue Change
SELECT SUM(l_extendedprice * l_discount) AS revenue
FROM lineitem
WHERE l_shipdate >= DATE '1994-01-01' AND l_shipdate < DATE '1995-01-01'
    AND l_discount BETWEEN 0.05 AND 0.07 AND l_quantity < 24;
''',
        "q7.sql": '''-- TPC-H Query 7: Volume Shipping
SELECT supp_nation, cust_nation, l_year, SUM(volume) AS revenue
FROM (SELECT n1.n_name AS supp_nation, n2.n_name AS cust_nation,
        EXTRACT(YEAR FROM l_shipdate) AS l_year, l_extendedprice * (1 - l_discount) AS volume
    FROM supplier, lineitem, orders, customer, nation n1, nation n2
    WHERE s_suppkey = l_suppkey AND o_orderkey = l_orderkey AND c_custkey = o_custkey
        AND s_nationkey = n1.n_nationkey AND c_nationkey = n2.n_nationkey
        AND ((n1.n_name = 'FRANCE' AND n2.n_name = 'GERMANY') OR (n1.n_name = 'GERMANY' AND n2.n_name = 'FRANCE'))
        AND l_shipdate BETWEEN DATE '1995-01-01' AND DATE '1996-12-31') AS shipping
GROUP BY supp_nation, cust_nation, l_year ORDER BY supp_nation, cust_nation, l_year;
''',
        "q8.sql": '''-- TPC-H Query 8: National Market Share
SELECT o_year, SUM(CASE WHEN nation = 'BRAZIL' THEN volume ELSE 0 END) / SUM(volume) AS mkt_share
FROM (SELECT EXTRACT(YEAR FROM o_orderdate) AS o_year, l_extendedprice * (1 - l_discount) AS volume, n2.n_name AS nation
    FROM part, supplier, lineitem, orders, customer, nation n1, nation n2, region
    WHERE p_partkey = l_partkey AND s_suppkey = l_suppkey AND l_orderkey = o_orderkey
        AND o_custkey = c_custkey AND c_nationkey = n1.n_nationkey AND n1.n_regionkey = r_regionkey
        AND r_name = 'AMERICA' AND s_nationkey = n2.n_nationkey
        AND o_orderdate BETWEEN DATE '1995-01-01' AND DATE '1996-12-31' AND p_type = 'ECONOMY ANODIZED STEEL') AS all_nations
GROUP BY o_year ORDER BY o_year;
''',
        "q9.sql": '''-- TPC-H Query 9: Product Type Profit Measure
SELECT nation, o_year, SUM(amount) AS sum_profit
FROM (SELECT n_name AS nation, EXTRACT(YEAR FROM o_orderdate) AS o_year,
        l_extendedprice * (1 - l_discount) - ps_supplycost * l_quantity AS amount
    FROM part, supplier, lineitem, partsupp, orders, nation
    WHERE s_suppkey = l_suppkey AND ps_suppkey = l_suppkey AND ps_partkey = l_partkey
        AND p_partkey = l_partkey AND o_orderkey = l_orderkey AND s_nationkey = n_nationkey
        AND p_name LIKE '%green%') AS profit
GROUP BY nation, o_year ORDER BY nation, o_year DESC;
''',
        "q10.sql": '''-- TPC-H Query 10: Returned Item Reporting
SELECT c_custkey, c_name, SUM(l_extendedprice * (1 - l_discount)) AS revenue,
    c_acctbal, n_name, c_address, c_phone, c_comment
FROM customer, orders, lineitem, nation
WHERE c_custkey = o_custkey AND l_orderkey = o_orderkey
    AND o_orderdate >= DATE '1993-10-01' AND o_orderdate < DATE '1994-01-01'
    AND l_returnflag = 'R' AND c_nationkey = n_nationkey
GROUP BY c_custkey, c_name, c_acctbal, c_phone, n_name, c_address, c_comment
ORDER BY revenue DESC LIMIT 20;
''',
        "q11.sql": '''-- TPC-H Query 11: Important Stock Identification
SELECT ps_partkey, SUM(ps_supplycost * ps_availqty) AS value
FROM partsupp, supplier, nation
WHERE ps_suppkey = s_suppkey AND s_nationkey = n_nationkey AND n_name = 'GERMANY'
GROUP BY ps_partkey
HAVING SUM(ps_supplycost * ps_availqty) > (
    SELECT SUM(ps_supplycost * ps_availqty) * 0.0001
    FROM partsupp, supplier, nation WHERE ps_suppkey = s_suppkey AND s_nationkey = n_nationkey AND n_name = 'GERMANY')
ORDER BY value DESC;
''',
        "q12.sql": '''-- TPC-H Query 12: Shipping Modes and Order Priority
SELECT l_shipmode,
    SUM(CASE WHEN o_orderpriority = '1-URGENT' OR o_orderpriority = '2-HIGH' THEN 1 ELSE 0 END) AS high_line_count,
    SUM(CASE WHEN o_orderpriority <> '1-URGENT' AND o_orderpriority <> '2-HIGH' THEN 1 ELSE 0 END) AS low_line_count
FROM orders, lineitem
WHERE o_orderkey = l_orderkey AND l_shipmode IN ('MAIL', 'SHIP')
    AND l_commitdate < l_receiptdate AND l_shipdate < l_commitdate
    AND l_receiptdate >= DATE '1994-01-01' AND l_receiptdate < DATE '1995-01-01'
GROUP BY l_shipmode ORDER BY l_shipmode;
''',
        "q13.sql": '''-- TPC-H Query 13: Customer Distribution
SELECT c_count, COUNT(*) AS custdist
FROM (SELECT c_custkey, COUNT(o_orderkey) AS c_count
    FROM customer LEFT OUTER JOIN orders ON c_custkey = o_custkey AND o_comment NOT LIKE '%special%requests%'
    GROUP BY c_custkey) AS c_orders
GROUP BY c_count ORDER BY custdist DESC, c_count DESC;
''',
        "q14.sql": '''-- TPC-H Query 14: Promotion Effect
SELECT 100.00 * SUM(CASE WHEN p_type LIKE 'PROMO%' THEN l_extendedprice * (1 - l_discount) ELSE 0 END) / SUM(l_extendedprice * (1 - l_discount)) AS promo_revenue
FROM lineitem, part
WHERE l_partkey = p_partkey AND l_shipdate >= DATE '1995-09-01' AND l_shipdate < DATE '1995-10-01';
''',
        "q15.sql": '''-- TPC-H Query 15: Top Supplier
WITH revenue AS (
    SELECT l_suppkey AS supplier_no, SUM(l_extendedprice * (1 - l_discount)) AS total_revenue
    FROM lineitem WHERE l_shipdate >= DATE '1996-01-01' AND l_shipdate < DATE '1996-04-01' GROUP BY l_suppkey)
SELECT s_suppkey, s_name, s_address, s_phone, total_revenue
FROM supplier, revenue WHERE s_suppkey = supplier_no AND total_revenue = (SELECT MAX(total_revenue) FROM revenue)
ORDER BY s_suppkey;
''',
        "q16.sql": '''-- TPC-H Query 16: Parts/Supplier Relationship
SELECT p_brand, p_type, p_size, COUNT(DISTINCT ps_suppkey) AS supplier_cnt
FROM partsupp, part
WHERE p_partkey = ps_partkey AND p_brand <> 'Brand#45' AND p_type NOT LIKE 'MEDIUM POLISHED%'
    AND p_size IN (49, 14, 23, 45, 19, 3, 36, 9)
    AND ps_suppkey NOT IN (SELECT s_suppkey FROM supplier WHERE s_comment LIKE '%Customer%Complaints%')
GROUP BY p_brand, p_type, p_size ORDER BY supplier_cnt DESC, p_brand, p_type, p_size;
''',
        "q17.sql": '''-- TPC-H Query 17: Small-Quantity-Order Revenue
SELECT SUM(l_extendedprice) / 7.0 AS avg_yearly
FROM lineitem, part
WHERE p_partkey = l_partkey AND p_brand = 'Brand#23' AND p_container = 'MED BOX'
    AND l_quantity < (SELECT 0.2 * AVG(l_quantity) FROM lineitem WHERE l_partkey = p_partkey);
''',
        "q18.sql": '''-- TPC-H Query 18: Large Volume Customer
SELECT c_name, c_custkey, o_orderkey, o_orderdate, o_totalprice, SUM(l_quantity)
FROM customer, orders, lineitem
WHERE o_orderkey IN (SELECT l_orderkey FROM lineitem GROUP BY l_orderkey HAVING SUM(l_quantity) > 300)
    AND c_custkey = o_custkey AND o_orderkey = l_orderkey
GROUP BY c_name, c_custkey, o_orderkey, o_orderdate, o_totalprice
ORDER BY o_totalprice DESC, o_orderdate LIMIT 100;
''',
        "q19.sql": '''-- TPC-H Query 19: Discounted Revenue
SELECT SUM(l_extendedprice * (1 - l_discount)) AS revenue
FROM lineitem, part
WHERE (p_partkey = l_partkey AND p_brand = 'Brand#12' AND p_container IN ('SM CASE', 'SM BOX', 'SM PACK', 'SM PKG')
    AND l_quantity >= 1 AND l_quantity <= 11 AND p_size BETWEEN 1 AND 5 AND l_shipmode IN ('AIR', 'AIR REG') AND l_shipinstruct = 'DELIVER IN PERSON')
  OR (p_partkey = l_partkey AND p_brand = 'Brand#23' AND p_container IN ('MED BAG', 'MED BOX', 'MED PKG', 'MED PACK')
    AND l_quantity >= 10 AND l_quantity <= 20 AND p_size BETWEEN 1 AND 10 AND l_shipmode IN ('AIR', 'AIR REG') AND l_shipinstruct = 'DELIVER IN PERSON')
  OR (p_partkey = l_partkey AND p_brand = 'Brand#34' AND p_container IN ('LG CASE', 'LG BOX', 'LG PACK', 'LG PKG')
    AND l_quantity >= 20 AND l_quantity <= 30 AND p_size BETWEEN 1 AND 15 AND l_shipmode IN ('AIR', 'AIR REG') AND l_shipinstruct = 'DELIVER IN PERSON');
''',
        "q20.sql": '''-- TPC-H Query 20: Potential Part Promotion
SELECT s_name, s_address FROM supplier, nation
WHERE s_suppkey IN (
    SELECT ps_suppkey FROM partsupp
    WHERE ps_partkey IN (SELECT p_partkey FROM part WHERE p_name LIKE 'forest%')
    AND ps_availqty > (SELECT 0.5 * SUM(l_quantity) FROM lineitem
        WHERE l_partkey = ps_partkey AND l_suppkey = ps_suppkey AND l_shipdate >= DATE '1994-01-01' AND l_shipdate < DATE '1995-01-01'))
    AND s_nationkey = n_nationkey AND n_name = 'CANADA'
ORDER BY s_name;
''',
        "q21.sql": '''-- TPC-H Query 21: Suppliers Who Kept Orders Waiting
SELECT s_name, COUNT(*) AS numwait
FROM supplier, lineitem l1, orders, nation
WHERE s_suppkey = l1.l_suppkey AND o_orderkey = l1.l_orderkey AND o_orderstatus = 'F'
    AND l1.l_receiptdate > l1.l_commitdate
    AND EXISTS (SELECT * FROM lineitem l2 WHERE l2.l_orderkey = l1.l_orderkey AND l2.l_suppkey <> l1.l_suppkey)
    AND NOT EXISTS (SELECT * FROM lineitem l3 WHERE l3.l_orderkey = l1.l_orderkey AND l3.l_suppkey <> l1.l_suppkey AND l3.l_receiptdate > l3.l_commitdate)
    AND s_nationkey = n_nationkey AND n_name = 'SAUDI ARABIA'
GROUP BY s_name ORDER BY numwait DESC, s_name LIMIT 100;
''',
        "q22.sql": '''-- TPC-H Query 22: Global Sales Opportunity
SELECT cntrycode, COUNT(*) AS numcust, SUM(c_acctbal) AS totacctbal
FROM (SELECT SUBSTRING(c_phone FROM 1 FOR 2) AS cntrycode, c_acctbal FROM customer
    WHERE SUBSTRING(c_phone FROM 1 FOR 2) IN ('13', '31', '23', '29', '30', '18', '17')
        AND c_acctbal > (SELECT AVG(c_acctbal) FROM customer WHERE c_acctbal > 0.00
            AND SUBSTRING(c_phone FROM 1 FOR 2) IN ('13', '31', '23', '29', '30', '18', '17'))
        AND NOT EXISTS (SELECT * FROM orders WHERE o_custkey = c_custkey)) AS custsale
GROUP BY cntrycode ORDER BY cntrycode;
''',
    }
    
    for name, content in queries.items():
        (QUERIES_DIR / name).write_text(content)
    
    print(f"  ✓ Created {len(queries)} query files in {QUERIES_DIR}")


def build_postgres(pg_source):
    """Build PostgreSQL if needed."""
    install_dir = WORKSPACE / "pg_install"
    
    if (install_dir / "bin" / "postgres").exists():
        print("  ✓ PostgreSQL already built")
        return install_dir
    
    print(f"Building PostgreSQL from {pg_source}...")
    
    # Configure
    run_cmd(
        ["./configure", f"--prefix={install_dir}", 
         "--without-icu", "--without-readline", "--without-zlib"],
        cwd=pg_source
    )
    
    # Build and install
    run_cmd(["make", "-j8"], cwd=pg_source)
    run_cmd(["make", "install"], cwd=pg_source)
    
    print(f"  ✓ PostgreSQL installed to {install_dir}")
    return install_dir


def setup_database(pg_install):
    """Initialize and load TPC-H data."""
    print("Setting up database...")
    
    pg_bin = pg_install / "bin"
    data_dir = WORKSPACE / "tpch_pgdata"
    
    # Set library path for macOS
    env = os.environ.copy()
    env["DYLD_LIBRARY_PATH"] = str(pg_install / "lib")
    env["LD_LIBRARY_PATH"] = str(pg_install / "lib")
    
    # Initialize if needed
    if not (data_dir / "PG_VERSION").exists():
        print("  Initializing database...")
        if data_dir.exists():
            shutil.rmtree(data_dir)
        run_cmd([str(pg_bin / "initdb"), "-D", str(data_dir)], env=env)
    
    # Start PostgreSQL
    print(f"  Starting PostgreSQL on port {PG_PORT}...")
    pg_process = subprocess.Popen(
        [str(pg_bin / "postgres"), "-D", str(data_dir), "-p", str(PG_PORT)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env
    )
    
    # Wait for it to be ready
    time.sleep(2)
    for _ in range(30):
        result = subprocess.run(
            [str(pg_bin / "pg_isready"), "-p", str(PG_PORT)],
            capture_output=True,
            env=env
        )
        if result.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("PostgreSQL failed to start")
    
    try:
        psql = str(pg_bin / "psql")
        
        # Create database
        print("  Creating tpch database...")
        subprocess.run([psql, "-p", str(PG_PORT), "-d", "postgres", 
                       "-c", "DROP DATABASE IF EXISTS tpch;"], 
                      capture_output=True, env=env)
        run_cmd([psql, "-p", str(PG_PORT), "-d", "postgres", 
                "-c", "CREATE DATABASE tpch;"], env=env)
        
        # Create schema
        print("  Creating schema...")
        schema = '''
        DROP TABLE IF EXISTS lineitem CASCADE;
        DROP TABLE IF EXISTS orders CASCADE;
        DROP TABLE IF EXISTS partsupp CASCADE;
        DROP TABLE IF EXISTS customer CASCADE;
        DROP TABLE IF EXISTS supplier CASCADE;
        DROP TABLE IF EXISTS part CASCADE;
        DROP TABLE IF EXISTS nation CASCADE;
        DROP TABLE IF EXISTS region CASCADE;

        CREATE TABLE region (
            r_regionkey INTEGER PRIMARY KEY,
            r_name CHAR(25) NOT NULL,
            r_comment VARCHAR(152)
        );

        CREATE TABLE nation (
            n_nationkey INTEGER PRIMARY KEY,
            n_name CHAR(25) NOT NULL,
            n_regionkey INTEGER NOT NULL,
            n_comment VARCHAR(152)
        );

        CREATE TABLE supplier (
            s_suppkey INTEGER PRIMARY KEY,
            s_name CHAR(25) NOT NULL,
            s_address VARCHAR(40) NOT NULL,
            s_nationkey INTEGER NOT NULL,
            s_phone CHAR(15) NOT NULL,
            s_acctbal DECIMAL(15,2) NOT NULL,
            s_comment VARCHAR(101)
        );

        CREATE TABLE part (
            p_partkey INTEGER PRIMARY KEY,
            p_name VARCHAR(55) NOT NULL,
            p_mfgr CHAR(25) NOT NULL,
            p_brand CHAR(10) NOT NULL,
            p_type VARCHAR(25) NOT NULL,
            p_size INTEGER NOT NULL,
            p_container CHAR(10) NOT NULL,
            p_retailprice DECIMAL(15,2) NOT NULL,
            p_comment VARCHAR(23)
        );

        CREATE TABLE partsupp (
            ps_partkey INTEGER NOT NULL,
            ps_suppkey INTEGER NOT NULL,
            ps_availqty INTEGER NOT NULL,
            ps_supplycost DECIMAL(15,2) NOT NULL,
            ps_comment VARCHAR(199),
            PRIMARY KEY (ps_partkey, ps_suppkey)
        );

        CREATE TABLE customer (
            c_custkey INTEGER PRIMARY KEY,
            c_name VARCHAR(25) NOT NULL,
            c_address VARCHAR(40) NOT NULL,
            c_nationkey INTEGER NOT NULL,
            c_phone CHAR(15) NOT NULL,
            c_acctbal DECIMAL(15,2) NOT NULL,
            c_mktsegment CHAR(10) NOT NULL,
            c_comment VARCHAR(117)
        );

        CREATE TABLE orders (
            o_orderkey INTEGER PRIMARY KEY,
            o_custkey INTEGER NOT NULL,
            o_orderstatus CHAR(1) NOT NULL,
            o_totalprice DECIMAL(15,2) NOT NULL,
            o_orderdate DATE NOT NULL,
            o_orderpriority CHAR(15) NOT NULL,
            o_clerk CHAR(15) NOT NULL,
            o_shippriority INTEGER NOT NULL,
            o_comment VARCHAR(79)
        );

        CREATE TABLE lineitem (
            l_orderkey INTEGER NOT NULL,
            l_partkey INTEGER NOT NULL,
            l_suppkey INTEGER NOT NULL,
            l_linenumber INTEGER NOT NULL,
            l_quantity DECIMAL(15,2) NOT NULL,
            l_extendedprice DECIMAL(15,2) NOT NULL,
            l_discount DECIMAL(15,2) NOT NULL,
            l_tax DECIMAL(15,2) NOT NULL,
            l_returnflag CHAR(1) NOT NULL,
            l_linestatus CHAR(1) NOT NULL,
            l_shipdate DATE NOT NULL,
            l_commitdate DATE NOT NULL,
            l_receiptdate DATE NOT NULL,
            l_shipinstruct CHAR(25) NOT NULL,
            l_shipmode CHAR(10) NOT NULL,
            l_comment VARCHAR(44),
            PRIMARY KEY (l_orderkey, l_linenumber)
        );
        '''
        
        # Write schema to temp file and execute
        schema_file = WORKSPACE / "schema.sql"
        schema_file.write_text(schema)
        run_cmd([psql, "-p", str(PG_PORT), "-d", "tpch", "-f", str(schema_file)], env=env)
        
        # Load data
        print("  Loading data...")
        tables = ['region', 'nation', 'supplier', 'part', 'partsupp', 'customer', 'orders', 'lineitem']
        
        for table in tables:
            tbl_file = DATA_DIR / f"{table}.tbl"
            if not tbl_file.exists():
                print(f"    Warning: {tbl_file} not found")
                continue
            
            print(f"    Loading {table}...")
            # Remove trailing | and load
            with open(tbl_file) as f:
                data = f.read().replace('|\n', '\n')
            
            temp_file = WORKSPACE / f"{table}_clean.csv"
            temp_file.write_text(data)
            
            run_cmd([
                psql, "-p", str(PG_PORT), "-d", "tpch",
                "-c", f"\\copy {table} FROM '{temp_file}' WITH (FORMAT csv, DELIMITER '|')"
            ], env=env)
        
        # Create indexes
        print("  Creating indexes...")
        indexes = '''
        CREATE INDEX idx_lineitem_shipdate ON lineitem(l_shipdate);
        CREATE INDEX idx_lineitem_orderkey ON lineitem(l_orderkey);
        CREATE INDEX idx_orders_orderdate ON orders(o_orderdate);
        CREATE INDEX idx_orders_custkey ON orders(o_custkey);
        CREATE INDEX idx_customer_nationkey ON customer(c_nationkey);
        ANALYZE;
        '''
        run_cmd([psql, "-p", str(PG_PORT), "-d", "tpch", "-c", indexes], env=env)
        
        # Show stats
        print("\n  Table row counts:")
        for table in tables:
            result = subprocess.run(
                [psql, "-p", str(PG_PORT), "-d", "tpch", "-t", 
                 "-c", f"SELECT COUNT(*) FROM {table};"],
                capture_output=True, text=True, env=env
            )
            count = result.stdout.strip()
            print(f"    {table}: {count} rows")
        
        # Test a query
        print("\n  Testing Q6...")
        start = time.time()
        run_cmd([psql, "-p", str(PG_PORT), "-d", "tpch", 
                "-f", str(QUERIES_DIR / "q6.sql")], env=env)
        elapsed = time.time() - start
        print(f"    Q6 completed in {elapsed:.2f}s")
        
        # Create snapshot
        print("\n  Creating snapshot...")
        snapshot_dir = WORKSPACE / "snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        
        # Checkpoint for clean state
        run_cmd([psql, "-p", str(PG_PORT), "-d", "tpch", "-c", "CHECKPOINT;"], env=env)
        
        # Stop PostgreSQL gracefully
        print("  Stopping PostgreSQL for snapshot...")
        run_cmd([str(pg_bin / "pg_ctl"), "stop", "-D", str(data_dir), "-m", "fast"], env=env)
        pg_process.wait(timeout=10)
        
        # Copy data directory
        shutil.copytree(data_dir, snapshot_dir)
        print(f"  ✓ Snapshot created at {snapshot_dir}")
        
    except Exception as e:
        pg_process.terminate()
        pg_process.wait(timeout=5)
        raise


def main():
    pg_source, scale_factor = get_postgres_source()
    
    print("=" * 50)
    print("TPC-H Benchmark Setup")
    print("=" * 50)
    print(f"PostgreSQL source: {pg_source}")
    print(f"Scale factor: {scale_factor} ({scale_factor * 1000:.0f} MB)")
    print(f"Workspace: {WORKSPACE}")
    print()
    
    setup_directories()
    download_tpch_tools()
    generate_data(scale_factor)
    create_queries()
    pg_install = build_postgres(pg_source)
    setup_database(pg_install)
    
    print()
    print("=" * 50)
    print("TPC-H Setup Complete!")
    print("=" * 50)
    print()
    print(f"Queries: {QUERIES_DIR}")
    print(f"Snapshot: {WORKSPACE}/snapshot")
    print()
    print("Update configs/benchmark_config.yaml:")
    print(f"  tpch.queries_dir: {QUERIES_DIR}")
    print(f"  database.snapshot_path: {WORKSPACE}/snapshot")


if __name__ == "__main__":
    main()

