#!/usr/bin/env python3
"""Example probe: how old is the last good backup, from a log with lines 'DATE ok' or 'DATE FAILED'. Usage: backup_age.py LOG TODAY"""
import datetime as dt, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "probes"))
from _p import *
today = dt.date.fromisoformat(arg(2)); good = None; failed = 0
for line in open(arg(1), encoding="utf-8"):
    day, _, word = line.strip().partition(" ")
    if word == "ok": good, failed = dt.date.fromisoformat(day), 0
    elif word: failed += 1
if good is None: finding(5, "never", "there is no good backup on record", arg(1))
else: num("backup_age_days", (today - good).days); num("failed_since", failed)
