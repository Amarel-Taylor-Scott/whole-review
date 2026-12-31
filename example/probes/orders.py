#!/usr/bin/env python3
"""Example probe: orders and refunds of the last 7 days from a CSV file (day, orders, refunds). Usage: orders.py FILE"""
import csv, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "probes"))
from _p import *
rows = list(csv.DictReader(open(arg(1), encoding="utf-8")))[-7:]
orders = sum(int(r["orders"]) for r in rows); refunds = sum(int(r["refunds"]) for r in rows)
num("orders_7_days", orders); num("refunds_7_days", refunds); num("refund_share_pct", round(100 * refunds / orders, 1) if orders else 0)
note("last day in the file: " + rows[-1]["day"])
