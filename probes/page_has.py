#!/usr/bin/env python3
"""A page counts as fine only when it answers 200 AND holds the words it should hold. Status alone proves nothing.
Usage: page_has.py URL WORD [WORD ...]"""
import sys, urllib.request, urllib.error
from _p import *
url, words = arg(1), sys.argv[2:]
try:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "whole-review/1"}), timeout=30) as r:
        status, body = getattr(r, "status", None) or 200, r.read(2_000_000).decode("utf-8", "replace")
except urllib.error.HTTPError as e: status, body = e.code, ""
except Exception as e: not_done(f"{url} could not be reached ({type(e).__name__})"); raise SystemExit
num("status", status); num("letters", len(body.strip()))
missing = [w for w in words if w not in body]
num("words_missing", len(missing))
if status != 200: finding(5, "status", f"{url} answers {status}", f"curl -s -o /dev/null -w '%{{http_code}}' {url}")
elif not body.strip(): finding(5, "empty", f"{url} answers 200 and the page is empty", f"curl -s {url} | wc -c")
elif missing: finding(5, "content", f"{url} answers 200 and these words are not on it: {', '.join(missing)}", f"curl -s {url} | grep -c '{missing[0]}'")
