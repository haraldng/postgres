#!/usr/bin/env python3
"""
Benchmark Setup Script

One-time setup to prepare the benchmark environment:
1. Build base PostgreSQL
2. Create and load TPC-H database
3. Create a snapshot for fast iteration

Run once before starting evolution:
    python setup_benchmark.py

This creates a pre-loaded database snapshot that the evaluator
copies for each iteration (seconds instead of minutes).
"""

import os
import subprocess
import shutil
import time
import yaml
from pathlib import Path
from typing import Optional


class BenchmarkSetup:
    """Sets up benchmark environment for PostgreSQL evolution."""
    
    def __init__(self, config_path: str, postgres_source: str):
        """
        Initialize setup.
        
        Args:
            config_path: Path to benchmark_config.yaml
            postgres_source: Path to base PostgreSQL source
        """
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        
        self.postgres_source = Path(postgres_source)
        self.workspace = Path(self.config["execution"]["workspace"])
        self.workspace.mkdir(parents=True, exist_ok=True)
        
        # Paths for base installation
        self.base_install = self.workspace / "base_install"
        self.base_data = self.workspace / "base_data"
        self.snapshot_path = self.workspace / "snapshot"
    
    def setup_all(self) -> str:
        """
        Complete setup process.
        
        Returns:
            Path to the created snapshot
        """
        print("=" * 60)
        print("PostgreSQL Benchmark Setup")
        print("=" * 60)
        
        # Step 1: Build PostgreSQL
        print("\n[1/5] Building base PostgreSQL...")
        self.build_postgres()
        
        # Step 2: Initialize database
        print("\n[2/5] Initializing database...")
        self.init_database()
        
        # Step 3: Download/setup TPC-H tools
        print("\n[3/5] Setting up TPC-H...")
        self.setup_tpch()
        
        # Step 4: Load TPC-H data
        print("\n[4/5] Loading TPC-H data...")
        self.load_tpch_data()
        
        # Step 5: Create snapshot
        print("\n[5/5] Creating snapshot...")
        snapshot = self.create_snapshot()
        
        # Update config with snapshot path
        self.update_config_with_snapshot(snapshot)
        
        print("\n" + "=" * 60)
        print("SETUP COMPLETE!")
        print("=" * 60)
        print(f"\nSnapshot created at: {snapshot}")
        print(f"This path has been saved to benchmark_config.yaml")
        print("\nYou can now run the evolution pipeline.")
        
        return str(snapshot)
    
    def build_postgres(self):
        """Build base PostgreSQL."""
        build_config = self.config["build"]
        
        if self.base_install.exists():
            print(f"  Base install already exists at {self.base_install}")
            if getattr(self, 'force', False):
                print("  --force specified, rebuilding...")
                shutil.rmtree(self.base_install)
            else:
                try:
                    response = input("  Rebuild? [y/N]: ").strip().lower()
                    if response != 'y':
                        return
                    shutil.rmtree(self.base_install)
                except EOFError:
                    print("  Skipping (use --force to overwrite)")
                    return
        
        self.base_install.mkdir(parents=True, exist_ok=True)
        build_dir = self.workspace / "base_build"
        
        if build_config["system"] == "meson":
            self._build_with_meson(build_dir)
        else:
            self._build_with_make()
        
        print(f"  ✓ PostgreSQL built and installed to {self.base_install}")
    
    def _build_with_meson(self, build_dir: Path):
        """Build with Meson."""
        build_config = self.config["build"]
        
        # Clean build directory
        if build_dir.exists():
            shutil.rmtree(build_dir)
        
        # Configure
        print("  Running meson setup...")
        subprocess.run(
            [
                "meson", "setup",
                str(build_dir),
                str(self.postgres_source),
                f"--prefix={self.base_install}",
                f"--buildtype={build_config.get('build_type', 'release')}",
            ],
            check=True
        )
        
        # Build
        print("  Running meson compile...")
        subprocess.run(
            [
                "meson", "compile",
                "-C", str(build_dir),
                f"-j{build_config.get('parallel_jobs', 4)}"
            ],
            check=True
        )
        
        # Install
        print("  Running meson install...")
        subprocess.run(
            ["meson", "install", "-C", str(build_dir)],
            check=True
        )
    
    def _build_with_make(self):
        """Build with configure/make."""
        build_config = self.config["build"]
        
        # Configure
        print("  Running configure...")
        configure_args = ["./configure", f"--prefix={self.base_install}"]
        configure_args.extend(build_config.get("make", {}).get("configure_args", []))
        
        subprocess.run(configure_args, cwd=self.postgres_source, check=True)
        
        # Build
        print("  Running make...")
        subprocess.run(
            ["make", f"-j{build_config.get('parallel_jobs', 4)}"],
            cwd=self.postgres_source,
            check=True
        )
        
        # Install
        print("  Running make install...")
        subprocess.run(["make", "install"], cwd=self.postgres_source, check=True)
    
    def init_database(self):
        """Initialize PostgreSQL data directory."""
        if self.base_data.exists():
            print(f"  Data directory exists at {self.base_data}")
            if getattr(self, 'force', False):
                print("  --force specified, reinitializing...")
                shutil.rmtree(self.base_data)
            else:
                try:
                    response = input("  Reinitialize? [y/N]: ").strip().lower()
                    if response != 'y':
                        return
                    shutil.rmtree(self.base_data)
                except EOFError:
                    print("  Skipping (use --force to overwrite)")
                    return
        
        self.base_data.mkdir(parents=True, exist_ok=True)
        
        pg_bin = self.base_install / "bin"
        
        subprocess.run(
            [str(pg_bin / "initdb"), "-D", str(self.base_data)],
            check=True
        )
        
        # Write optimized config
        self._write_postgres_config()
        
        print(f"  ✓ Database initialized at {self.base_data}")
    
    def _write_postgres_config(self):
        """Write postgresql.conf with benchmark settings."""
        config_file = self.base_data / "postgresql.conf"
        db_config = self.config["database"]
        settings = db_config.get("postgresql_conf", {})
        
        with open(config_file, "a") as f:
            f.write("\n# Benchmark settings (auto-generated)\n")
            for key, value in settings.items():
                f.write(f"{key} = '{value}'\n")
            # Add port
            f.write(f"port = {db_config.get('port', 5433)}\n")
        
        print(f"  ✓ PostgreSQL config written")
    
    def setup_tpch(self):
        """Set up TPC-H tools and query files."""
        tpch_config = self.config["benchmark"]["tpch"]
        queries_dir = self.workspace / "tpch_queries"
        
        if queries_dir.exists() and list(queries_dir.glob("*.sql")):
            print(f"  TPC-H queries already exist at {queries_dir}")
            return
        
        queries_dir.mkdir(parents=True, exist_ok=True)
        
        # Create TPC-H query files
        # These are the standard TPC-H queries adapted for PostgreSQL
        self._create_tpch_queries(queries_dir)
        
        # Update config with queries directory
        print(f"  ✓ TPC-H queries created at {queries_dir}")
        
        # Save path to config
        self.config["benchmark"]["tpch"]["queries_dir"] = str(queries_dir)
    
    def _create_tpch_queries(self, queries_dir: Path):
        """Create TPC-H SQL query files."""
        # Standard TPC-H queries for PostgreSQL
        # These are simplified versions - full versions would come from dbgen
        
        queries = {
            1: """-- TPC-H Query 1: Pricing Summary Report
SELECT
    l_returnflag,
    l_linestatus,
    SUM(l_quantity) AS sum_qty,
    SUM(l_extendedprice) AS sum_base_price,
    SUM(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
    SUM(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
    AVG(l_quantity) AS avg_qty,
    AVG(l_extendedprice) AS avg_price,
    AVG(l_discount) AS avg_disc,
    COUNT(*) AS count_order
FROM
    lineitem
WHERE
    l_shipdate <= DATE '1998-12-01' - INTERVAL '90 days'
GROUP BY
    l_returnflag,
    l_linestatus
ORDER BY
    l_returnflag,
    l_linestatus;
""",
            3: """-- TPC-H Query 3: Shipping Priority
SELECT
    l_orderkey,
    SUM(l_extendedprice * (1 - l_discount)) AS revenue,
    o_orderdate,
    o_shippriority
FROM
    customer,
    orders,
    lineitem
WHERE
    c_mktsegment = 'BUILDING'
    AND c_custkey = o_custkey
    AND l_orderkey = o_orderkey
    AND o_orderdate < DATE '1995-03-15'
    AND l_shipdate > DATE '1995-03-15'
GROUP BY
    l_orderkey,
    o_orderdate,
    o_shippriority
ORDER BY
    revenue DESC,
    o_orderdate
LIMIT 10;
""",
            5: """-- TPC-H Query 5: Local Supplier Volume
SELECT
    n_name,
    SUM(l_extendedprice * (1 - l_discount)) AS revenue
FROM
    customer,
    orders,
    lineitem,
    supplier,
    nation,
    region
WHERE
    c_custkey = o_custkey
    AND l_orderkey = o_orderkey
    AND l_suppkey = s_suppkey
    AND c_nationkey = s_nationkey
    AND s_nationkey = n_nationkey
    AND n_regionkey = r_regionkey
    AND r_name = 'ASIA'
    AND o_orderdate >= DATE '1994-01-01'
    AND o_orderdate < DATE '1994-01-01' + INTERVAL '1 year'
GROUP BY
    n_name
ORDER BY
    revenue DESC;
""",
            6: """-- TPC-H Query 6: Forecasting Revenue Change
SELECT
    SUM(l_extendedprice * l_discount) AS revenue
FROM
    lineitem
WHERE
    l_shipdate >= DATE '1994-01-01'
    AND l_shipdate < DATE '1994-01-01' + INTERVAL '1 year'
    AND l_discount BETWEEN 0.06 - 0.01 AND 0.06 + 0.01
    AND l_quantity < 24;
""",
            7: """-- TPC-H Query 7: Volume Shipping
SELECT
    supp_nation,
    cust_nation,
    l_year,
    SUM(volume) AS revenue
FROM
    (
        SELECT
            n1.n_name AS supp_nation,
            n2.n_name AS cust_nation,
            EXTRACT(YEAR FROM l_shipdate) AS l_year,
            l_extendedprice * (1 - l_discount) AS volume
        FROM
            supplier,
            lineitem,
            orders,
            customer,
            nation n1,
            nation n2
        WHERE
            s_suppkey = l_suppkey
            AND o_orderkey = l_orderkey
            AND c_custkey = o_custkey
            AND s_nationkey = n1.n_nationkey
            AND c_nationkey = n2.n_nationkey
            AND (
                (n1.n_name = 'FRANCE' AND n2.n_name = 'GERMANY')
                OR (n1.n_name = 'GERMANY' AND n2.n_name = 'FRANCE')
            )
            AND l_shipdate BETWEEN DATE '1995-01-01' AND DATE '1996-12-31'
    ) AS shipping
GROUP BY
    supp_nation,
    cust_nation,
    l_year
ORDER BY
    supp_nation,
    cust_nation,
    l_year;
""",
            9: """-- TPC-H Query 9: Product Type Profit Measure
SELECT
    nation,
    o_year,
    SUM(amount) AS sum_profit
FROM
    (
        SELECT
            n_name AS nation,
            EXTRACT(YEAR FROM o_orderdate) AS o_year,
            l_extendedprice * (1 - l_discount) - ps_supplycost * l_quantity AS amount
        FROM
            part,
            supplier,
            lineitem,
            partsupp,
            orders,
            nation
        WHERE
            s_suppkey = l_suppkey
            AND ps_suppkey = l_suppkey
            AND ps_partkey = l_partkey
            AND p_partkey = l_partkey
            AND o_orderkey = l_orderkey
            AND s_nationkey = n_nationkey
            AND p_name LIKE '%green%'
    ) AS profit
GROUP BY
    nation,
    o_year
ORDER BY
    nation,
    o_year DESC;
""",
            12: """-- TPC-H Query 12: Shipping Modes and Order Priority
SELECT
    l_shipmode,
    SUM(CASE
        WHEN o_orderpriority = '1-URGENT'
            OR o_orderpriority = '2-HIGH'
            THEN 1
        ELSE 0
    END) AS high_line_count,
    SUM(CASE
        WHEN o_orderpriority <> '1-URGENT'
            AND o_orderpriority <> '2-HIGH'
            THEN 1
        ELSE 0
    END) AS low_line_count
FROM
    orders,
    lineitem
WHERE
    o_orderkey = l_orderkey
    AND l_shipmode IN ('MAIL', 'SHIP')
    AND l_commitdate < l_receiptdate
    AND l_shipdate < l_commitdate
    AND l_receiptdate >= DATE '1994-01-01'
    AND l_receiptdate < DATE '1994-01-01' + INTERVAL '1 year'
GROUP BY
    l_shipmode
ORDER BY
    l_shipmode;
""",
            14: """-- TPC-H Query 14: Promotion Effect
SELECT
    100.00 * SUM(CASE
        WHEN p_type LIKE 'PROMO%'
            THEN l_extendedprice * (1 - l_discount)
        ELSE 0
    END) / SUM(l_extendedprice * (1 - l_discount)) AS promo_revenue
FROM
    lineitem,
    part
WHERE
    l_partkey = p_partkey
    AND l_shipdate >= DATE '1995-09-01'
    AND l_shipdate < DATE '1995-09-01' + INTERVAL '1 month';
""",
        }
        
        for q_num, sql in queries.items():
            query_file = queries_dir / f"q{q_num}.sql"
            with open(query_file, "w") as f:
                f.write(sql)
        
        print(f"  Created {len(queries)} TPC-H query files")
    
    def load_tpch_data(self):
        """Load TPC-H data into the database."""
        pg_bin = self.base_install / "bin"
        port = self.config["database"].get("port", 5433)
        scale_factor = self.config["benchmark"]["tpch"].get("scale_factor", 1)
        
        # Start PostgreSQL
        print("  Starting PostgreSQL...")
        pg_process = subprocess.Popen(
            [str(pg_bin / "postgres"), "-D", str(self.base_data)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        try:
            # Wait for startup
            self._wait_for_postgres(pg_bin, port)
            
            # Create database
            print("  Creating tpch database...")
            subprocess.run(
                [str(pg_bin / "createdb"), "-p", str(port), "tpch"],
                check=False  # May already exist
            )
            
            # Create TPC-H schema
            print("  Creating TPC-H schema...")
            self._create_tpch_schema(pg_bin, port)
            
            # Generate and load data
            print(f"  Generating TPC-H data (SF={scale_factor})...")
            print("  This may take several minutes...")
            self._generate_tpch_data(pg_bin, port, scale_factor)
            
            # Analyze tables
            print("  Analyzing tables...")
            subprocess.run(
                [str(pg_bin / "psql"), "-p", str(port), "-d", "tpch",
                 "-c", "ANALYZE;"],
                check=True
            )
            
            print(f"  ✓ TPC-H data loaded (SF={scale_factor})")
            
        finally:
            # Stop PostgreSQL
            print("  Stopping PostgreSQL...")
            try:
                subprocess.run(
                    [str(pg_bin / "pg_ctl"), "stop", "-D", str(self.base_data), "-m", "fast"],
                    check=True,
                    capture_output=True
                )
            except subprocess.CalledProcessError:
                # Server may have already stopped
                pass
            pg_process.wait(timeout=10)
    
    def _wait_for_postgres(self, pg_bin: Path, port: int, timeout: int = 60):
        """Wait for PostgreSQL to accept connections."""
        start_time = time.time()
        while time.time() - start_time < timeout:
            result = subprocess.run(
                [str(pg_bin / "pg_isready"), "-p", str(port)],
                capture_output=True
            )
            if result.returncode == 0:
                return
            time.sleep(0.5)
        raise TimeoutError("PostgreSQL did not start")
    
    def _create_tpch_schema(self, pg_bin: Path, port: int):
        """Create TPC-H tables."""
        schema_sql = """
-- TPC-H Schema for PostgreSQL

CREATE TABLE IF NOT EXISTS nation (
    n_nationkey INTEGER PRIMARY KEY,
    n_name CHAR(25) NOT NULL,
    n_regionkey INTEGER NOT NULL,
    n_comment VARCHAR(152)
);

CREATE TABLE IF NOT EXISTS region (
    r_regionkey INTEGER PRIMARY KEY,
    r_name CHAR(25) NOT NULL,
    r_comment VARCHAR(152)
);

CREATE TABLE IF NOT EXISTS part (
    p_partkey INTEGER PRIMARY KEY,
    p_name VARCHAR(55) NOT NULL,
    p_mfgr CHAR(25) NOT NULL,
    p_brand CHAR(10) NOT NULL,
    p_type VARCHAR(25) NOT NULL,
    p_size INTEGER NOT NULL,
    p_container CHAR(10) NOT NULL,
    p_retailprice DECIMAL(15,2) NOT NULL,
    p_comment VARCHAR(23) NOT NULL
);

CREATE TABLE IF NOT EXISTS supplier (
    s_suppkey INTEGER PRIMARY KEY,
    s_name CHAR(25) NOT NULL,
    s_address VARCHAR(40) NOT NULL,
    s_nationkey INTEGER NOT NULL,
    s_phone CHAR(15) NOT NULL,
    s_acctbal DECIMAL(15,2) NOT NULL,
    s_comment VARCHAR(101) NOT NULL
);

CREATE TABLE IF NOT EXISTS partsupp (
    ps_partkey INTEGER NOT NULL,
    ps_suppkey INTEGER NOT NULL,
    ps_availqty INTEGER NOT NULL,
    ps_supplycost DECIMAL(15,2) NOT NULL,
    ps_comment VARCHAR(199) NOT NULL,
    PRIMARY KEY (ps_partkey, ps_suppkey)
);

CREATE TABLE IF NOT EXISTS customer (
    c_custkey INTEGER PRIMARY KEY,
    c_name VARCHAR(25) NOT NULL,
    c_address VARCHAR(40) NOT NULL,
    c_nationkey INTEGER NOT NULL,
    c_phone CHAR(15) NOT NULL,
    c_acctbal DECIMAL(15,2) NOT NULL,
    c_mktsegment CHAR(10) NOT NULL,
    c_comment VARCHAR(117) NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    o_orderkey INTEGER PRIMARY KEY,
    o_custkey INTEGER NOT NULL,
    o_orderstatus CHAR(1) NOT NULL,
    o_totalprice DECIMAL(15,2) NOT NULL,
    o_orderdate DATE NOT NULL,
    o_orderpriority CHAR(15) NOT NULL,
    o_clerk CHAR(15) NOT NULL,
    o_shippriority INTEGER NOT NULL,
    o_comment VARCHAR(79) NOT NULL
);

CREATE TABLE IF NOT EXISTS lineitem (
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
    l_comment VARCHAR(44) NOT NULL,
    PRIMARY KEY (l_orderkey, l_linenumber)
);

-- Create indexes for better query performance
CREATE INDEX IF NOT EXISTS idx_lineitem_shipdate ON lineitem(l_shipdate);
CREATE INDEX IF NOT EXISTS idx_lineitem_orderkey ON lineitem(l_orderkey);
CREATE INDEX IF NOT EXISTS idx_orders_orderdate ON orders(o_orderdate);
CREATE INDEX IF NOT EXISTS idx_orders_custkey ON orders(o_custkey);
CREATE INDEX IF NOT EXISTS idx_customer_nationkey ON customer(c_nationkey);
CREATE INDEX IF NOT EXISTS idx_supplier_nationkey ON supplier(s_nationkey);
"""
        
        subprocess.run(
            [str(pg_bin / "psql"), "-p", str(port), "-d", "tpch"],
            input=schema_sql.encode(),
            check=True
        )
    
    def _generate_tpch_data(self, pg_bin: Path, port: int, scale_factor: int):
        """Generate and load TPC-H data using Python."""
        # For simplicity, generate small sample data in Python
        # For production, use dbgen from TPC-H tools
        
        import random
        from datetime import date, timedelta
        
        psql = str(pg_bin / "psql")
        
        # Nations and regions (fixed reference data)
        regions = [
            (0, 'AFRICA'), (1, 'AMERICA'), (2, 'ASIA'),
            (3, 'EUROPE'), (4, 'MIDDLE EAST')
        ]
        
        nations = [
            (0, 'ALGERIA', 0), (1, 'ARGENTINA', 1), (2, 'BRAZIL', 1),
            (3, 'CANADA', 1), (4, 'EGYPT', 4), (5, 'ETHIOPIA', 0),
            (6, 'FRANCE', 3), (7, 'GERMANY', 3), (8, 'INDIA', 2),
            (9, 'INDONESIA', 2), (10, 'IRAN', 4), (11, 'IRAQ', 4),
            (12, 'JAPAN', 2), (13, 'JORDAN', 4), (14, 'KENYA', 0),
            (15, 'MOROCCO', 0), (16, 'MOZAMBIQUE', 0), (17, 'PERU', 1),
            (18, 'CHINA', 2), (19, 'ROMANIA', 3), (20, 'SAUDI ARABIA', 4),
            (21, 'VIETNAM', 2), (22, 'RUSSIA', 3), (23, 'UNITED KINGDOM', 3),
            (24, 'UNITED STATES', 1)
        ]
        
        # Load regions
        region_sql = "INSERT INTO region VALUES " + ",".join(
            f"({r[0]}, '{r[1]}', 'comment')" for r in regions
        ) + " ON CONFLICT DO NOTHING;"
        subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", region_sql], check=True)
        
        # Load nations
        nation_sql = "INSERT INTO nation VALUES " + ",".join(
            f"({n[0]}, '{n[1]}', {n[2]}, 'comment')" for n in nations
        ) + " ON CONFLICT DO NOTHING;"
        subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", nation_sql], check=True)
        
        # Scale factors for table sizes
        n_suppliers = 10000 * scale_factor
        n_customers = 150000 * scale_factor
        n_parts = 200000 * scale_factor
        n_orders = 1500000 * scale_factor
        
        # For demo, use smaller sizes
        n_suppliers = min(n_suppliers, 1000)
        n_customers = min(n_customers, 15000)
        n_parts = min(n_parts, 20000)
        n_orders = min(n_orders, 150000)
        
        print(f"    Generating {n_suppliers} suppliers...")
        self._generate_suppliers(pg_bin, port, n_suppliers)
        
        print(f"    Generating {n_customers} customers...")
        self._generate_customers(pg_bin, port, n_customers)
        
        print(f"    Generating {n_parts} parts...")
        self._generate_parts(pg_bin, port, n_parts)
        
        print(f"    Generating {n_orders} orders with line items...")
        self._generate_orders(pg_bin, port, n_orders, n_customers, n_parts, n_suppliers)
    
    def _generate_suppliers(self, pg_bin: Path, port: int, count: int):
        """Generate supplier data."""
        import random
        
        batch_size = 1000
        psql = str(pg_bin / "psql")
        
        for batch_start in range(0, count, batch_size):
            batch_end = min(batch_start + batch_size, count)
            values = []
            for i in range(batch_start, batch_end):
                nation = random.randint(0, 24)
                values.append(
                    f"({i}, 'Supplier#{i:09d}', 'Address{i}', {nation}, "
                    f"'{random.randint(100,999)}-{random.randint(100,999)}-{random.randint(1000,9999)}', "
                    f"{random.uniform(100, 10000):.2f}, 'comment')"
                )
            sql = f"INSERT INTO supplier VALUES {','.join(values)} ON CONFLICT DO NOTHING;"
            subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", sql], 
                         capture_output=True, check=True)
    
    def _generate_customers(self, pg_bin: Path, port: int, count: int):
        """Generate customer data."""
        import random
        
        segments = ['AUTOMOBILE', 'BUILDING', 'FURNITURE', 'HOUSEHOLD', 'MACHINERY']
        batch_size = 1000
        psql = str(pg_bin / "psql")
        
        for batch_start in range(0, count, batch_size):
            batch_end = min(batch_start + batch_size, count)
            values = []
            for i in range(batch_start, batch_end):
                nation = random.randint(0, 24)
                segment = random.choice(segments)
                values.append(
                    f"({i}, 'Customer#{i:09d}', 'Address{i}', {nation}, "
                    f"'{random.randint(100,999)}-{random.randint(100,999)}-{random.randint(1000,9999)}', "
                    f"{random.uniform(-1000, 10000):.2f}, '{segment}', 'comment')"
                )
            sql = f"INSERT INTO customer VALUES {','.join(values)} ON CONFLICT DO NOTHING;"
            subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", sql],
                         capture_output=True, check=True)
    
    def _generate_parts(self, pg_bin: Path, port: int, count: int):
        """Generate part data."""
        import random
        
        brands = [f'Brand#{i}{j}' for i in range(1, 6) for j in range(1, 6)]
        types = ['STANDARD', 'SMALL', 'MEDIUM', 'LARGE', 'ECONOMY', 'PROMO']
        containers = ['SM CASE', 'SM BOX', 'SM PACK', 'SM PKG', 'MED BAG', 'LG CASE']
        
        batch_size = 1000
        psql = str(pg_bin / "psql")
        
        for batch_start in range(0, count, batch_size):
            batch_end = min(batch_start + batch_size, count)
            values = []
            for i in range(batch_start, batch_end):
                brand = random.choice(brands)
                ptype = random.choice(types)
                container = random.choice(containers)
                values.append(
                    f"({i}, 'Part{i}', 'Manufacturer{i % 5}', '{brand}', "
                    f"'{ptype}', {random.randint(1, 50)}, '{container}', "
                    f"{random.uniform(100, 2000):.2f}, 'comment')"
                )
            sql = f"INSERT INTO part VALUES {','.join(values)} ON CONFLICT DO NOTHING;"
            subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", sql],
                         capture_output=True, check=True)
    
    def _generate_orders(self, pg_bin: Path, port: int, count: int, 
                        n_customers: int, n_parts: int, n_suppliers: int):
        """Generate orders and line items."""
        import random
        from datetime import date, timedelta
        
        priorities = ['1-URGENT', '2-HIGH', '3-MEDIUM', '4-NOT SPECIFIED', '5-LOW']
        statuses = ['F', 'O', 'P']
        shipmodes = ['REG AIR', 'AIR', 'RAIL', 'SHIP', 'TRUCK', 'MAIL', 'FOB']
        shipinstructs = ['DELIVER IN PERSON', 'COLLECT COD', 'NONE', 'TAKE BACK RETURN']
        
        batch_size = 1000
        psql = str(pg_bin / "psql")
        base_date = date(1992, 1, 1)
        
        for batch_start in range(0, count, batch_size):
            batch_end = min(batch_start + batch_size, count)
            order_values = []
            lineitem_values = []
            
            for i in range(batch_start, batch_end):
                customer = random.randint(0, n_customers - 1)
                order_date = base_date + timedelta(days=random.randint(0, 2500))
                status = random.choice(statuses)
                priority = random.choice(priorities)
                
                order_values.append(
                    f"({i}, {customer}, '{status}', 0, '{order_date}', "
                    f"'{priority}', 'Clerk#{i % 1000:09d}', 0, 'comment')"
                )
                
                # Generate 1-7 line items per order
                n_items = random.randint(1, 7)
                for ln in range(1, n_items + 1):
                    part = random.randint(0, n_parts - 1)
                    supplier = random.randint(0, n_suppliers - 1)
                    quantity = random.randint(1, 50)
                    price = random.uniform(900, 105000)
                    discount = random.uniform(0, 0.1)
                    tax = random.uniform(0, 0.08)
                    ship_date = order_date + timedelta(days=random.randint(1, 121))
                    commit_date = order_date + timedelta(days=random.randint(30, 90))
                    receipt_date = ship_date + timedelta(days=random.randint(1, 30))
                    
                    lineitem_values.append(
                        f"({i}, {part}, {supplier}, {ln}, {quantity}, "
                        f"{price:.2f}, {discount:.2f}, {tax:.2f}, "
                        f"'{'R' if random.random() > 0.5 else 'N'}', "
                        f"'{'F' if ship_date < date(1995, 6, 17) else 'O'}', "
                        f"'{ship_date}', '{commit_date}', '{receipt_date}', "
                        f"'{random.choice(shipinstructs)}', '{random.choice(shipmodes)}', 'comment')"
                    )
            
            # Insert orders
            if order_values:
                sql = f"INSERT INTO orders VALUES {','.join(order_values)} ON CONFLICT DO NOTHING;"
                subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", sql],
                             capture_output=True, check=True)
            
            # Insert line items
            if lineitem_values:
                sql = f"INSERT INTO lineitem VALUES {','.join(lineitem_values)} ON CONFLICT DO NOTHING;"
                subprocess.run([psql, "-p", str(port), "-d", "tpch", "-c", sql],
                             capture_output=True, check=True)
            
            if batch_start % 10000 == 0:
                print(f"      Generated {batch_start}/{count} orders...")
    
    def create_snapshot(self) -> Path:
        """Create a snapshot of the loaded database."""
        if self.snapshot_path.exists():
            print(f"  Snapshot already exists at {self.snapshot_path}")
            if getattr(self, 'force', False):
                print("  --force specified, overwriting...")
                shutil.rmtree(self.snapshot_path)
            else:
                try:
                    response = input("  Overwrite? [y/N]: ").strip().lower()
                    if response != 'y':
                        return self.snapshot_path
                    shutil.rmtree(self.snapshot_path)
                except EOFError:
                    print("  Skipping (use --force to overwrite)")
                    return self.snapshot_path
        
        # Copy data directory to snapshot
        print(f"  Copying data directory to snapshot...")
        shutil.copytree(self.base_data, self.snapshot_path)
        
        print(f"  ✓ Snapshot created at {self.snapshot_path}")
        return self.snapshot_path
    
    def update_config_with_snapshot(self, snapshot_path: Path):
        """Update benchmark_config.yaml with snapshot path."""
        config_file = Path(__file__).parent / "benchmark_config.yaml"
        
        # Update the config
        self.config["database"]["snapshot_path"] = str(snapshot_path)
        self.config["benchmark"]["tpch"]["queries_dir"] = str(self.workspace / "tpch_queries")
        
        with open(config_file, "w") as f:
            yaml.dump(self.config, f, default_flow_style=False, sort_keys=False)
        
        print(f"  ✓ Config updated with snapshot path")


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Set up PostgreSQL benchmark environment")
    parser.add_argument(
        "--postgres-source",
        default="..",
        help="Path to PostgreSQL source (default: parent directory)"
    )
    parser.add_argument(
        "--config",
        default="benchmark_config.yaml",
        help="Path to benchmark config file"
    )
    parser.add_argument(
        "--step",
        choices=["all", "build", "data", "snapshot"],
        default="all",
        help="Which setup step to run"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing installations without prompting"
    )
    
    args = parser.parse_args()
    
    config_path = Path(__file__).parent / args.config
    postgres_source = Path(args.postgres_source).resolve()
    
    if not postgres_source.exists():
        print(f"Error: PostgreSQL source not found at {postgres_source}")
        return 1
    
    setup = BenchmarkSetup(str(config_path), str(postgres_source))
    setup.force = args.force  # Pass force flag
    
    if args.step == "all":
        setup.setup_all()
    elif args.step == "build":
        setup.build_postgres()
    elif args.step == "data":
        setup.init_database()
        setup.setup_tpch()
        setup.load_tpch_data()
    elif args.step == "snapshot":
        setup.create_snapshot()
        setup.update_config_with_snapshot(setup.snapshot_path)
    
    return 0


if __name__ == "__main__":
    exit(main())
