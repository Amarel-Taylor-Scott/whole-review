"""Reads the END of each session log of the agent programs: the closing message and whether the session stopped in the middle.

Only the tail of a file is read (logs of one week are many GB). The full readers live in the session-org-brain package; they read
whole files and are the right tool for everything except "how did it end".
"""
from __future__ import annotations

import json
import os
import re
import time

TAIL = 250_000
ANNOUNCE = re.compile(r"(?i)\b(i'll|i will|let me|next,? i|now i|i'm going to|i am going to|starting|continuing|proceeding)\b[^.!?]*[:.]?\s*$")


def tail_records(path: str, size: int = TAIL) -> list[dict]:
    try:
        with open(path, "rb") as h:
            n = os.path.getsize(path); h.seek(max(0, n - size)); raw = h.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = raw.split("\n")
    if n > size: lines = lines[1:]
    out = []
    for l in lines:
        if not l.strip(): continue
        try:
            d = json.loads(l)
            if isinstance(d, dict): out.append(d)
        except ValueError:
            continue
    return out


def head_record(path: str) -> dict:
    try:
        with open(path, "rb") as h:
            return json.loads(h.readline(400_000).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return {}


def claude_code(path: str) -> dict:
    last_kind, text, ts, sid = "", "", "", ""
    for d in tail_records(path):
        t = d.get("type"); sid = d.get("sessionId") or sid
        if t not in ("assistant", "user") or not isinstance(d.get("message"), dict): continue
        c = d["message"].get("content")
        parts = c if isinstance(c, list) else [{"type": "text", "text": c or ""}]
        for p in parts:
            if not isinstance(p, dict): continue
            if t == "assistant" and p.get("type") == "text" and (p.get("text") or "").strip():
                last_kind, text, ts = "text", p["text"], d.get("timestamp") or ts
            elif t == "assistant" and p.get("type") == "tool_use": last_kind = "tool"
            elif t == "user": last_kind = "tool" if p.get("type") == "tool_result" else "asked"
    agent = ""
    m = re.search(r"/([0-9a-f-]{36})/subagents/agent-([0-9a-f]+)\.jsonl$", path)
    if m: sid, agent = m.group(1), m.group(2)
    else: sid = sid or os.path.basename(path)[:-6]
    return {"program": "claude_code", "session": sid, "agent": agent, "closing": text if last_kind == "text" else "", "last_text": text, "ts": ts,
            "end": "closed" if last_kind == "text" else ("middle" if last_kind in ("tool", "asked") else "empty")}


def codex(path: str) -> dict:
    last, text, ts = "", "", ""
    for d in tail_records(path):
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        if d.get("type") == "event_msg":
            if p.get("type") == "task_started": last = "started"
            elif p.get("type") == "task_complete":
                last = "complete"; m = p.get("last_agent_message")
                if isinstance(m, str) and m.strip(): text, ts = m, d.get("timestamp") or ts
            elif p.get("type") in ("turn_aborted", "error"): last = "aborted"
    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$", path)
    head = head_record(path).get("payload") or {}
    sub = isinstance(head.get("source"), dict) and "subagent" in head["source"]
    return {"program": "codex", "session": m.group(1) if m else os.path.basename(path), "agent": "helper" if sub else "", "closing": text if last == "complete" else "",
            "last_text": text, "ts": ts, "end": {"complete": "closed", "started": "middle", "aborted": "middle"}.get(last, "empty")}


def antigravity(path: str) -> dict:
    recs = [d for d in tail_records(path) if d.get("source") in ("MODEL", "USER_EXPLICIT")]
    text, ts, end = "", "", "empty"
    for d in recs:
        if d.get("type") == "PLANNER_RESPONSE" and isinstance(d.get("content"), str) and d["content"].strip() and not d.get("tool_calls"):
            text, ts = d["content"], d.get("created_at") or ts
    if recs:
        l = recs[-1]
        body = re.sub(r"(Created|Completed) At:[^\n]*\n", "", str(l.get("content") or "")).strip()
        said = l.get("type") == "PLANNER_RESPONSE" and l.get("content") and not l.get("tool_calls") and l.get("status") == "DONE"
        handed = l.get("type") == "GENERIC" and l.get("status") == "DONE" and body.startswith(("Task is complete", "Message sent to"))
        end = "closed" if said or handed else ("stopped" if l.get("status") == "CANCELED" else "middle")
    m = re.search(r"/brain/([^/]+)/", path)
    return {"program": "antigravity", "session": m.group(1) if m else path, "agent": "", "closing": text if end == "closed" else "", "last_text": text, "ts": ts, "end": end}


READERS = {"claude_code": claude_code, "codex": codex, "antigravity": antigravity}


def announced(text: str) -> bool:
    """The closing message announces work and does not report it."""
    t = text.strip()
    return bool(t) and len(t) < 600 and bool(ANNOUNCE.search(t[-240:]))


def files(pattern: str, since_epoch: float):
    """Files that match a pattern with * in it and changed since since_epoch. Links are never followed: a log that was moved
    to a slow disk and left behind as a link is old, and asking a slow disk about it can take minutes."""
    import fnmatch
    parts = os.path.expanduser(pattern).strip("/").split("/")
    def down(folder: str, rest: list[str]):
        head, more = rest[0], rest[1:]
        if "*" not in head and "?" not in head:
            path = os.path.join(folder, head)
            if more: yield from down(path, more)
            else:
                try:
                    st = os.lstat(path)
                    if st.st_mtime >= since_epoch and not os.path.islink(path): yield path, st.st_mtime
                except OSError: pass
            return
        try: entries = list(os.scandir(folder))
        except OSError: return
        for e in entries:
            if e.is_symlink() or not fnmatch.fnmatch(e.name, head): continue
            if more:
                if e.is_dir(follow_symlinks=False): yield from down(e.path, more)
            else:
                try: mt = e.stat(follow_symlinks=False).st_mtime
                except OSError: continue
                if mt >= since_epoch: yield e.path, mt
    yield from down("/", parts)


def endings(programs: list[dict], since_epoch: float, quiet_minutes: int = 45) -> list[dict]:
    """One row per session log changed since since_epoch. 'running' when it was written to in the last quiet_minutes."""
    out, now = [], time.time()
    for prog in programs:
        read = READERS[prog["reader"]]
        for pat in prog["logs"]:
            for path, mt in files(pat, since_epoch):
                r = read(path); r.update(path=path, mtime=mt)
                if now - mt < quiet_minutes * 60: r["end"] = "running"
                elif r["end"] == "closed" and announced(r["closing"]): r["end"] = "announced"
                out.append(r)
    return out
