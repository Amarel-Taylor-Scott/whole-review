"""Runs the steps of steps.json and decides for each: done, done with findings, or not done (and why).

A step never counts as done because its program ended quietly. It is done only when every command answered in time,
the answer looked like an answer, and every number the step needs was found in it and can be true.
"""
from __future__ import annotations

import ast
import datetime as dt
import glob
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
DONE, FOUND, NOT_DONE = "done", "done, with findings", "not done"
CAP = 2_000_000          # bytes of output kept per command
SECRET = re.compile(r"(?i)\b(bearer\s+[a-z0-9._\-]{16,}|(?:sk|pk|ghp|gho|ghs|xox[abp])[-_][a-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|AKIA[0-9A-Z]{12,})")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def stamp(t: dt.datetime | None = None) -> str:
    return (t or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_settings(path: Path | None = None) -> dict:
    s = json.loads((path or PKG / "settings.json").read_text(encoding="utf-8"))
    for key, env in (("page_dir", "WR_PAGE_DIR"), ("state_dir", "WR_STATE_DIR"), ("steps", "WR_STEPS")):
        if os.environ.get(env):
            s[key] = os.environ[env]
    def deep(v):
        if isinstance(v, str): return fill(v, {})
        if isinstance(v, list): return [deep(x) for x in v]
        if isinstance(v, dict): return {k: deep(x) for k, x in v.items()}
        return v
    return deep(s)          # words the settings do not know, such as {title} of a task, stay as they are


def fill(text: str, more: dict) -> str:
    """Placeholders in steps.json and settings.json: {pkg}, {home}, and the folders of this run."""
    words = {"pkg": str(PKG), "home": os.path.expanduser("~"), **more}
    return re.sub(r"\{(\w+)\}", lambda m: str(words.get(m.group(1), m.group(0))), text)


# ---------- a small, safe reader for the "if" lines of steps.json ----------

class Unknown(Exception):
    """A name in a condition has no value. The condition then does not hold; it is never guessed."""


def holds(expr: str, values: dict) -> bool:
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float, str, bool)): return n.value
        if isinstance(n, ast.Name):
            v = values.get(n.id)
            if v is None: raise Unknown(n.id)
            return v
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.Not)):
            v = ev(n.operand); return -v if isinstance(n.op, ast.USub) else not v
        if isinstance(n, ast.BinOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.BoolOp):
            vs = [ev(v) for v in n.values]; return all(vs) if isinstance(n.op, ast.And) else any(vs)
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, right in zip(n.ops, n.comparators):
                r = ev(right)
                if not CMP[type(op)](left, r): return False
                left = r
            return True
        raise ValueError(f"not allowed in a condition: {ast.dump(n)[:60]}")
    try:
        return bool(ev(ast.parse(expr, mode="eval")))
    except (Unknown, ZeroDivisionError, TypeError):
        return False


OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}
CMP = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
       ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


def rx_of(spec: dict) -> str:
    """A number is found by its own pattern, or as a line key=value that our probes write."""
    return spec["regex"] if "regex" in spec else "^" + re.escape(spec.get("key", "\0")) + r"=(.+)$" if "key" in spec else "("


def check_steps(steps: list[dict]) -> list[str]:
    """What is wrong with the list of steps itself. Empty when it can be run."""
    bad, seen = [], set()
    for s in steps:
        sid = s.get("id", "?")
        if sid in seen: bad.append(f"{sid}: the id stands twice")
        seen.add(sid)
        for k in ("id", "title", "question", "commands"):
            if not s.get(k): bad.append(f"{sid}: '{k}' is missing")
        names = set()
        for c in s.get("commands", []):
            if not c.get("name") or not c.get("argv") or not c.get("timeout"): bad.append(f"{sid}: a command needs name, argv and timeout")
            names.add(c.get("name"))
            for rx in filter(None, [c.get("must_match")]):
                try: re.compile(rx)
                except re.error as e: bad.append(f"{sid}: must_match of {c.get('name')}: {e}")
        for n, spec in s.get("numbers", {}).items():
            if spec.get("from") not in names: bad.append(f"{sid}: number {n} reads from a command that is not there")
            try: re.compile(rx_of(spec))
            except re.error as e: bad.append(f"{sid}: number {n}: {e}")
        for n in s.get("require", []):
            if n not in s.get("numbers", {}): bad.append(f"{sid}: needs number {n}, which is not defined")
        for f in s.get("findings", []):
            if not f.get("key") or not f.get("say") or "if" not in f: bad.append(f"{sid}: a finding needs key, if and say")
            else:
                try: ast.parse(f["if"], mode="eval")
                except SyntaxError: bad.append(f"{sid}: finding {f['key']}: the condition can not be read")
    return bad


# ---------- running one command ----------

def program_gone(argv: list[str]) -> str | None:
    """The path of the program when it does not exist any more."""
    import shutil
    head = argv[0]
    if os.sep in head:
        if not os.path.exists(head): return head
    elif not shutil.which(head): return head
    if os.path.basename(head).startswith("python") and len(argv) > 1 and argv[1].endswith(".py") and not os.path.exists(argv[1]):
        return argv[1]
    return None


def run_command(argv: list[str], timeout: float, cwd: str | None = None, env: dict | None = None, stdin: str | None = None) -> dict:
    gone = program_gone(argv)
    if gone:
        return {"state": "gone", "detail": gone, "out": "", "exit": None, "seconds": 0.0}
    t0 = time.time()
    try:
        p = subprocess.Popen(argv, cwd=cwd, env={**os.environ, **(env or {})}, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        return {"state": "gone", "detail": f"{argv[0]} ({type(e).__name__})", "out": "", "exit": None, "seconds": 0.0}
    try:
        raw, _ = p.communicate(stdin.encode() if stdin is not None else None, timeout=timeout)
        state = "ended"
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError: pass
        try: raw, _ = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            raw, _ = p.communicate()
        state = "hung"
    out = SECRET.sub("[hidden]", (raw or b"")[:CAP].decode("utf-8", "replace"))
    return {"state": state, "detail": "", "out": out, "exit": p.returncode, "seconds": round(time.time() - t0, 1)}


def last_line(text: str) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    return lines[-1][:200] if lines else ""


def newest_age_days(pattern: str) -> float | None:
    files = glob.glob(pattern)
    return None if not files else (time.time() - max(os.path.getmtime(f) for f in files)) / 86400


def as_number(text: str, kind: str):
    if kind == "text": return text.strip()
    t = text.replace(",", "").strip()
    return int(float(t)) if kind == "int" else float(t)


# ---------- running one step ----------

def run_step(step: dict, ctx: dict, prev: dict | None, log=print) -> dict:
    """ctx: run_dir, last_dir, since. prev: the same step of the run before (its numbers), or None."""
    words = {"run_dir": ctx["run_dir"], "last_dir": ctx.get("last_dir") or "", "since": ctx["since"]}
    env = {"WR_RUN_DIR": ctx["run_dir"], "WR_LAST_DIR": ctx.get("last_dir") or "", "WR_SINCE": ctx["since"], "PYTHONDONTWRITEBYTECODE": "1"}
    res = {"id": step["id"], "title": step["title"], "question": step["question"], "status": DONE, "why_not": [], "numbers": {}, "labels": {},
           "findings": [], "changes": [], "notes": [], "commands": [], "started": stamp()}
    outs: dict[str, str] = {}
    out_dir = Path(ctx["run_dir"]) / "out"; out_dir.mkdir(parents=True, exist_ok=True)

    failed_cmds: set[str] = set()

    def not_done(why: str, cmd: str = ""):
        res["status"] = NOT_DONE; res["why_not"].append(why)
        if cmd: failed_cmds.add(cmd)

    def find(key, weight, text, proof="", owner=False):
        res["findings"].append({"step": step["id"], "key": f"{step['id']}/{key}", "weight": max(1, min(5, int(weight))), "text": text.strip(), "proof": proof, "for_owner": bool(owner)})

    for c in step["commands"]:
        argv = [fill(a, words) for a in c["argv"]]
        shown = " ".join(argv)
        rec = {"name": c["name"], "command": shown}
        older = c.get("only_if_older")
        if older:
            age = newest_age_days(fill(older["glob"], words))
            if age is not None and age < older["days"]:
                rec.update(state="not needed", note=f"the last result is {age:.1f} days old (it is run again after {older['days']})")
                res["commands"].append(rec); res["notes"].append(f"{c['name']}: {rec['note']}"); outs[c["name"]] = ""
                continue
        r = run_command(argv, c["timeout"], fill(c["cwd"], words) if c.get("cwd") else None, {**env, **{k: fill(v, words) for k, v in c.get("env", {}).items()}})
        text = r["out"]
        if r["state"] == "ended" and c.get("reader") and text.strip():
            rd = run_command([fill(a, words) for a in c["reader"]], 60, None, env, stdin=text)
            (out_dir / f"{step['id']}.{c['name']}.raw.txt").write_text(text, encoding="utf-8")
            if rd["state"] != "ended" or rd["exit"] != 0:
                not_done(f"{c['name']}: the answer could not be read ({last_line(rd['out']) or rd['state']})", c["name"])
            text = rd["out"]
        f = out_dir / f"{step['id']}.{c['name']}.txt"
        f.write_text(text, encoding="utf-8"); os.chmod(f, 0o600)
        rec.update(state=r["state"], exit=r["exit"], seconds=r["seconds"], output=str(f))
        res["commands"].append(rec); outs[c["name"]] = text
        ok, bad_exit = c.get("ok_exit", [0]), c.get("finding_exit", [])
        if r["state"] == "gone": not_done(f"{c['name']}: its program is gone ({r['detail']})", c["name"]); continue
        if r["state"] == "hung": not_done(f"{c['name']}: no answer within {c['timeout']} seconds, stopped", c["name"]); continue
        crashed = "Traceback (most recent call last)" in text
        if r["exit"] not in ok + bad_exit or (crashed and r["exit"] != 0):
            not_done(f"{c['name']}: {'the program crashed' if crashed else 'ended with code ' + str(r['exit'])} ({last_line(text)})", c["name"]); continue
        if not text.strip() and not c.get("may_be_silent"):
            not_done(f"{c['name']}: answered nothing", c["name"]); continue
        if c.get("must_match") and not re.search(c["must_match"], text, re.M):
            not_done(f"{c['name']}: the answer does not look like an answer (first words: {text.strip()[:80]!r})", c["name"]); continue
        if r["exit"] in bad_exit:
            find(f"{c['name']}-says-no", c.get("finding_weight", 3), f"{c.get('finding_say', step['title'] + ': ' + c['name'] + ' reports a fault')}: {last_line(text)}", shown, c.get("for_owner", False))
        for line in text.splitlines():           # lines our own probes write
            p = line.split("\t")
            if p[0] == "FINDING" and len(p) >= 4:
                try: find(p[2], int(p[1]), p[3], p[4] if len(p) > 4 else shown, len(p) > 5 and p[5] == "owner")
                except ValueError: not_done(f"{c['name']}: a finding line can not be read")
            elif p[0] == "CHANGE" and len(p) >= 2: res["changes"].append(p[1])
            elif p[0] == "NOTE" and len(p) >= 2: res["notes"].append(p[1])
            elif p[0] == "NOT_DONE" and len(p) >= 2: not_done(f"{c['name']}: {p[1]}", c["name"])

    impossible: set[str] = set()
    for name, spec in step.get("numbers", {}).items():
        m = re.search(rx_of(spec), outs.get(spec["from"], ""), re.M)
        if not m: continue
        try: v = as_number(m.group(1), spec.get("type", "float"))
        except ValueError: continue
        if isinstance(v, (int, float)) and (("min" in spec and v < spec["min"]) or ("max" in spec and v > spec["max"])):
            not_done(f"{spec.get('label', name)} = {v} can not be true (allowed {spec.get('min', '')} to {spec.get('max', '')})"); impossible.add(name); continue
        res["numbers"][name] = v; res["labels"][name] = spec.get("label", name)
    for name in step.get("require", []):
        if name not in res["numbers"] and name not in impossible:
            skipped = any(x.get("state") == "not needed" and x["name"] == step["numbers"][name]["from"] for x in res["commands"])
            if not skipped and step["numbers"][name]["from"] not in failed_cmds: not_done(f"the answer did not hold the number '{step['numbers'][name].get('label', name)}'")

    values = dict(res["numbers"])
    for k, v in ((prev or {}).get("numbers") or {}).items(): values[f"prev_{k}"] = v
    if res["status"] != NOT_DONE:
        for f in step.get("findings", []):
            if holds(f["if"], values):
                find(f["key"], f.get("weight", 3), fill(f["say"], {k: (f"{v:,.2f}".rstrip("0").rstrip(".") if isinstance(v, float) else v) for k, v in values.items()}),
                     fill(f["proof"], words) if f.get("proof") else "; ".join(x["command"] for x in res["commands"]), f.get("for_owner", False))
        for k, v in res["numbers"].items():
            old = (prev or {}).get("numbers", {}).get(k)
            if old is not None and old != v and isinstance(v, (int, float)) and not step["numbers"][k].get("quiet"):
                res["changes"].append(f"{res['labels'][k]}: {fmt(old)} before, {fmt(v)} now")
        if res["findings"]: res["status"] = FOUND
    res["finished"] = stamp()
    return res


def fmt(v) -> str:
    if isinstance(v, float): return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int): return f"{v:,}"
    return str(v)


# ---------- a whole run ----------

def last_run(state_dir: Path) -> tuple[Path, dict] | tuple[None, None]:
    runs = sorted(p for p in (state_dir / "runs").glob("*/run.json"))
    for p in reversed(runs):
        try: return p.parent, json.loads(p.read_text(encoding="utf-8"))
        except ValueError: continue
    return None, None


def window_start(state: Path, start: dt.datetime, settings: dict) -> str:
    """From when "since the last run" counts. Numbers are compared with the run just before. But counts over a stretch of time
    (releases, sessions, tasks done) look back to the newest run that is at least window_min_hours old, so that a second run
    on the same day does not shrink the stretch to minutes and make its findings vanish."""
    edge = start - dt.timedelta(hours=settings.get("window_min_hours", 20))
    for p in sorted((state / "runs").glob("*/run.json"), reverse=True):
        try: t = json.loads(p.read_text(encoding="utf-8")).get("started", "")
        except ValueError: continue
        if t and t <= stamp(edge): return t
    return stamp(start - dt.timedelta(days=settings.get("first_run_looks_back_days", 7)))


def run_all(settings: dict, only: list[str] | None = None, log=print) -> tuple[Path, dict]:
    state = Path(settings["state_dir"]); steps = json.loads(Path(settings["steps"]).read_text(encoding="utf-8"))["steps"]
    bad = check_steps(steps)
    if bad: raise SystemExit("steps.json can not be run:\n  " + "\n  ".join(bad))
    last_dir, last = last_run(state)
    start = now()
    run_dir = state / "runs" / start.strftime("%Y-%m-%dT%H%M%SZ"); run_dir.mkdir(parents=True, exist_ok=False); os.chmod(run_dir, 0o700)
    since = window_start(state, start, settings)
    ctx = {"run_dir": str(run_dir), "last_dir": str(last_dir) if last_dir else "", "since": since}
    prev = {s["id"]: s for s in (last or {}).get("steps", [])}
    out = {"started": stamp(start), "since": since, "last_run": (last or {}).get("started"), "steps_file": settings["steps"], "steps": [], "left_out": []}
    for s in steps:
        if only and s["id"] not in only and s["id"].split("_")[0] not in only:
            out["left_out"].append(s["id"]); continue
        log(f"{s['id']}: {s['question']}", flush=True) if log is print else log(f"{s['id']}: {s['question']}")
        r = run_step(s, ctx, prev.get(s["id"]), log)
        was = prev.get(s["id"], {}).get("status")
        if was and was != r["status"] and NOT_DONE in (was, r["status"]):
            r["changes"].append(f"this step was '{was}' in the run before and is '{r['status']}' now")
        log(f"   -> {r['status']}" + (": " + "; ".join(r["why_not"]) if r["why_not"] else "") + (f" ({len(r['findings'])} findings)" if r["findings"] else ""))
        out["steps"].append(r)
        (run_dir / "run.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    out["finished"] = stamp()
    old_keys = {f["key"] for s in (last or {}).get("steps", []) for f in s.get("findings", [])}
    new_keys = {f["key"] for s in out["steps"] for f in s["findings"]}
    ran = {s["id"] for s in out["steps"]}
    out["findings_new"] = sorted(new_keys - old_keys) if last else []
    out["findings_gone"] = sorted(k for k in old_keys - new_keys if k.split("/")[0] in ran and next(s for s in out["steps"] if s["id"] == k.split("/")[0])["status"] != NOT_DONE)
    (run_dir / "run.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return run_dir, out


def counts(run: dict) -> dict:
    c = {DONE: 0, FOUND: 0, NOT_DONE: 0}
    for s in run["steps"]: c[s["status"]] += 1
    c["left_out"] = len(run.get("left_out", []))
    c["all"] = len(run["steps"]) + c["left_out"]
    return c


def complete(run: dict) -> bool:
    c = counts(run)
    return c[NOT_DONE] == 0 and c["left_out"] == 0 and bool(run.get("finished"))
