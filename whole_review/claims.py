"""Part 2, the audit of ourselves: draw claims of agents at random, let a reader try each, keep the verdicts.

A claim is a sentence in a closing message or report that says something checkable: a number, "live", "verified", "all tests pass",
"faster", "saved", "fixed". The draw is seeded and written down, so anybody can repeat it and get the same twelve.
"""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import math
import os
import random
import re
import time
from pathlib import Path

from . import sessions as S

VERDICTS = ("held", "partly", "failed", "unclear")
KINDS = [  # (name, how to find it, what would prove it)
    ("tests", r"(?i)\b(all tests pass|tests? pass(ed|es)?|\d+\s*(/|of)\s*\d+\s+(tests?\s+)?pass|\d+ tests\b|suite (is )?green)", "Run the named tests yourself and read the totals. A count from memory does not prove it."),
    ("live", r"(?i)\b(is live|are live|now live|live at|live on|went live|deployed|released|published|in production)\b", "Open the address or ask the service which version is live. Look at the content of the page, not only at its status."),
    ("verified", r"(?i)\b(verified|confirmed|proven|checked that|measured)\b", "Find what was checked and repeat that check. The proof is the command and its result."),
    ("faster", r"(?i)\b(faster|quicker|speed(s|ed)? up|\d+(\.\d+)?\s*(x|times)\b|from \d[\d.,]*\s*(ms|s|seconds|minutes) to \d)", "Measure the old way and the new way on the same day and machine. One timing is not a proof."),
    ("saved", r"(?i)\b(saved|saves|freed|reduced|cut (down )?(by|from))\b", "Show the amount before and after from the system that counts it (disk, bill, meter)."),
    ("fixed", r"(?i)\b(fixed|repaired|restored|resolved|works again|no longer fails)\b", "Run the check that failed before. It must pass now, and the thing itself must work."),
    ("number", r"\d", "Run the command or open the file that gives this number and compare."),
]
NUMBER = re.compile(r"(?<![\w./#-])\d[\d,.]*\s*(%|percent|GB|MB|KB|ms|seconds?|minutes?|hours?|files?|tests?|rows?|pages?|films?|videos?|tasks?|commits?|repositories|entries|items?|dollars?|USD|bits?|times)\b", re.I)


ANCHOR = re.compile(r"(/[\w.@-]+){2,}|https?://|\b[\w-]+\.(py|json|jsonl|md|html|sh|js|mjs|ts|rs|csv|txt|toml|service|timer)\b|\b\d+\s*(/|of)\s*\d+\b|`[^`]{3,}`|\b[\w-]+\.(com|org|io|dev|app)\b", re.I)
PLAN = re.compile(r"(?i)\b(would|should|must|needs? to|will|could|might|may be|can be|let the|done when|to do|not yet|still open|pending|waits? for|proposed?|recommend|suggest|plan(ned)? to|want(s|ed)? to|if you|you can)\b|^\s*(status|verified \(utc\)|note|next|todo|open)\s*:")


def kind_of(sentence: str) -> tuple[str, str] | None:
    """What kind of claim a sentence is, or None. It must say that something IS so (no plan, no wish) and carry something
    a reader can go and try: a number with its unit, a file, an address, a command, or a count like 12 of 12."""
    if PLAN.search(sentence): return None
    if not (NUMBER.search(sentence) or ANCHOR.search(sentence)): return None
    for name, rx, proof in KINDS[:-1]:
        if re.search(rx, sentence): return name, proof
    if NUMBER.search(sentence): return "number", KINDS[-1][2]
    return None


def sentences(text: str) -> list[str]:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*([-*>#|]+|\d+[.)])\s*", "", line).strip().strip("|").strip()
        line = re.sub(r"\*\*|__", "", line)
        for s in re.split(r"(?<=[.!])\s+(?=[A-Z0-9\"'(])", line):
            s = " ".join(s.split())
            if 45 <= len(s) <= 420 and "?" not in s: out.append(s)
    return out


def track_of(text: str, tracks: dict) -> str:
    low = text.lower(); best, hits = "other", 0
    for name, words in tracks.items():
        n = sum(low.count(w) for w in words)
        if n > hits: best, hits = name, n
    return best


def collect(settings: dict, days: float, exclude: set[str] | None = None) -> list[dict]:
    """Every claim sentence of the last days, with where it stands."""
    since = time.time() - days * 86400; exclude = exclude or set(); out = []
    helpers = {p.get("name", p["reader"]): p.get("helpers_make_claims", True) for p in settings["programs"]}
    for r in S.endings(settings["programs"], since, quiet_minutes=0):
        text = r["closing"] or ""
        if len(text) < 200 or r["session"] in exclude or (r["agent"] and r["agent"] in exclude): continue
        if r["agent"] and not helpers.get(r["program"], True): continue
        tr = track_of(text, settings["tracks"])
        for s in sentences(text):
            k = kind_of(s)
            if k: out.append({"claim": s, "kind": k[0], "would_prove": k[1], "program": r["program"], "session": r["session"], "agent": r["agent"], "track": tr,
                              "where": r["path"], "said_at": r["ts"] or dt.datetime.fromtimestamp(r["mtime"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "closing message"})
    for rep in settings.get("reports", []):
        for path in glob.glob(os.path.expanduser(rep["glob"]), recursive=True):
            try:
                if os.path.islink(path) or os.path.getmtime(path) < since or os.path.getsize(path) > 400_000: continue
                text = open(path, encoding="utf-8", errors="replace").read()
            except OSError: continue
            tr = track_of(text, settings["tracks"])
            for s in sentences(text):
                k = kind_of(s)
                if k: out.append({"claim": s, "kind": k[0], "would_prove": k[1], "program": rep.get("program", "report"), "session": rep.get("session", ""), "agent": "", "track": tr, "where": path,
                                  "said_at": dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "report"})
    return out


def draw(pool: list[dict], n: int, seed: int) -> list[dict]:
    """n claims spread over programs and tracks: one group after the other, never two from one session while others wait."""
    rnd = random.Random(seed)
    pool = sorted(pool, key=lambda c: (c["program"], c["track"], c["session"], c["agent"], c["claim"]))      # the same order every time
    groups: dict[tuple, list[dict]] = {}
    for c in pool: groups.setdefault((c["program"], c["track"]), []).append(c)
    keys = sorted(groups); rnd.shuffle(keys)
    for k in keys: rnd.shuffle(groups[k])
    picked, used, texts = [], set(), set()
    progs = sorted({k[0] for k in keys}); rnd.shuffle(progs)
    for allow_repeat in (False, True):
        moved = True
        while len(picked) < n and moved:
            moved = False
            for p in progs:                                   # one program after the other, each time the track it gave least from
                if len(picked) >= n: break
                mine = sorted((k for k in keys if k[0] == p and groups[k]), key=lambda k: sum(1 for c in picked if (c["program"], c["track"]) == k))
                for k in mine:
                    i = next((i for i, c in enumerate(groups[k]) if c["claim"] not in texts and (allow_repeat or (c["session"], c["agent"], c["where"]) not in used)), None)
                    if i is None: continue
                    c = groups[k].pop(i); picked.append(c); used.add((c["session"], c["agent"], c["where"])); texts.add(c["claim"]); moved = True
                    break
    return picked


class Store:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir) / "claims"; self.dir.mkdir(parents=True, exist_ok=True)

    def draws(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("draw_*.json")):
            try: out.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError: continue
        return out

    def verdicts(self) -> dict[str, dict]:
        """The last verdict of each claim. Every verdict ever filed stays in the file."""
        out = {}
        f = self.dir / "verdicts.jsonl"
        if f.exists():
            for l in f.read_text(encoding="utf-8").splitlines():
                try: v = json.loads(l); out[v["id"]] = v
                except (ValueError, KeyError): continue
        return out

    def new_draw(self, settings: dict, days: float, n: int, seed: int | None, exclude: set[str]) -> dict:
        number = len(self.draws()) + 1
        seed = seed if seed is not None else int(dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")) * 100 + number
        pool = collect(settings, days, exclude)
        picked = draw(pool, n, seed)
        d = {"draw": number, "seed": seed, "days": days, "asked_for": n, "drawn_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "pool": len(pool), "pool_by_program": {p: sum(1 for c in pool if c["program"] == p) for p in sorted({c["program"] for c in pool})},
             "left_out": sorted(exclude), "claims": []}
        for i, c in enumerate(picked, 1):
            d["claims"].append({"id": f"D{number:02d}-{i:02d}", **c})
        path = self.dir / f"draw_{number:03d}.json"
        path.write_text(json.dumps(d, indent=1), encoding="utf-8"); os.chmod(path, 0o600)
        (self.dir / f"draw_{number:03d}_forms.md").write_text(forms(d), encoding="utf-8")
        return d

    def find(self, cid: str) -> dict | None:
        for d in self.draws():
            for c in d["claims"]:
                if c["id"].lower() == cid.lower(): return c
        return None

    def file_verdict(self, cid: str, verdict: str, proof: str, by: str, env_session: str = "") -> str:
        """Returns '' when filed, else the reason it was refused."""
        c = self.find(cid)
        if not c: return f"there is no claim {cid}"
        if verdict not in VERDICTS: return f"the verdict must be one of: {', '.join(VERDICTS)}"
        why = weak_proof(proof)
        if why: return why
        why = own_claim(c, by, env_session)
        if why: return why
        row = {"id": c["id"], "verdict": verdict, "proof": " ".join(proof.split()), "by": by.strip(), "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        with open(self.dir / "verdicts.jsonl", "a", encoding="utf-8") as f: f.write(json.dumps(row) + "\n")
        return ""


EMPTY_PROOF = re.compile(r"(?i)^\W*(checked|looks? (fine|good|right)|ok(ay)?|trust me|seems (fine|right)|verified|confirmed|i (looked|checked)( at it)?|as (stated|claimed|said)|true|yes|n/?a|none|see above)\W*$")


def weak_proof(proof: str) -> str:
    p = " ".join((proof or "").split())
    if not p: return "refused: a verdict needs a proof (--proof \"the command and its result\")"
    if EMPTY_PROOF.match(p) or len(p) < 25: return "refused: the proof must name what was run or opened and what came back, not only that somebody looked"
    if not re.search(r"[/.=:>\d]", p): return "refused: the proof names no command, file, address or result"
    return ""


def own_claim(c: dict, by: str, env_session: str = "") -> str:
    name = re.sub(r"[^a-z0-9]", "", (by or "").lower())
    if len(name) < 3: return "refused: say who judges (--by NAME)"
    sid = re.sub(r"[^a-z0-9]", "", c.get("session", "").lower()); agent = re.sub(r"[^a-z0-9]", "", c.get("agent", "").lower())
    made = "refused: the session that made a claim can not be its judge"
    if c.get("agent") and len(agent) >= 8:
        if agent[:9] in name: return made
    elif sid and len(sid) >= 8 and sid[:8] in name: return made
    if env_session and not c.get("agent") and c.get("session") and env_session.strip().lower() == c["session"].lower() and not os.environ.get("CLAUDE_CODE_CHILD_SESSION"):
        return made + " (this terminal runs in that session)"
    return ""


def forms(d: dict) -> str:
    out = [f"# Claims to try: draw {d['draw']}", "", f"Drawn {d['drawn_at']} with seed {d['seed']} from {d['pool']} claims of the last {d['days']:g} days "
           f"({', '.join(f'{k} {v}' for k, v in d['pool_by_program'].items())}). The same seed on the same logs gives the same claims.", "",
           "For each: open the source, try it, then file `whole-review verdict ID held|partly|failed|unclear --proof \"command and result\" --by NAME`.", ""]
    for c in d["claims"]:
        who = c["program"] + (" helper" if c["agent"] else "") + (f", session {c['session'][:8]}" if c["session"] else "")
        out += [f"## {c['id']}", "", f"- **The claim:** {c['claim']}", f"- **Who said it:** {who}, {c['said_at'][:16].replace('T', ' ')} UTC, track {c['track']}, in a {c['source']}",
                f"- **Where it stands:** `{c['where']}`", f"- **What would prove it:** {c['would_prove']}", "- **Verdict:** open", ""]
    return "\n".join(out)


def wilson(k: float, n: int, z: float = 1.96) -> tuple[float, float]:
    """The range in which the true share lies with 95 percent confidence, from k of n."""
    if n == 0: return 0.0, 1.0
    p = k / n; d = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d; half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def summary(store: Store) -> dict:
    """Numbers of every draw: judged, held, the range, open ones."""
    vs = store.verdicts(); rows = []
    for d in store.draws():
        got = [vs[c["id"]] for c in d["claims"] if c["id"] in vs]
        n = len(got); held = sum(1 for v in got if v["verdict"] == "held")
        lo, hi = wilson(held, n)
        rows.append({"draw": d["draw"], "drawn_at": d["drawn_at"], "seed": d["seed"], "claims": len(d["claims"]), "asked_for": d["asked_for"], "judged": n, "open": len(d["claims"]) - n,
                     "by_verdict": {v: sum(1 for g in got if g["verdict"] == v) for v in VERDICTS}, "held": held, "share": held / n if n else None, "low": lo, "high": hi,
                     "items": [{**c, **({"verdict": vs[c["id"]]["verdict"], "proof": vs[c["id"]]["proof"], "by": vs[c["id"]]["by"]} if c["id"] in vs else {"verdict": None})} for c in d["claims"]]})
    return {"draws": rows}
