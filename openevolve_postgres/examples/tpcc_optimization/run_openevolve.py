#!/usr/bin/env python3
"""
Simple runner for OpenEvolve on PostgreSQL TPC-C optimization.
"""
import sys
import os

# Add parent dirs to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from openevolve.cli import main

if __name__ == "__main__":
    sys.exit(main())

