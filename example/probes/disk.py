#!/usr/bin/env python3
"""Example probe: free space of the disk that holds a folder. Usage: disk.py FOLDER"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "probes"))
from _p import *
st = os.statvfs(arg(1, "/"))
num("free_gb", round(st.f_bavail * st.f_frsize / 1024 ** 3, 1)); num("free_pct", round(100 * st.f_bavail / st.f_blocks, 1))
