"""Writes the state page: first the count of steps, then what changed, findings by weight, claims, and at most five things for the owner."""
from __future__ import annotations

import html
import json
import os
import shutil
from pathlib import Path

from .engine import DONE, FOUND, NOT_DONE, complete, counts, fmt

WEIGHT = {5: "act today", 4: "heavy", 3: "medium", 2: "light", 1: "note"}


def clean(text: str) -> str:
    return str(text).replace("\u2014", ", ").replace("\u2013", " to ")


def model(run: dict, claims: dict) -> dict:
    c = counts(run)
    finds = sorted((f for s in run["steps"] for f in s["findings"]), key=lambda f: (-f["weight"], f["key"]))
    owner = [f for f in finds if f.get("for_owner")][:5]
    changes = [(s["title"], ch) for s in run["steps"] for ch in s["changes"]]
    new = set(run.get("findings_new", []))
    last = claims["draws"][-1] if claims["draws"] else None
    return {"c": c, "finds": finds, "owner": owner, "changes": changes, "new": new, "gone": run.get("findings_gone", []), "last": last, "draws": claims["draws"], "complete": complete(run)}


def when_line(run: dict) -> str:
    t = lambda s: s[:16].replace("T", " ") + " UTC"
    return ((f"The run before: {t(run['last_run'])}. " if run.get("last_run") else "This is the first run. ")
            + (f"Counts \"since the last run\" (releases, sessions, tasks) look back to {t(run['since'])}." if run.get("since") else ""))


def headline(m: dict) -> str:
    c = m["c"]
    s = f"{c['all']} steps: {c[DONE]} done, {c[FOUND]} done with findings, {c[NOT_DONE]} not done"
    if c["left_out"]: s += f", {c['left_out']} left out on purpose"
    return s + "."


def claims_line(m: dict) -> str:
    d = m["last"]
    if not d: return "No claims were drawn yet. Run `whole-review claims --days 7 --n 12`."
    if d["judged"] == 0: return f"{d['claims']} claims were drawn (seed {d['seed']}). None has a verdict yet: {d['open']} are open."
    s = f"{d['held']} of {d['judged']} claims that were tried held ({100 * d['share']:.0f}%, range {100 * d['low']:.0f} to {100 * d['high']:.0f}% at 95% confidence)."
    if d["open"]: s += f" {d['open']} of {d['claims']} are still open, so this share is not final."
    return s


def markdown(run: dict, claims: dict) -> str:
    m = model(run, claims); L = []
    L += ["# Whole review", "", f"Run of {run['started'][:16].replace('T', ' ')} UTC. " + when_line(run), ""]
    L += [f"**{headline(m)}**", ""]
    if not m["complete"]:
        L += ["**This review is not complete.** What was not done:", ""]
        L += [f"- {s['title']}: not done, because {'; '.join(s['why_not'])}" for s in run["steps"] if s["status"] == NOT_DONE]
        L += [f"- {i}: left out on purpose in this run" for i in run.get("left_out", [])]
        L += [""]
    else:
        L += ["Every step ran and answered.", ""]
    L += ["## Steps", "", "| Step | Result | Key numbers |", "|---|---|---|"]
    for s in run["steps"]:
        nums = ", ".join(f"{s['labels'].get(k, k)} {fmt(v)}" for k, v in list(s["numbers"].items())[:6]) or " "
        res = s["status"] + (f" ({len(s['findings'])})" if s["findings"] else "") + (": " + "; ".join(s["why_not"]) if s["why_not"] else "")
        L.append(f"| {s['title']} | {res} | {nums} |")
    L += ["", "## What changed since the run before", ""]
    if not run.get("last_run"): L += ["Nothing to compare with yet. The next run shows changes against this one.", ""]
    ch = [f"- {t}: {x}" for t, x in m["changes"]] + [f"- New finding: {f['text']}" for f in m["finds"] if f["key"] in m["new"]] + [f"- No longer found: {k}" for k in m["gone"]]
    L += ch or (["- No number moved."] if run.get("last_run") else [])
    L += ["", "## Findings by weight", ""]
    if not m["finds"]: L += ["None." + ("" if m["complete"] else " But steps that were not done can hide findings.")]
    for f in m["finds"]:
        L.append(f"- **{WEIGHT[f['weight']]}** ({f['weight']}): {f['text']}  \n  Shown by: `{f['proof']}`")
    L += ["", "## Claims we made, tried by a reader", "", claims_line(m), ""]
    if m["last"]:
        L += ["| Claim | Who | Verdict | Proof |", "|---|---|---|---|"]
        for c in m["last"]["items"]:
            L.append(f"| {c['id']}: {c['claim'][:150].replace('|', '/')} | {c['program']}{' helper' if c['agent'] else ''} | {c['verdict'] or 'open'} | {(c.get('proof') or '')[:170].replace('|', '/')} |")
        L += [""]
        if len(m["draws"]) > 1 or m["draws"][0]["judged"]:
            L += ["Over the runs: " + "; ".join(f"draw {d['draw']} ({d['drawn_at'][:10]}): " + (f"{d['held']} of {d['judged']} held" if d["judged"] else "no verdicts") for d in m["draws"]), ""]
    L += ["## For the owner (at most five)", ""]
    L += [f"{i}. {f['text']}  \n   Shown by: `{f['proof']}`" for i, f in enumerate(m["owner"], 1)] or ["Nothing in this run needs the owner."]
    L += ["", "## How each step was done", ""]
    for s in run["steps"]:
        L.append(f"- **{s['title']}**: {s['question']}  \n  " + "  \n  ".join(f"`{c['command']}` ({c.get('state')}" + (f", {c['seconds']} s" if 'seconds' in c else "") + ")" for c in s["commands"]) + ("  \n  " + "  \n  ".join(s["notes"]) if s["notes"] else ""))
    L += ["", f"Made by `whole-review` from `{run['steps_file']}`. Do not edit this page: change a step and run it again."]
    return clean("\n".join(L)) + "\n"


CSS = """
:root{--bg:#fbfaf7;--ink:#1c1b19;--soft:#5d5a53;--line:#dedbd3;--card:#fff;--ok:#1f6f43;--find:#8a5a00;--bad:#a3261c;--chip:#f0ede6}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--ink:#ecebe6;--soft:#a5a299;--line:#34332f;--card:#1e1e1b;--ok:#6cc494;--find:#e0b35a;--bad:#f08a7e;--chip:#282723}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1080px;margin:0 auto;padding:20px 16px 60px;overflow-wrap:anywhere}.nums span,.f,.step{max-width:100%;min-width:0}h1{font-size:1.7rem;margin:.2em 0}h2{font-size:1.2rem;margin:2em 0 .6em;padding-top:.6em;border-top:1px solid var(--line)}
.when{color:var(--soft);margin:0 0 1em}.count{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}
.count div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}.count b{display:block;font-size:2rem;line-height:1.1}
.ok b{color:var(--ok)}.find b{color:var(--find)}.bad b{color:var(--bad)}
.banner{border:2px solid var(--bad);border-radius:10px;padding:12px 14px;margin:14px 0;background:var(--card)}.banner strong{color:var(--bad)}.fine{border-color:var(--ok)}.fine strong{color:var(--ok)}
ul{padding-left:1.2em}li{margin:.35em 0}.step,.f{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:8px 0}
.step h3{margin:0;font-size:1rem;display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}.tag{font-size:.8rem;border-radius:99px;padding:1px 9px;background:var(--chip);white-space:nowrap}
.tag.ok{color:var(--ok)}.tag.find{color:var(--find)}.tag.bad{color:var(--bad)}.q{color:var(--soft);margin:.2em 0 .4em}
.nums{display:flex;flex-wrap:wrap;gap:6px;margin:.4em 0}.nums span{background:var(--chip);border-radius:6px;padding:2px 8px;font-size:.9rem}.nums b{font-weight:600}
code,.proof{font:.82rem/1.4 ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere;word-break:break-word;color:var(--soft)}.proof{display:block;margin-top:4px}
details{margin-top:.4em}summary{cursor:pointer;color:var(--soft);font-size:.9rem}
.w5,.w4{border-left:5px solid var(--bad)}.w3{border-left:5px solid var(--find)}.w2,.w1{border-left:5px solid var(--line)}
.claim{display:grid;grid-template-columns:1fr;gap:2px}.held{color:var(--ok)}.failed{color:var(--bad)}.partly,.unclear,.open{color:var(--find)}
.bar{height:10px;background:var(--chip);border-radius:6px;position:relative;margin:8px 0 2px;max-width:520px}.bar i{position:absolute;top:0;bottom:0;background:var(--find);opacity:.45;border-radius:6px}.bar u{position:absolute;top:-3px;bottom:-3px;width:3px;background:var(--ink)}
footer{color:var(--soft);font-size:.85rem;margin-top:2.5em}
"""


def page(run: dict, claims: dict) -> str:
    m = model(run, claims); c = m["c"]; e = lambda s: html.escape(clean(s))
    cls = {DONE: "ok", FOUND: "find", NOT_DONE: "bad"}
    H = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Whole review {e(run['started'][:10])}</title><style>{CSS}</style></head><body><main>"]
    H.append(f"<h1>Whole review</h1><p class='when'>Run of {e(run['started'][:16].replace('T', ' '))} UTC. " + e(when_line(run)) + "</p>")
    H.append(f"<p><strong>{e(headline(m))}</strong></p><div class='count'><div class='ok'><b>{c[DONE]}</b>done</div><div class='find'><b>{c[FOUND]}</b>done, with findings</div><div class='bad'><b>{c[NOT_DONE]}</b>not done</div>"
             + (f"<div class='bad'><b>{c['left_out']}</b>left out on purpose</div>" if c["left_out"] else "") + "</div>")
    if not m["complete"]:
        H.append("<div class='banner'><strong>This review is not complete.</strong> What was not done:<ul>" + "".join(f"<li>{e(s['title'])}: not done, because {e('; '.join(s['why_not']))}</li>" for s in run["steps"] if s["status"] == NOT_DONE)
                 + "".join(f"<li>{e(i)}: left out on purpose in this run</li>" for i in run.get("left_out", [])) + "</ul></div>")
    else:
        H.append("<div class='banner fine'><strong>Every step ran and answered.</strong></div>")
    H.append("<h2>What changed since the run before</h2>")
    ch = [f"<li>{e(t)}: {e(x)}</li>" for t, x in m["changes"]] + [f"<li>New finding: {e(f['text'])}</li>" for f in m["finds"] if f["key"] in m["new"]] + [f"<li>No longer found: {e(k)}</li>" for k in m["gone"]]
    if not run.get("last_run"): H.append("<p>Nothing to compare with yet. The next run shows changes against this one.</p>")
    H.append("<ul>" + ("".join(ch) or ("<li>No number moved.</li>" if run.get("last_run") else "")) + "</ul>")
    H.append("<h2>Findings by weight</h2>")
    if not m["finds"]: H.append("<p>None." + ("" if m["complete"] else " But steps that were not done can hide findings.") + "</p>")
    for f in m["finds"]:
        H.append(f"<div class='f w{f['weight']}'><span class='tag'>{WEIGHT[f['weight']]}</span> {e(f['text'])}<span class='proof'>Shown by: {e(f['proof'])}</span></div>")
    H.append(f"<h2>Claims we made, tried by a reader</h2><p>{e(claims_line(m)).replace('`', '')}</p>")
    d = m["last"]
    if d and d["judged"]:
        H.append(f"<div class='bar' title='range'><i style='left:{100 * d['low']:.1f}%;width:{100 * (d['high'] - d['low']):.1f}%'></i><u style='left:{100 * d['share']:.1f}%'></u></div><p class='q'>0% to 100%. The line is the share that held, the band is its range.</p>")
    if d:
        for x in d["items"]:
            v = x["verdict"] or "open"
            H.append(f"<div class='f claim'><div><span class='tag {v}'>{v}</span> <b>{e(x['id'])}</b> {e(x['claim'])}</div><div class='q'>{e(x['program'])}{' helper' if x['agent'] else ''}, {e(x['said_at'][:10])}, {e(x['track'])}</div>"
                     + (f"<span class='proof'>Proof ({e(x.get('by', ''))}): {e(x['proof'])}</span>" if x.get("proof") else f"<span class='proof'>Would prove it: {e(x['would_prove'])}</span>") + "</div>")
        if len(m["draws"]) > 1:
            H.append("<p>Over the runs: " + "; ".join(f"draw {x['draw']} ({e(x['drawn_at'][:10])}): " + (f"{x['held']} of {x['judged']} held" if x["judged"] else "no verdicts") for x in m["draws"]) + "</p>")
    H.append("<h2>For the owner (at most five)</h2>")
    H.append("<ol>" + "".join(f"<li>{e(f['text'])}<span class='proof'>Shown by: {e(f['proof'])}</span></li>" for f in m["owner"]) + "</ol>" if m["owner"] else "<p>Nothing in this run needs the owner.</p>")
    H.append("<h2>The steps</h2>")
    for s in run["steps"]:
        k = cls[s["status"]]
        H.append(f"<div class='step'><h3>{e(s['title'])} <span class='tag {k}'>{e(s['status'])}{' (' + str(len(s['findings'])) + ')' if s['findings'] else ''}</span></h3><p class='q'>{e(s['question'])}</p>")
        if s["why_not"]: H.append(f"<p><strong>Not done, because</strong> {e('; '.join(s['why_not']))}</p>")
        if s["numbers"]: H.append("<div class='nums'>" + "".join(f"<span>{e(s['labels'].get(n, n))} <b>{e(fmt(v))}</b></span>" for n, v in s["numbers"].items()) + "</div>")
        H.append("<details><summary>how it was done</summary>" + "".join(f"<code>{e(x['command'])}</code><br><span class='q'>{e(str(x.get('state')))}{', ' + str(x['seconds']) + ' s' if 'seconds' in x else ''}{', ' + e(x['note']) if x.get('note') else ''}</span><br>" for x in s["commands"])
                 + "".join(f"<p class='q'>{e(n)}</p>" for n in s["notes"]) + "</details></div>")
    H.append(f"<footer>Made by whole-review from {e(run['steps_file'])}. Do not edit this page: change a step and run it again.</footer></main></body></html>")
    return "\n".join(H)


def write(run_dir: Path, run: dict, claims: dict, page_dir: Path | None) -> list[Path]:
    md, ht = markdown(run, claims), page(run, claims)
    out = [run_dir / "WHOLE_REVIEW.md", run_dir / "WHOLE_REVIEW.html"]
    out[0].write_text(md, encoding="utf-8"); out[1].write_text(ht, encoding="utf-8")
    if page_dir:
        page_dir.mkdir(parents=True, exist_ok=True)
        for p in list(out):
            shutil.copyfile(p, page_dir / p.name); out.append(page_dir / p.name)
    return out
