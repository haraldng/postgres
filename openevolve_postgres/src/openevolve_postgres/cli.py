#!/usr/bin/env python3
"""
Command-line interface for OpenEvolve PostgreSQL.

Usage:
    openevolve-postgres generate-initial --config CONFIG --output OUTPUT
    openevolve-postgres evaluate PROGRAM_PATH
    openevolve-postgres setup-tpch --postgres-source PATH
    openevolve-postgres setup-tpcc --postgres-source PATH
"""

import argparse
import os
import sys
from pathlib import Path


def cmd_generate_initial(args):
    """Generate initial program file."""
    from .generate_initial_program import generate_initial_program
    
    generate_initial_program(
        config_path=args.config,
        output_path=args.output,
        postgres_source_dir=args.postgres_source
    )


def cmd_evaluate(args):
    """Evaluate a program."""
    from .postgres_evaluator import evaluate
    
    result = evaluate(args.program_path)
    
    print("\n" + "=" * 50)
    print("EVALUATION RESULT")
    print("=" * 50)
    for k, v in result.items():
        if isinstance(v, float):
            print(f"  {k}: {v:.4f}")
        else:
            print(f"  {k}: {v}")


def cmd_setup_tpch(args):
    """Set up TPC-H benchmark data."""
    # Import and run the setup script
    scripts_dir = Path(__file__).parent.parent.parent / "scripts"
    setup_script = scripts_dir / "setup_tpch.py"
    
    if not setup_script.exists():
        print(f"Error: TPC-H setup script not found at {setup_script}")
        print("Make sure you have the full openevolve_postgres repository.")
        sys.exit(1)
    
    # Execute the script
    os.environ["POSTGRES_SOURCE_DIR"] = args.postgres_source
    
    import runpy
    sys.argv = ["setup_tpch.py", "--postgres-source", args.postgres_source]
    runpy.run_path(str(setup_script), run_name="__main__")


def cmd_setup_tpcc(args):
    """Set up TPC-C benchmark data."""
    scripts_dir = Path(__file__).parent.parent.parent / "scripts"
    setup_script = scripts_dir / "setup_tpcc.py"
    
    if not setup_script.exists():
        print(f"Error: TPC-C setup script not found at {setup_script}")
        print("Make sure you have the full openevolve_postgres repository.")
        sys.exit(1)
    
    os.environ["POSTGRES_SOURCE_DIR"] = args.postgres_source
    
    import runpy
    sys.argv = ["setup_tpcc.py", "--postgres-source", args.postgres_source]
    runpy.run_path(str(setup_script), run_name="__main__")


def main():
    parser = argparse.ArgumentParser(
        prog="openevolve-postgres",
        description="Evolutionary optimization for PostgreSQL using OpenEvolve"
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # generate-initial command
    gen_parser = subparsers.add_parser(
        "generate-initial",
        help="Generate initial program file from PostgreSQL source"
    )
    gen_parser.add_argument(
        "--config", 
        default="config.yaml",
        help="Path to config.yaml"
    )
    gen_parser.add_argument(
        "--output",
        default="initial_program.c",
        help="Output file path"
    )
    gen_parser.add_argument(
        "--postgres-source",
        default=None,
        help="Path to PostgreSQL source directory"
    )
    gen_parser.set_defaults(func=cmd_generate_initial)
    
    # evaluate command
    eval_parser = subparsers.add_parser(
        "evaluate",
        help="Evaluate a program file"
    )
    eval_parser.add_argument(
        "program_path",
        help="Path to program file to evaluate"
    )
    eval_parser.set_defaults(func=cmd_evaluate)
    
    # setup-tpch command
    tpch_parser = subparsers.add_parser(
        "setup-tpch",
        help="Set up TPC-H benchmark data"
    )
    tpch_parser.add_argument(
        "--postgres-source",
        required=True,
        help="Path to PostgreSQL source directory"
    )
    tpch_parser.set_defaults(func=cmd_setup_tpch)
    
    # setup-tpcc command
    tpcc_parser = subparsers.add_parser(
        "setup-tpcc",
        help="Set up TPC-C benchmark data"
    )
    tpcc_parser.add_argument(
        "--postgres-source",
        required=True,
        help="Path to PostgreSQL source directory"
    )
    tpcc_parser.set_defaults(func=cmd_setup_tpcc)
    
    args = parser.parse_args()
    
    if args.command is None:
        parser.print_help()
        sys.exit(1)
    
    args.func(args)


if __name__ == "__main__":
    main()

