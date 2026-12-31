"""whole-review: the whole review as one command.

  whole-review                      run every step, write the page (same as: run)
  whole-review run [--only 03,11] [--tasks]
  whole-review claims --days 7 --n 12 [--seed N] [--not-from SESSION_OR_AGENT ...]
  whole-review verdict ID held|partly|failed|unclear --proof "command and result" --by NAME
  whole-review page                 write the page again from the last run and the verdicts filed since
  whole-review steps                the list of steps
  whole-review check                is steps.json usable (reads only, runs nothing)

Exit code of run and page: 0 every step done; 2 at least one step not done or left out. Findings do not change the exit code.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import claims as C
from . import engine as E
from . import page as P


def add_tasks(settings: dict, run: dict, state: Path, log=print) -> int:
    """Findings of weight 3 and more become tasks in the queue, once each: the same finding never makes a second task."""
    book = state / "tasks_added.json"
    known = json.loads(book.read_text(encoding="utf-8")) if book.exists() else {}
    t = settings["tasks"]; n = 0
    for s in run["steps"]:
        for f in s["findings"]:
            if f["weight"] < t.get("from_weight", 3) or f["key"] in known: continue
            words = {"title": f["text"][:110], "text": f["text"], "proof": f["proof"], "priority": str(max(1, 6 - f["weight"])), "key": f["key"], "step": s["title"]}
            r = subprocess.run([E.fill(a, words) for a in t["add"]], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                log(f"task not added for {f['key']}: {E.last_line(r.stdout + r.stderr)}"); continue
            known[f["key"]] = {"at": E.stamp(), "answer": E.last_line(r.stdout)}; n += 1
            book.write_text(json.dumps(known, indent=1), encoding="utf-8")
    log(f"{n} new tasks added; {len(known)} findings have a task")
    return n


def finish(settings: dict, run_dir: Path, run: dict, quiet: bool = False) -> int:
    store = C.Store(settings["state_dir"])
    files = P.write(run_dir, run, C.summary(store), Path(settings["page_dir"]) if settings.get("page_dir") else None)
    c = E.counts(run); m = P.model(run, C.summary(store))
    print(P.headline(m))
    for s in run["steps"]:
        if s["status"] == E.NOT_DONE: print(f"  NOT DONE {s['title']}: {'; '.join(s['why_not'])}")
    print(P.claims_line(m))
    print("page: " + str(files[-1]))
    if not E.complete(run): print("This review is NOT complete."); return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="whole-review", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--settings", help="another settings.json")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run"); r.add_argument("--only", default=""); r.add_argument("--tasks", action="store_true")
    c = sub.add_parser("claims"); c.add_argument("--days", type=float, default=7); c.add_argument("--n", type=int, default=12); c.add_argument("--seed", type=int); c.add_argument("--not-from", nargs="*", default=[])
    v = sub.add_parser("verdict"); v.add_argument("id"); v.add_argument("verdict"); v.add_argument("--proof", default=""); v.add_argument("--by", default="")
    sub.add_parser("page"); sub.add_parser("steps"); sub.add_parser("check")
    a = p.parse_args(argv)
    settings = E.load_settings(Path(a.settings) if a.settings else None)
    state = Path(settings["state_dir"])
    if a.cmd in (None, "run"):
        only = [x.strip() for x in getattr(a, "only", "").split(",") if x.strip()]
        run_dir, run = E.run_all(settings, only or None)
        if getattr(a, "tasks", False): add_tasks(settings, run, state)
        return finish(settings, run_dir, run)
    if a.cmd == "page":
        run_dir, run = E.last_run(state)
        if not run: print("no run yet"); return 2
        return finish(settings, run_dir, run)
    if a.cmd == "steps":
        for s in json.loads(Path(settings["steps"]).read_text(encoding="utf-8"))["steps"]:
            print(f"{s['id']:<14} {s['question']}")
            for c_ in s["commands"]: print(f"{'':<14}   {E.fill(' '.join(c_['argv']), {})[:170]}   (limit {c_['timeout']} s)")
        return 0
    if a.cmd == "check":
        steps = json.loads(Path(settings["steps"]).read_text(encoding="utf-8"))["steps"]
        bad = E.check_steps(steps)
        gone = [f"{s['id']}: the program of '{c_['name']}' is gone ({g})" for s in steps for c_ in s["commands"] if (g := E.program_gone([E.fill(x, {}) for x in c_["argv"]]))]
        print("\n".join(bad + gone) or f"{len(steps)} steps, {sum(len(s['commands']) for s in steps)} commands: the list can be run and every program is there")
        return 1 if bad or gone else 0
    store = C.Store(state)
    if a.cmd == "claims":
        d = store.new_draw(settings, a.days, a.n, a.seed, set(a.not_from))
        print(f"draw {d['draw']}: {len(d['claims'])} of {d['asked_for']} claims drawn with seed {d['seed']} from {d['pool']} claims of the last {a.days:g} days")
        for x in d["claims"]: print(f"  {x['id']}  [{x['program']}{' helper' if x['agent'] else ''}, {x['track']}, {x['kind']}]  {x['claim'][:150]}")
        print(f"forms: {store.dir / ('draw_%03d_forms.md' % d['draw'])}")
        return 0 if len(d["claims"]) == d["asked_for"] else 2
    if a.cmd == "verdict":
        why = store.file_verdict(a.id, a.verdict, a.proof, a.by, os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
        if why: print(why); return 3
        s = C.summary(store)["draws"]; d = next(x for x in s if any(i["id"].lower() == a.id.lower() for i in x["items"]))
        print(f"filed: {a.id} {a.verdict}. Draw {d['draw']}: {d['judged']} of {d['claims']} have a verdict, {d['open']} open.")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
