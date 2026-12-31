"""Shared by the probes: how they speak to the runner. key=value lines are numbers, tab lines are findings, changes and notes."""
import datetime as dt, os, sys

def num(key, value): print(f"{key}={value}")
def finding(weight, key, text, proof="", owner=False): print("\t".join(["FINDING", str(weight), key, " ".join(str(text).split()), proof] + (["owner"] if owner else [])))
def change(text): print("CHANGE\t" + " ".join(str(text).split()))
def note(text): print("NOTE\t" + " ".join(str(text).split()))
def not_done(text): print("NOT_DONE\t" + " ".join(str(text).split()))
def now(): return dt.datetime.now(dt.timezone.utc)
def parse(ts):
    """A time written as 2030-03-08T18:45:50Z, with or without fractions or zone. None when it is not a time."""
    try:
        t = dt.datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
def since(): return parse(os.environ.get("WR_SINCE", "")) or now() - dt.timedelta(days=7)
WHEN = since().strftime("%Y-%m-%d %H:%M UTC")
def run_dir(): return os.environ.get("WR_RUN_DIR") or "."
def last_dir(): return os.environ.get("WR_LAST_DIR") or ""
def arg(n, default=None): return sys.argv[n] if len(sys.argv) > n else default
