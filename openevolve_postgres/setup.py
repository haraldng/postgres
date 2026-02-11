#!/usr/bin/env python3
"""Setup script for openevolve_postgres."""

from setuptools import setup, find_packages

setup(
    name="openevolve_postgres",
    version="0.1.0",
    description="Evolutionary optimization for PostgreSQL using OpenEvolve",
    author="OpenEvolve PostgreSQL Contributors",
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    python_requires=">=3.9",
    install_requires=[
        "pyyaml>=6.0",
        "openevolve>=0.2.0",
    ],
    extras_require={
        "dev": [
            "pytest>=7.0",
            "pytest-cov>=4.0",
        ],
        "full": [
            "psycopg2-binary>=2.9",
        ],
    },
    entry_points={
        "console_scripts": [
            "openevolve-postgres=openevolve_postgres.cli:main",
        ],
    },
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: Apache Software License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
    ],
)

