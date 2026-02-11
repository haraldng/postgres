"""
PostgreSQL Benchmark Evaluator

Evaluates evolved PostgreSQL code by:
1. Building PostgreSQL with modifications
2. Setting up a database with benchmark data
3. Running TPC-H or TPC-C benchmarks
4. Extracting performance metrics
"""

import os
import re
import random
import shutil
import subprocess
import tempfile
import threading
import time
import yaml
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Any


@dataclass
class BenchmarkResult:
    """Results from a benchmark evaluation."""
    success: bool
    error_message: str = ""
    
    # Timing metrics
    build_time: float = 0.0
    setup_time: float = 0.0
    benchmark_time: float = 0.0
    total_time: float = 0.0
    
    # TPC-H specific
    query_times: Dict[int, float] = field(default_factory=dict)
    
    # TPC-C specific
    tpm_c: float = 0.0  # Transactions per minute (New-Order)
    transaction_counts: Dict[str, int] = field(default_factory=dict)
    transaction_latencies: Dict[str, float] = field(default_factory=dict)
    
    # Build info
    build_success: bool = False
    
    # Benchmark type
    benchmark_type: str = "tpch"
    
    def to_metrics_dict(self) -> Dict[str, Any]:
        """Convert to dict for OpenEvolve integration."""
        metrics = {
            "success": 1.0 if self.success else 0.0,
            "build_time": self.build_time,
            "total_time": self.total_time,
            "benchmark_type": self.benchmark_type,
        }
        
        if self.benchmark_type == "tpch":
            # TPC-H: Add per-query times
            query_time_sum = 0.0
            for q, t in self.query_times.items():
                metrics[f"query_{q}_time"] = t
                if t != float('inf'):
                    query_time_sum += t
            
            metrics["query_time_sum"] = query_time_sum
            
            # Score: negative query time (faster = higher score)
            if self.success and query_time_sum > 0:
                metrics["score"] = -query_time_sum
            else:
                metrics["score"] = -float('inf')
                
        elif self.benchmark_type == "tpcc":
            # TPC-C: Use tpmC as primary metric
            metrics["tpm_c"] = self.tpm_c
            
            # Add transaction-specific metrics
            for txn, count in self.transaction_counts.items():
                metrics[f"{txn}_count"] = count
            for txn, latency in self.transaction_latencies.items():
                metrics[f"{txn}_latency_ms"] = latency
            
            # Score: tpmC (higher = better, no negation needed)
            if self.success and self.tpm_c > 0:
                metrics["score"] = self.tpm_c
            else:
                metrics["score"] = -float('inf')
        else:
            metrics["score"] = -float('inf')
        
        return metrics


class PostgresEvaluator:
    """
    Evaluates evolved PostgreSQL code against benchmarks.
    """
    
    def __init__(self, config_path: str):
        """
        Initialize evaluator with configuration.
        
        Args:
            config_path: Path to benchmark_config.yaml
        """
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        
        self.workspace = Path(self.config["execution"]["workspace"])
        self.workspace.mkdir(parents=True, exist_ok=True)
        
        # Track evaluation count for unique directories
        self._eval_count = 0
    
    def evaluate(self, modified_source_dir: Path) -> BenchmarkResult:
        """
        Full evaluation pipeline.
        
        Args:
            modified_source_dir: Path to PostgreSQL source with evolved changes
            
        Returns:
            BenchmarkResult with metrics
        """
        result = BenchmarkResult(success=False)
        eval_dir = self.workspace / f"eval_{self._eval_count}"
        self._eval_count += 1
        
        try:
            # Step 1: Build PostgreSQL
            print(f"[Evaluator] Building PostgreSQL...")
            start_time = time.time()
            install_dir = self._build_postgres(modified_source_dir, eval_dir)
            result.build_time = time.time() - start_time
            result.build_success = True
            print(f"[Evaluator] Build completed in {result.build_time:.1f}s")
            
            # Step 2: Prepare database
            print(f"[Evaluator] Preparing database...")
            start_time = time.time()
            data_dir = self._prepare_database(eval_dir)
            result.setup_time = time.time() - start_time
            print(f"[Evaluator] Database ready in {result.setup_time:.1f}s")
            
            # Step 3: Start PostgreSQL
            print(f"[Evaluator] Starting PostgreSQL...")
            pg_process = self._start_postgres(install_dir, data_dir)
            
            try:
                # Step 4: Run benchmark
                print(f"[Evaluator] Running benchmark...")
                start_time = time.time()
                
                benchmark_type = self.config["benchmark"]["type"]
                if benchmark_type == "tpch":
                    self._run_tpch(result, install_dir)
                elif benchmark_type == "tpcc":
                    self._run_tpcc(result, install_dir)
                else:
                    raise ValueError(f"Unknown benchmark type: {benchmark_type}")
                
                result.benchmark_time = time.time() - start_time
                result.total_time = result.build_time + result.setup_time + result.benchmark_time
                result.success = True
                
                print(f"[Evaluator] Benchmark completed in {result.benchmark_time:.1f}s")
                
            finally:
                # Always stop PostgreSQL
                self._stop_postgres(pg_process, data_dir, install_dir)
        
        except Exception as e:
            result.error_message = str(e)
            print(f"[Evaluator] Error: {e}")
        
        finally:
            # Cleanup if configured
            if self.config["execution"].get("cleanup_after_eval", False):
                self._cleanup(eval_dir)
        
        return result
    
    def _build_postgres(self, source_dir: Path, eval_dir: Path) -> Path:
        """
        Build PostgreSQL from source.
        
        Returns:
            Path to installation directory
        """
        build_config = self.config["build"]
        install_dir = eval_dir / "install"
        install_dir.mkdir(parents=True, exist_ok=True)
        
        if build_config["system"] == "meson":
            return self._build_with_meson(source_dir, eval_dir, install_dir)
        else:
            return self._build_with_make(source_dir, eval_dir, install_dir)
    
    def _build_with_meson(self, source_dir: Path, eval_dir: Path, install_dir: Path) -> Path:
        """Build PostgreSQL using Meson."""
        build_config = self.config["build"]
        build_dir = eval_dir / "build"
        
        # Configure with meson
        meson_args = [
            "meson", "setup",
            str(build_dir),
            str(source_dir),
            f"--prefix={install_dir}",
            f"--buildtype={build_config.get('build_type', 'release')}",
        ]
        meson_args.extend(build_config.get("meson", {}).get("extra_args", []))
        
        subprocess.run(meson_args, check=True, capture_output=True)
        
        # Build
        subprocess.run(
            ["meson", "compile", "-C", str(build_dir), 
             f"-j{build_config.get('parallel_jobs', 4)}"],
            check=True,
            capture_output=True
        )
        
        # Install
        subprocess.run(
            ["meson", "install", "-C", str(build_dir)],
            check=True,
            capture_output=True
        )
        
        return install_dir
    
    def _build_with_make(self, source_dir: Path, eval_dir: Path, install_dir: Path) -> Path:
        """Build PostgreSQL using make/configure."""
        build_config = self.config["build"]
        
        # Configure
        configure_args = ["./configure", f"--prefix={install_dir}"]
        configure_args.extend(build_config.get("make", {}).get("configure_args", []))
        
        try:
            result = subprocess.run(
                configure_args,
                cwd=source_dir,
                check=True,
                capture_output=True,
                text=True
            )
        except subprocess.CalledProcessError as e:
            print(f"[Build] Configure failed: {e.stderr[:1000] if e.stderr else 'no stderr'}")
            raise
        
        # Build
        try:
            result = subprocess.run(
                ["make", f"-j{build_config.get('parallel_jobs', 4)}"],
                cwd=source_dir,
                check=True,
                capture_output=True,
                text=True
            )
        except subprocess.CalledProcessError as e:
            print(f"[Build] Make failed: {e.stderr[-2000:] if e.stderr else 'no stderr'}")
            raise
        
        # Install
        try:
            result = subprocess.run(
                ["make", "install"],
                cwd=source_dir,
                check=True,
                capture_output=True,
                text=True
            )
        except subprocess.CalledProcessError as e:
            print(f"[Build] Make install failed: {e.stderr[:1000] if e.stderr else 'no stderr'}")
            raise
        
        return install_dir
    
    def _prepare_database(self, eval_dir: Path) -> Path:
        """
        Prepare database for benchmark.
        
        Returns:
            Path to data directory
        """
        db_config = self.config["database"]
        data_dir = eval_dir / "data"
        
        # Clean up existing data directory
        if data_dir.exists():
            shutil.rmtree(data_dir)
        
        snapshot_path = db_config.get("snapshot_path")
        
        if snapshot_path and Path(snapshot_path).exists():
            # Fast path: copy pre-loaded snapshot
            print(f"[Evaluator] Copying snapshot from {snapshot_path}")
            shutil.copytree(snapshot_path, data_dir)
        else:
            # Slow path: initialize fresh database
            # This will be done after starting postgres
            data_dir.mkdir(parents=True, exist_ok=True)
        
        return data_dir
    
    def _start_postgres(self, install_dir: Path, data_dir: Path) -> subprocess.Popen:
        """
        Start PostgreSQL server.
        
        Returns:
            Popen object for the server process
        """
        db_config = self.config["database"]
        pg_bin = install_dir / "bin"
        port = db_config.get("port", 5433)
        
        # Initialize data directory if needed
        if not (data_dir / "PG_VERSION").exists():
            print(f"[Postgres] Initializing database in {data_dir}...")
            try:
                result = subprocess.run(
                    [str(pg_bin / "initdb"), "-D", str(data_dir)],
                    check=True,
                    capture_output=True,
                    text=True
                )
            except subprocess.CalledProcessError as e:
                print(f"[Postgres] initdb failed: {e.stderr}")
                raise
        
        # Write postgresql.conf settings
        self._write_postgres_config(data_dir, db_config)
        
        # Start server
        print(f"[Postgres] Starting server on port {port}...")
        process = subprocess.Popen(
            [
                str(pg_bin / "postgres"),
                "-D", str(data_dir),
                "-p", str(port),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Wait for server to be ready
        try:
            self._wait_for_postgres(pg_bin, port)
        except TimeoutError:
            # Check server stderr for errors
            process.kill()
            stdout, stderr = process.communicate(timeout=5)
            print(f"[Postgres] Server failed to start. stderr: {stderr.decode()[-1000:]}")
            raise
        
        return process
    
    def _write_postgres_config(self, data_dir: Path, db_config: dict):
        """Write postgresql.conf with benchmark-optimized settings."""
        config_file = data_dir / "postgresql.conf"
        
        settings = db_config.get("postgresql_conf", {})
        
        with open(config_file, "a") as f:
            f.write("\n# Benchmark settings\n")
            for key, value in settings.items():
                f.write(f"{key} = '{value}'\n")
    
    def _wait_for_postgres(self, pg_bin: Path, port: int, timeout: int = 30):
        """Wait for PostgreSQL to accept connections."""
        start_time = time.time()
        
        # Set library path for macOS
        lib_path = pg_bin.parent / "lib"
        env = os.environ.copy()
        env["DYLD_LIBRARY_PATH"] = str(lib_path)
        env["LD_LIBRARY_PATH"] = str(lib_path)
        
        while time.time() - start_time < timeout:
            try:
                result = subprocess.run(
                    [str(pg_bin / "pg_isready"), "-h", "localhost", "-p", str(port)],
                    capture_output=True,
                    text=True,
                    env=env
                )
                if result.returncode == 0:
                    print(f"[Postgres] Server ready on port {port}")
                    return
            except Exception:
                pass
            time.sleep(0.5)
        
        raise TimeoutError(f"PostgreSQL did not start within {timeout}s")
    
    def _stop_postgres(self, process: subprocess.Popen, data_dir: Path, install_dir: Path):
        """Stop PostgreSQL server."""
        pg_bin = install_dir / "bin"
        port = self.config["database"].get("port", 5433)
        
        try:
            subprocess.run(
                [str(pg_bin / "pg_ctl"), "stop", "-D", str(data_dir), "-m", "fast"],
                capture_output=True,
                timeout=30
            )
        except Exception:
            process.terminate()
            process.wait(timeout=10)
    
    def _run_tpch(self, result: BenchmarkResult, install_dir: Path):
        """Run TPC-H benchmark queries."""
        tpch_config = self.config["benchmark"]["tpch"]
        port = self.config["database"].get("port", 5433)
        pg_bin = install_dir / "bin"
        psql = str(pg_bin / "psql")
        
        # Set library path for macOS
        lib_path = pg_bin.parent / "lib"
        env = os.environ.copy()
        env["DYLD_LIBRARY_PATH"] = str(lib_path)
        env["LD_LIBRARY_PATH"] = str(lib_path)
        
        # Only create database if not using snapshot (snapshot already has tpch db)
        snapshot_path = self.config["database"].get("snapshot_path")
        if not snapshot_path or not Path(snapshot_path).exists():
            try:
                subprocess.run(
                    [psql, "-p", str(port), "-d", "postgres", "-c", "CREATE DATABASE tpch;"],
                    capture_output=True,
                    env=env,
                    timeout=30
                )
                print("[TPC-H] Created tpch database")
            except Exception:
                pass  # Database might already exist
        
        # Determine which queries to run
        queries = tpch_config.get("queries", "all")
        if queries == "all":
            queries = list(range(1, 23))  # Q1-Q22
        
        queries_dir = Path(tpch_config.get("queries_dir", ""))
        runs_per_query = tpch_config.get("runs_per_query", 1)
        timeout = tpch_config.get("query_timeout", 300)
        
        # Run each query
        for q in queries:
            query_file = queries_dir / f"q{q}.sql"
            
            if not query_file.exists():
                print(f"[TPC-H] Warning: Query file not found: {query_file}")
                result.query_times[q] = float('inf')
                continue
            
            times = []
            for run in range(runs_per_query):
                try:
                    start = time.time()
                    subprocess.run(
                        [psql, "-p", str(port), "-d", "tpch", "-f", str(query_file)],
                        check=True,
                        capture_output=True,
                        timeout=timeout,
                        env=env
                    )
                    elapsed = time.time() - start
                    times.append(elapsed)
                    print(f"[TPC-H] Q{q} run {run+1}: {elapsed:.2f}s")
                    
                except subprocess.TimeoutExpired:
                    print(f"[TPC-H] Q{q} timed out after {timeout}s")
                    times.append(float('inf'))
                    
                except subprocess.CalledProcessError as e:
                    print(f"[TPC-H] Q{q} failed: {e}")
                    times.append(float('inf'))
            
            # Use median time for this query
            result.query_times[q] = sorted(times)[len(times) // 2]
        
        # Calculate weighted total
        weights = self.config["metrics"].get("query_weights", {})
        total = 0.0
        for q, t in result.query_times.items():
            if t != float('inf'):
                weight = weights.get(q, 1.0)
                total += t * weight
        
        result.total_time = total
    
    def _run_tpcc(self, result: BenchmarkResult, install_dir: Path):
        """Run TPC-C benchmark with proper transaction mix."""
        tpcc_config = self.config["benchmark"]["tpcc"]
        port = self.config["database"].get("port", 5433)
        pg_bin = install_dir / "bin"
        
        duration = tpcc_config.get("duration", 60)
        terminals = tpcc_config.get("terminals", 4)
        warehouses = tpcc_config.get("warehouses", 1)
        use_pgbench = tpcc_config.get("use_pgbench", False)
        
        result.benchmark_type = "tpcc"
        
        if use_pgbench:
            # Simple mode: use pgbench for quick tests
            self._run_tpcc_pgbench(result, install_dir, duration, terminals)
        else:
            # Full mode: run proper TPC-C transactions
            self._run_tpcc_full(result, install_dir, duration, terminals, warehouses)
    
    def _run_tpcc_pgbench(self, result: BenchmarkResult, install_dir: Path, 
                          duration: int, terminals: int):
        """Run TPC-C using pgbench for quick tests."""
        port = self.config["database"].get("port", 5433)
        pg_bin = install_dir / "bin"
        user = os.environ.get("USER", "postgres")
        
        # Set library path for macOS
        env = os.environ.copy()
        env["DYLD_LIBRARY_PATH"] = str(install_dir / "lib")
        env["LD_LIBRARY_PATH"] = str(install_dir / "lib")
        
        # First, check if pgbench tables exist, if not initialize them
        psql = str(pg_bin / "psql")
        check_result = subprocess.run(
            [psql, "-p", str(port), "-d", "tpcc", "-t", "-c",
             "SELECT COUNT(*) FROM pg_tables WHERE tablename = 'pgbench_accounts';"],
            capture_output=True,
            text=True,
            env=env
        )
        
        tables_exist = check_result.returncode == 0 and check_result.stdout.strip() == "1"
        
        if not tables_exist:
            # Initialize pgbench tables (scale factor 1 for quick tests)
            print("[TPC-C] Initializing pgbench tables...")
            init_result = subprocess.run(
                [
                    str(pg_bin / "pgbench"),
                    "-p", str(port),
                    "-i",  # Initialize
                    "-s", "1",  # Scale factor
                    "tpcc"
                ],
                capture_output=True,
                text=True,
                env=env
            )
            if init_result.returncode != 0:
                print(f"[TPC-C] pgbench init failed: {init_result.stderr[:500]}")
                # Fall back to simple query benchmark
                self._run_tpcc_simple_queries(result, install_dir, duration)
                return
        
        # Run pgbench with built-in TPC-B-like workload
        print(f"[TPC-C] Running pgbench for {duration}s with {terminals} clients...")
        result_output = subprocess.run(
            [
                str(pg_bin / "pgbench"),
                "-p", str(port),
                "-c", str(terminals),
                "-j", str(min(terminals, 4)),  # threads
                "-T", str(duration),
                "-P", "5",  # Progress every 5s
                "tpcc"
            ],
            capture_output=True,
            text=True,
            env=env
        )
        
        # Debug output
        if result_output.returncode != 0:
            print(f"[TPC-C] pgbench failed: {result_output.stderr[:500]}")
        
        # Parse TPS from output - pgbench format: "tps = 1234.56 (without initial connection time)"
        output = result_output.stdout + result_output.stderr
        tps_found = False
        for line in output.split("\n"):
            # Look for the final TPS line
            if "tps" in line.lower():
                # Try different patterns
                # Pattern 1: "tps = 123.45"
                match = re.search(r'tps\s*=\s*([\d.]+)', line, re.IGNORECASE)
                if match:
                    try:
                        tps = float(match.group(1))
                        result.tpm_c = tps * 60  # TPS to TPM
                        tps_found = True
                        print(f"[TPC-C] Measured TPS: {tps:.2f}, tpmC: {result.tpm_c:.2f}")
                        break
                    except ValueError:
                        pass
        
        if not tps_found:
            print(f"[TPC-C] Could not parse TPS from output")
            # Fallback to simple query benchmark
            self._run_tpcc_simple_queries(result, install_dir, duration)
            return
        
        result.total_time = duration
    
    def _run_tpcc_simple_queries(self, result: BenchmarkResult, install_dir: Path, 
                                  duration: int):
        """Run realistic TPC-C-like queries on actual TPC-C tables."""
        port = self.config["database"].get("port", 5433)
        pg_bin = install_dir / "bin"
        
        # Set library path for macOS
        env = os.environ.copy()
        env["DYLD_LIBRARY_PATH"] = str(install_dir / "lib")
        env["LD_LIBRARY_PATH"] = str(install_dir / "lib")
        
        psql = str(pg_bin / "psql")
        
        # TPC-C-like transaction templates (using actual TPC-C tables)
        # These simulate the 5 TPC-C transaction types
        def get_new_order_queries():
            w_id = 1
            d_id = random.randint(1, 10)
            c_id = random.randint(1, 3000)
            return [
                f"SELECT w_tax FROM warehouse WHERE w_id = {w_id};",
                f"SELECT d_tax, d_next_o_id FROM district WHERE d_w_id = {w_id} AND d_id = {d_id};",
                f"SELECT c_discount, c_last, c_credit FROM customer WHERE c_w_id = {w_id} AND c_d_id = {d_id} AND c_id = {c_id};",
            ]
        
        def get_payment_queries():
            w_id = 1
            d_id = random.randint(1, 10)
            c_id = random.randint(1, 3000)
            return [
                f"SELECT w_ytd FROM warehouse WHERE w_id = {w_id};",
                f"SELECT d_ytd FROM district WHERE d_w_id = {w_id} AND d_id = {d_id};",
                f"SELECT c_balance, c_first, c_last FROM customer WHERE c_w_id = {w_id} AND c_d_id = {d_id} AND c_id = {c_id};",
            ]
        
        def get_order_status_queries():
            w_id = 1
            d_id = random.randint(1, 10)
            c_id = random.randint(1, 3000)
            return [
                f"SELECT c_balance, c_first, c_last FROM customer WHERE c_w_id = {w_id} AND c_d_id = {d_id} AND c_id = {c_id};",
                f"SELECT o_id, o_entry_d, o_carrier_id FROM orders WHERE o_w_id = {w_id} AND o_d_id = {d_id} AND o_c_id = {c_id} ORDER BY o_id DESC LIMIT 1;",
            ]
        
        def get_stock_level_queries():
            w_id = 1
            d_id = random.randint(1, 10)
            threshold = random.randint(10, 20)
            return [
                f"SELECT d_next_o_id FROM district WHERE d_w_id = {w_id} AND d_id = {d_id};",
                f"SELECT COUNT(DISTINCT s_i_id) FROM stock, order_line WHERE s_w_id = {w_id} AND ol_w_id = {w_id} AND ol_d_id = {d_id} AND s_i_id = ol_i_id AND s_quantity < {threshold} LIMIT 100;",
            ]
        
        # Transaction mix weights (per TPC-C spec: 45% new-order, 43% payment, 4% each for others)
        tx_generators = [
            (get_new_order_queries, 45),
            (get_payment_queries, 43),
            (get_order_status_queries, 4),
            (get_stock_level_queries, 4),
        ]
        tx_pool = []
        for gen, weight in tx_generators:
            tx_pool.extend([gen] * weight)
        
        print(f"[TPC-C] Running TPC-C query benchmark for {duration}s...")
        
        start_time = time.time()
        new_order_count = 0
        total_tx_count = 0
        
        while (time.time() - start_time) < duration:
            # Pick a random transaction type
            tx_gen = random.choice(tx_pool)
            queries = tx_gen()
            
            success = True
            for query in queries:
                result_output = subprocess.run(
                    [psql, "-p", str(port), "-d", "tpcc", "-t", "-c", query],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=10
                )
                if result_output.returncode != 0:
                    success = False
                    break
            
            if success:
                total_tx_count += 1
                if tx_gen == get_new_order_queries:
                    new_order_count += 1
        
        elapsed = time.time() - start_time
        # tpmC is specifically New-Order transactions per minute
        tps_new_order = new_order_count / elapsed if elapsed > 0 else 0
        result.tpm_c = tps_new_order * 60
        result.total_time = elapsed
        
        total_tps = total_tx_count / elapsed if elapsed > 0 else 0
        print(f"[TPC-C] Benchmark: {total_tx_count} transactions ({new_order_count} New-Order) in {elapsed:.2f}s")
        print(f"[TPC-C] Total TPS: {total_tps:.2f}, New-Order TPS: {tps_new_order:.2f}, tpmC: {result.tpm_c:.2f}")
    
    def _run_tpcc_full(self, result: BenchmarkResult, install_dir: Path,
                       duration: int, terminals: int, warehouses: int):
        """Run proper TPC-C with all 5 transaction types."""
        # Check if psycopg2 is available
        try:
            import psycopg2
        except ImportError:
            print("[TPC-C] psycopg2 not installed, falling back to simple query mode")
            print("[TPC-C] Install psycopg2-binary for full TPC-C transactions")
            self._run_tpcc_simple_queries(result, install_dir, duration)
            return
        
        port = self.config["database"].get("port", 5433)
        pg_bin = install_dir / "bin"
        
        # Set library path for macOS
        env = os.environ.copy()
        env["DYLD_LIBRARY_PATH"] = str(install_dir / "lib")
        env["LD_LIBRARY_PATH"] = str(install_dir / "lib")
        
        # Transaction mix per TPC-C spec
        # New-Order: 45%, Payment: 43%, Order-Status: 4%, Delivery: 4%, Stock-Level: 4%
        TRANSACTION_MIX = [
            ("new_order", 45),
            ("payment", 43),
            ("order_status", 4),
            ("delivery", 4),
            ("stock_level", 4),
        ]
        
        # Build weighted list for random selection
        tx_pool = []
        for tx, weight in TRANSACTION_MIX:
            tx_pool.extend([tx] * weight)
        
        # Shared counters
        tx_counts = defaultdict(int)
        tx_latencies = defaultdict(list)
        lock = threading.Lock()
        stop_flag = threading.Event()
        
        def run_terminal(terminal_id: int, w_id: int):
            """Simulate one terminal running transactions."""
            import psycopg2
            
            try:
                conn = psycopg2.connect(
                    host="localhost",
                    port=port,
                    database="tpcc",
                    user=os.environ.get("USER", "postgres")
                )
                conn.autocommit = False
                cursor = conn.cursor()
                
                while not stop_flag.is_set():
                    tx_type = random.choice(tx_pool)
                    d_id = random.randint(1, 10)
                    
                    tx_start_time = time.time()
                    try:
                        if tx_type == "new_order":
                            self._do_new_order(cursor, w_id, d_id, warehouses)
                        elif tx_type == "payment":
                            self._do_payment(cursor, w_id, d_id, warehouses)
                        elif tx_type == "order_status":
                            self._do_order_status(cursor, w_id, d_id)
                        elif tx_type == "delivery":
                            self._do_delivery(cursor, w_id)
                        elif tx_type == "stock_level":
                            self._do_stock_level(cursor, w_id, d_id)
                        
                        conn.commit()
                        latency = (time.time() - tx_start_time) * 1000  # ms
                        
                        with lock:
                            tx_counts[tx_type] += 1
                            tx_latencies[tx_type].append(latency)
                            
                    except Exception as e:
                        conn.rollback()
                        # Transaction failed, continue
                        
                conn.close()
            except Exception as e:
                pass  # Connection failed
        
        # Start terminal threads
        threads = []
        for i in range(terminals):
            w_id = (i % warehouses) + 1
            t = threading.Thread(target=run_terminal, args=(i, w_id))
            t.start()
            threads.append(t)
        
        # Run for duration
        time.sleep(duration)
        stop_flag.set()
        
        # Wait for threads to finish
        for t in threads:
            t.join(timeout=5)
        
        # Calculate results
        result.transaction_counts = dict(tx_counts)
        
        # Calculate average latencies
        for tx, latencies in tx_latencies.items():
            if latencies:
                result.transaction_latencies[tx] = sum(latencies) / len(latencies)
        
        # tpmC = New-Order transactions per minute
        new_order_count = tx_counts.get("new_order", 0)
        result.tpm_c = (new_order_count / duration) * 60
        
        result.total_time = duration
    
    def _do_new_order(self, cursor, w_id: int, d_id: int, num_warehouses: int):
        """Execute New-Order transaction."""
        c_id = random.randint(1, 3000)
        ol_cnt = random.randint(5, 15)
        
        # Get warehouse tax
        cursor.execute("SELECT w_tax FROM warehouse WHERE w_id = %s", (w_id,))
        w_tax = cursor.fetchone()[0]
        
        # Get district info and increment next_o_id
        cursor.execute("""
            UPDATE district SET d_next_o_id = d_next_o_id + 1
            WHERE d_w_id = %s AND d_id = %s
            RETURNING d_tax, d_next_o_id - 1
        """, (w_id, d_id))
        d_tax, o_id = cursor.fetchone()
        
        # Get customer info
        cursor.execute("""
            SELECT c_discount, c_last, c_credit
            FROM customer WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s
        """, (w_id, d_id, c_id))
        c_discount, c_last, c_credit = cursor.fetchone()
        
        # Insert order
        cursor.execute("""
            INSERT INTO orders (o_id, o_d_id, o_w_id, o_c_id, o_entry_d, o_carrier_id, o_ol_cnt, o_all_local)
            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, NULL, %s, 1)
        """, (o_id, d_id, w_id, c_id, ol_cnt))
        
        # Insert new_order
        cursor.execute("""
            INSERT INTO new_order (no_o_id, no_d_id, no_w_id)
            VALUES (%s, %s, %s)
        """, (o_id, d_id, w_id))
        
        # Order lines
        for ol_number in range(1, ol_cnt + 1):
            ol_i_id = random.randint(1, 100000)
            ol_supply_w_id = w_id
            ol_quantity = random.randint(1, 10)
            
            # Get item
            cursor.execute("SELECT i_price, i_name, i_data FROM item WHERE i_id = %s", (ol_i_id,))
            row = cursor.fetchone()
            if not row:
                continue  # Item not found (1% of cases per spec)
            i_price, i_name, i_data = row
            
            # Get stock
            cursor.execute(f"""
                SELECT s_quantity, s_dist_{d_id:02d}, s_data
                FROM stock WHERE s_i_id = %s AND s_w_id = %s
            """, (ol_i_id, ol_supply_w_id))
            s_quantity, s_dist, s_data = cursor.fetchone()
            
            # Update stock
            new_quantity = s_quantity - ol_quantity
            if new_quantity < 10:
                new_quantity += 91
            
            cursor.execute("""
                UPDATE stock SET s_quantity = %s, s_ytd = s_ytd + %s, s_order_cnt = s_order_cnt + 1
                WHERE s_i_id = %s AND s_w_id = %s
            """, (new_quantity, ol_quantity, ol_i_id, ol_supply_w_id))
            
            ol_amount = ol_quantity * i_price
            
            # Insert order line
            cursor.execute("""
                INSERT INTO order_line (ol_o_id, ol_d_id, ol_w_id, ol_number, ol_i_id, 
                    ol_supply_w_id, ol_delivery_d, ol_quantity, ol_amount, ol_dist_info)
                VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)
            """, (o_id, d_id, w_id, ol_number, ol_i_id, ol_supply_w_id, ol_quantity, ol_amount, s_dist))
    
    def _do_payment(self, cursor, w_id: int, d_id: int, num_warehouses: int):
        """Execute Payment transaction."""
        c_id = random.randint(1, 3000)
        h_amount = round(random.uniform(1.00, 5000.00), 2)
        
        # Update warehouse
        cursor.execute("""
            UPDATE warehouse SET w_ytd = w_ytd + %s
            WHERE w_id = %s
            RETURNING w_name
        """, (h_amount, w_id))
        w_name = cursor.fetchone()[0]
        
        # Update district
        cursor.execute("""
            UPDATE district SET d_ytd = d_ytd + %s
            WHERE d_w_id = %s AND d_id = %s
            RETURNING d_name
        """, (h_amount, w_id, d_id))
        d_name = cursor.fetchone()[0]
        
        # Update customer
        cursor.execute("""
            UPDATE customer SET
                c_balance = c_balance - %s,
                c_ytd_payment = c_ytd_payment + %s,
                c_payment_cnt = c_payment_cnt + 1
            WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s
            RETURNING c_first, c_last
        """, (h_amount, h_amount, w_id, d_id, c_id))
        c_first, c_last = cursor.fetchone()
        
        # Insert history
        h_data = f"{w_name}    {d_name}"
        cursor.execute("""
            INSERT INTO history (h_c_id, h_c_d_id, h_c_w_id, h_d_id, h_w_id, h_date, h_amount, h_data)
            VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s, %s)
        """, (c_id, d_id, w_id, d_id, w_id, h_amount, h_data))
    
    def _do_order_status(self, cursor, w_id: int, d_id: int):
        """Execute Order-Status transaction."""
        c_id = random.randint(1, 3000)
        
        # Get customer
        cursor.execute("""
            SELECT c_balance, c_first, c_middle, c_last
            FROM customer WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s
        """, (w_id, d_id, c_id))
        cursor.fetchone()
        
        # Get last order
        cursor.execute("""
            SELECT o_id, o_entry_d, o_carrier_id
            FROM orders
            WHERE o_w_id = %s AND o_d_id = %s AND o_c_id = %s
            ORDER BY o_id DESC LIMIT 1
        """, (w_id, d_id, c_id))
        row = cursor.fetchone()
        if row:
            o_id = row[0]
            
            # Get order lines
            cursor.execute("""
                SELECT ol_i_id, ol_supply_w_id, ol_quantity, ol_amount, ol_delivery_d
                FROM order_line
                WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id = %s
            """, (w_id, d_id, o_id))
            cursor.fetchall()
    
    def _do_delivery(self, cursor, w_id: int):
        """Execute Delivery transaction."""
        o_carrier_id = random.randint(1, 10)
        
        for d_id in range(1, 11):
            # Get oldest new_order
            cursor.execute("""
                SELECT no_o_id FROM new_order
                WHERE no_w_id = %s AND no_d_id = %s
                ORDER BY no_o_id LIMIT 1
            """, (w_id, d_id))
            row = cursor.fetchone()
            if not row:
                continue
            o_id = row[0]
            
            # Delete new_order
            cursor.execute("""
                DELETE FROM new_order
                WHERE no_w_id = %s AND no_d_id = %s AND no_o_id = %s
            """, (w_id, d_id, o_id))
            
            # Update order
            cursor.execute("""
                UPDATE orders SET o_carrier_id = %s
                WHERE o_w_id = %s AND o_d_id = %s AND o_id = %s
                RETURNING o_c_id
            """, (o_carrier_id, w_id, d_id, o_id))
            row = cursor.fetchone()
            if not row:
                continue
            c_id = row[0]
            
            # Update order lines
            cursor.execute("""
                UPDATE order_line SET ol_delivery_d = CURRENT_TIMESTAMP
                WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id = %s
            """, (w_id, d_id, o_id))
            
            # Get total
            cursor.execute("""
                SELECT COALESCE(SUM(ol_amount), 0) FROM order_line
                WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id = %s
            """, (w_id, d_id, o_id))
            total = cursor.fetchone()[0]
            
            # Update customer
            cursor.execute("""
                UPDATE customer SET
                    c_balance = c_balance + %s,
                    c_delivery_cnt = c_delivery_cnt + 1
                WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s
            """, (total, w_id, d_id, c_id))
    
    def _do_stock_level(self, cursor, w_id: int, d_id: int):
        """Execute Stock-Level transaction."""
        threshold = random.randint(10, 20)
        
        # Get next order ID
        cursor.execute("""
            SELECT d_next_o_id FROM district
            WHERE d_w_id = %s AND d_id = %s
        """, (w_id, d_id))
        d_next_o_id = cursor.fetchone()[0]
        
        # Count low stock
        cursor.execute("""
            SELECT COUNT(DISTINCT s_i_id)
            FROM order_line, stock
            WHERE ol_w_id = %s
              AND ol_d_id = %s
              AND ol_o_id < %s
              AND ol_o_id >= %s - 20
              AND s_w_id = %s
              AND s_i_id = ol_i_id
              AND s_quantity < %s
        """, (w_id, d_id, d_next_o_id, d_next_o_id, w_id, threshold))
    
    def _cleanup(self, eval_dir: Path):
        """Clean up evaluation directory."""
        if eval_dir.exists():
            shutil.rmtree(eval_dir, ignore_errors=True)


# =============================================================================
# Convenience Functions
# =============================================================================

def quick_evaluate(source_dir: str, config_path: str = None) -> BenchmarkResult:
    """
    Quick evaluation helper.
    
    Args:
        source_dir: Path to modified PostgreSQL source
        config_path: Path to benchmark config (uses default if None)
    
    Returns:
        BenchmarkResult
    """
    if config_path is None:
        config_path = Path(__file__).parent.parent.parent / "configs" / "benchmark_config.yaml"
    
    evaluator = PostgresEvaluator(str(config_path))
    return evaluator.evaluate(Path(source_dir))


def check_build_only(source_dir: str, config_path: str = None) -> bool:
    """
    Just check if PostgreSQL builds successfully.
    
    Useful for quick validation before full benchmark.
    
    Returns:
        True if build succeeds
    """
    if config_path is None:
        config_path = Path(__file__).parent.parent.parent / "configs" / "benchmark_config.yaml"
    
    evaluator = PostgresEvaluator(str(config_path))
    
    with tempfile.TemporaryDirectory() as temp_dir:
        try:
            evaluator._build_postgres(Path(source_dir), Path(temp_dir))
            return True
        except subprocess.CalledProcessError:
            return False


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python -m openevolve_postgres.evaluator <path_to_postgres_source>")
        print("       python -m openevolve_postgres.evaluator --build-only <path_to_postgres_source>")
        sys.exit(1)
    
    if sys.argv[1] == "--build-only":
        source = sys.argv[2]
        success = check_build_only(source)
        print(f"Build {'succeeded' if success else 'failed'}")
        sys.exit(0 if success else 1)
    else:
        source = sys.argv[1]
        result = quick_evaluate(source)
        
        print("\n" + "=" * 50)
        print("EVALUATION RESULTS")
        print("=" * 50)
        print(f"Success: {result.success}")
        print(f"Build time: {result.build_time:.1f}s")
        print(f"Total time: {result.total_time:.1f}s")
        
        if result.query_times:
            print("\nQuery times:")
            for q, t in sorted(result.query_times.items()):
                print(f"  Q{q}: {t:.2f}s")
        
        print(f"\nMetrics for OpenEvolve:")
        for k, v in result.to_metrics_dict().items():
            print(f"  {k}: {v}")

