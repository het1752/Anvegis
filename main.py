#!/usr/bin/env python3
"""Convenience launcher: ``python main.py`` (same as ``python -m anvegis``)."""

import sys

from anvegis.app import main

if __name__ == "__main__":
    sys.exit(main())
