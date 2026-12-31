#!/usr/bin/env python3
"""Entry for the command line and for a timer: runs the package that lies beside this file."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from whole_review.__main__ import main
raise SystemExit(main())
