"""
Tests for the PostgreSQL benchmark evaluator.

Unit tests run without requiring PostgreSQL to be built.
Integration tests require setup_benchmark.py to have been run first.
"""

import os
import sys
import unittest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evaluator import PostgresEvaluator, BenchmarkResult, quick_evaluate, check_build_only


class TestBenchmarkResult(unittest.TestCase):
    """Test BenchmarkResult dataclass."""
    
    def test_successful_result_metrics(self):
        """Test metrics conversion for successful run."""
        result = BenchmarkResult(
            success=True,
            build_time=60.0,
            total_time=120.0,
            query_times={1: 5.0, 3: 10.0, 7: 15.0}
        )
        
        metrics = result.to_metrics_dict()
        
        self.assertEqual(metrics["success"], 1.0)
        self.assertEqual(metrics["build_time"], 60.0)
        self.assertEqual(metrics["total_time"], 120.0)
        self.assertEqual(metrics["query_1_time"], 5.0)
        self.assertEqual(metrics["query_3_time"], 10.0)
        self.assertEqual(metrics["query_7_time"], 15.0)
        
        # Score should be inverse of time
        self.assertAlmostEqual(metrics["score"], 1000.0 / 120.0, places=2)
        
        print("\n  ✓ Successful result metrics correct")
    
    def test_failed_result_metrics(self):
        """Test metrics conversion for failed run."""
        result = BenchmarkResult(
            success=False,
            error_message="Build failed"
        )
        
        metrics = result.to_metrics_dict()
        
        self.assertEqual(metrics["success"], 0.0)
        self.assertEqual(metrics["score"], 0.0)
        
        print("\n  ✓ Failed result metrics correct")
    
    def test_zero_time_handling(self):
        """Test handling of zero total time."""
        result = BenchmarkResult(
            success=True,
            total_time=0.0
        )
        
        metrics = result.to_metrics_dict()
        
        # Should not crash, score should be 0
        self.assertEqual(metrics["score"], 0.0)
        
        print("\n  ✓ Zero time handled gracefully")


class TestEvaluatorConfig(unittest.TestCase):
    """Test evaluator configuration loading."""
    
    def test_load_config(self):
        """Test loading benchmark configuration."""
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not config_path.exists():
            self.skipTest("benchmark_config.yaml not found")
        
        evaluator = PostgresEvaluator(str(config_path))
        
        # Check config was loaded
        self.assertIn("benchmark", evaluator.config)
        self.assertIn("build", evaluator.config)
        self.assertIn("database", evaluator.config)
        
        print("\n  ✓ Configuration loaded successfully")
    
    def test_workspace_creation(self):
        """Test that workspace directory is created."""
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not config_path.exists():
            self.skipTest("benchmark_config.yaml not found")
        
        evaluator = PostgresEvaluator(str(config_path))
        
        # Workspace should exist
        self.assertTrue(evaluator.workspace.exists())
        
        print(f"\n  ✓ Workspace exists at {evaluator.workspace}")


class TestEvaluatorMocked(unittest.TestCase):
    """Test evaluator with mocked subprocess calls."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not self.config_path.exists():
            self.skipTest("benchmark_config.yaml not found")
        
        self.temp_dir = tempfile.mkdtemp()
        self.mock_source = Path(self.temp_dir) / "postgres_source"
        self.mock_source.mkdir(parents=True)
        
        # Create minimal mock source structure
        (self.mock_source / "src").mkdir()
        (self.mock_source / "meson.build").touch()
    
    def tearDown(self):
        """Clean up."""
        if hasattr(self, 'temp_dir') and Path(self.temp_dir).exists():
            shutil.rmtree(self.temp_dir)
    
    @patch('evaluator.subprocess.run')
    @patch('evaluator.subprocess.Popen')
    def test_build_commands(self, mock_popen, mock_run):
        """Test that correct build commands are called."""
        mock_run.return_value = Mock(returncode=0, stdout=b'', stderr=b'')
        mock_popen.return_value = Mock()
        mock_popen.return_value.wait = Mock()
        
        evaluator = PostgresEvaluator(str(self.config_path))
        build_system = evaluator.config["build"]["system"]
        
        # Only test the build step
        try:
            with tempfile.TemporaryDirectory() as eval_dir:
                evaluator._build_postgres(self.mock_source, Path(eval_dir))
        except Exception:
            pass  # May fail after build commands
        
        # Check appropriate build commands were called
        calls = [str(c) for c in mock_run.call_args_list]
        
        if build_system == "meson":
            build_calls = [c for c in calls if 'meson' in c]
            self.assertGreater(len(build_calls), 0, "Meson should be called")
            print("\n  ✓ Meson build commands issued correctly")
        else:  # make
            build_calls = [c for c in calls if 'configure' in c or 'make' in c]
            self.assertGreater(len(build_calls), 0, "Configure/make should be called")
            print("\n  ✓ Make build commands issued correctly")
    
    def test_query_list_parsing(self):
        """Test parsing of query list from config."""
        evaluator = PostgresEvaluator(str(self.config_path))
        
        tpch_config = evaluator.config["benchmark"]["tpch"]
        queries = tpch_config.get("queries", "all")
        
        if queries == "all":
            queries = list(range(1, 23))
        
        self.assertIsInstance(queries, list)
        self.assertGreater(len(queries), 0)
        
        print(f"\n  ✓ Queries to run: {queries}")


class TestTPCHQueries(unittest.TestCase):
    """Test TPC-H query file handling."""
    
    def test_query_files_exist(self):
        """Check if query files were created by setup."""
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not config_path.exists():
            self.skipTest("benchmark_config.yaml not found")
        
        import yaml
        with open(config_path) as f:
            config = yaml.safe_load(f)
        
        queries_dir = config["benchmark"]["tpch"].get("queries_dir")
        
        if not queries_dir or not Path(queries_dir).exists():
            self.skipTest("TPC-H queries not set up - run setup_benchmark.py first")
        
        queries_dir = Path(queries_dir)
        
        # Check for some query files
        expected_queries = config["benchmark"]["tpch"].get("queries", [1, 3, 5, 6, 7])
        
        for q in expected_queries:
            query_file = queries_dir / f"q{q}.sql"
            self.assertTrue(query_file.exists(), f"Query file {query_file} should exist")
        
        print(f"\n  ✓ Found query files for: {expected_queries}")


class TestSnapshotUsage(unittest.TestCase):
    """Test database snapshot functionality."""
    
    def test_snapshot_path_in_config(self):
        """Check if snapshot path is configured."""
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not config_path.exists():
            self.skipTest("benchmark_config.yaml not found")
        
        import yaml
        with open(config_path) as f:
            config = yaml.safe_load(f)
        
        snapshot_path = config["database"].get("snapshot_path")
        
        if snapshot_path is None:
            print("\n  ⚠ No snapshot configured - run setup_benchmark.py")
            return
        
        if Path(snapshot_path).exists():
            print(f"\n  ✓ Snapshot exists at {snapshot_path}")
        else:
            print(f"\n  ⚠ Snapshot path configured but doesn't exist: {snapshot_path}")


class TestIntegration(unittest.TestCase):
    """
    Integration tests that require full setup.
    
    Skip these if setup_benchmark.py hasn't been run.
    """
    
    @classmethod
    def setUpClass(cls):
        """Check if integration tests can run."""
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        
        if not config_path.exists():
            cls.can_run = False
            return
        
        import yaml
        with open(config_path) as f:
            config = yaml.safe_load(f)
        
        # Check if setup has been completed
        snapshot_path = config["database"].get("snapshot_path")
        cls.can_run = snapshot_path and Path(snapshot_path).exists()
    
    def setUp(self):
        if not self.can_run:
            self.skipTest("Integration tests require setup_benchmark.py to be run first")
    
    def test_full_evaluation_baseline(self):
        """Test full evaluation on unmodified PostgreSQL."""
        # This test takes several minutes to run
        # Only run if explicitly requested
        if not os.environ.get("RUN_SLOW_TESTS"):
            self.skipTest("Set RUN_SLOW_TESTS=1 to run slow integration tests")
        
        config_path = Path(__file__).parent / "benchmark_config.yaml"
        postgres_source = Path(__file__).parent.parent  # Assuming openevolve_postgres is in postgres/
        
        result = quick_evaluate(str(postgres_source), str(config_path))
        
        print(f"\n  Build time: {result.build_time:.1f}s")
        print(f"  Benchmark time: {result.benchmark_time:.1f}s")
        print(f"  Total time: {result.total_time:.1f}s")
        
        if result.query_times:
            print("  Query times:")
            for q, t in sorted(result.query_times.items()):
                print(f"    Q{q}: {t:.2f}s")
        
        # The test passes if evaluation completes without error
        # Success depends on benchmark queries being valid
        print(f"\n  Evaluation {'succeeded' if result.success else 'failed'}")
        if result.error_message:
            print(f"  Error: {result.error_message}")


if __name__ == "__main__":
    print("=" * 60)
    print("PostgreSQL Evaluator Tests")
    print("=" * 60)
    print("\nNote: Some tests require setup_benchmark.py to have been run.")
    print("Run 'python setup_benchmark.py' first for full test coverage.")
    print("=" * 60)
    
    unittest.main(verbosity=2)
