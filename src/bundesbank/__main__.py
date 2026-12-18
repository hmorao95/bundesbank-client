"""
This module runs the command-line interface as ``python -m bundesbank``.

The ``bundesbank`` console script runs the same :func:`bundesbank.cli.cli`.
"""

from bundesbank.cli import cli  # For the console-script entry point

if __name__ == "__main__":
    cli()
