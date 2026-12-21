"""Read only token accounting and grouping metadata. No prompt text in report output."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
from typing import NamedTuple

# Standard text, USD per million: ordinary / read / write (30 min) / output.
# https://developers.openai.com/api/docs/models/gpt-6.3-astra
PRICES = {
    "gpt-6.3-astra": ((8, .4, 10, 40), (16, .8, 20, 60)),
    "gpt-6.2-astra": ((8, .4, 10, 40), (16, .8, 20, 60)),
}


class Usage(NamedTuple):
    total: int
    inp: int
    cached: int
    write: int
    out: int
    reasoning: int


def tokens(obj):
    if not isinstance(obj, dict) or not obj:
        return None
    def num(k, default=0):
        return max(0, int(obj.get(k, default) or 0))
    inp, out = num("input_tokens"), num("output_tokens")
    cached = min(inp, num("cached_input_tokens"))
    return Usage(num("total_tokens", inp + out), inp, cached,
                 min(inp - cached, num("cache_write_input_tokens")), out,
                 min(out, num("reasoning_output_tokens")))


def estimate(model, u):
    price = PRICES.get(model)
    if not price:
        return None
    a, b, c, d = price[u.inp > 272000]
    return ((u.inp-u.cached-u.write)*a + u.cached*b + u.write*c + u.out*d) / 1e6


def quota(obj, stamp, source):
    if not isinstance(obj, dict):
        return None
    if (obj.get("limit_id") or obj.get("limitId") or "codex") != "codex":
        return None
    windows = []
    for name in ("primary", "secondary"):
        w = obj.get(name) or {}
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent", w.get("usedPercent"))
        mins = w.get("window_minutes", w.get("windowDurationMins"))
        reset = w.get("resets_at", w.get("resetsAt"))
        if isinstance(used, (float, int)) and 0 <= used <= 100:
            windows.append(dict(minutes=mins if isinstance(mins,int) else None,
                                left=round(100-used, 2),
                                reset=reset if isinstance(reset, (float,int)) else None))
    return dict(time=int(stamp), source=source, windows=windows) if windows else None


@dataclass
class Log:
    owner: str = ""
    parent: str = ""
    started: float = 0
    limit: dict | None = None
    rows: list = field(default_factory=list)
    errors: int = 0
    mismatch: bool = False
    legacy: bool = False


def stamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def read_log(path):
    log = Log()
    model, cwd, turn = "未识别", "", ""
    guardian = False
    records, old = [], []
    modern_turns = set()
    last_total, last_old, last_turn = None, None, None
    latest_thread = None
    has_fork = False
    # Codex writes a short timestamp/type prefix, including the event_msg subtype.
    markers = (b'"session_meta"', b'"turn_context"', b'"token_count"', b'"token_usage_record"', b'"task_started"')
    with path.open("rb") as stream:
        for raw in stream:
            head = raw[:220]
            if not any(key in head for key in markers):
                continue
            try:
                item = json.loads(raw)
                kind, p = item["type"], item["payload"]
                if kind == "event_msg":
                    kind = p.get("type")
                if kind == "session_meta":
                    if log.owner:
                        continue
                    log.owner = p.get("id") or p.get("session_id") or path.stem
                    log.started = stamp(p.get("timestamp") or item["timestamp"])
                    cwd = p.get("cwd") or ""
                    has_fork = bool(p.get("forked_from_id") or p.get("forked_from"))
                    source = p.get("source")
                    if isinstance(source, dict):
                        sub = source.get("subagent")
                        guardian = isinstance(sub,dict) and sub.get("other") == "guardian"
                        spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
                        if isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str):
                            log.parent = spawn["parent_thread_id"]
                elif kind in ("turn_context", "task_started"):
                    model = p.get("model") or model
                    cwd = p.get("cwd") or cwd
                    turn = p.get("turn_id") or turn
                elif kind == "token_usage_record":
                    if p.get("thread_id") and log.owner and p["thread_id"] != log.owner:
                        continue
                    u = tokens(p.get("usage"))
                    if not u:
                        log.errors += 1
                        continue
                    when = stamp(item["timestamp"])
                    own_turn = p.get("turn_id") or turn
                    modern_turns.add(own_turn)
                    rid = p.get("response_id") or (log.owner, when, own_turn, u)
                    records.append((when, cwd, p.get("model") or model, u, rid, own_turn))
                    latest_thread = tokens(p.get("thread_token_usage"))
                elif kind == "token_count":
                    when = stamp(item["timestamp"])
                    limit = quota(p.get("rate_limits"), when, "log")
                    if limit and (not log.limit or log.limit["time"] <= when):
                        log.limit = limit
                    info = p.get("info") or {}
                    total = tokens(info.get("total_token_usage"))
                    u = tokens(info.get("last_token_usage"))
                    # Legacy snapshots may be repeated verbatim on context events.
                    if total and total == last_total and u == last_old and turn == last_turn:
                        continue
                    previous = last_total
                    last_total, last_old, last_turn = total, u, turn
                    if total and previous and total.total >= previous.total and not (total == u and turn and old and old[-1][-1] != turn):
                        if total.total == previous.total:
                            continue
                        u = Usage(*(max(0, a-b) for a,b in zip(total, previous)))
                    elif not u and total and not has_fork:
                        u = total
                    if u and u.total and not (has_fork and when < log.started):
                        old.append((when, cwd, model, u, (log.owner, when, total, u), turn))
            except (ValueError, KeyError, AttributeError, TypeError, OverflowError, OSError):
                log.errors += 1
    log.owner = log.owner or path.stem
    if not log.started and (records or old):
        log.started = (records or old)[0][0]
    # Never combine the two representations of the same turn.
    if records:
        old = [row for row in old if row[-1] and row[-1] not in modern_turns and not has_fork]
    log.legacy = bool(old)
    log.rows = [ (t, folder, "codex-auto-review" if guardian else m, u, key)
                 for t, folder, m, u, key, _ in records+old ]
    if latest_thread and not guardian and not has_fork and not old:
        log.mismatch = latest_thread.total != sum(row[3].total for row in records)
    return log


def basename(path):
    parts = re.split(r"[/\\]+", path.rstrip("/\\"))
    return parts[-1][:60] or "未归类"


def session_names(home, logs, sessions):
    """Use sidebar names, never a prompt or the database's first-message preview."""
    parents = {log.owner: log.parent for log in logs if log.parent}
    names = {}
    wanted = set(sessions) | set(parents.values())
    try:
        with (home / "session_index.jsonl").open("rb") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record, dict):
                    continue
                key, title = record.get("id"), record.get("thread_name")
                if isinstance(key, str) and key in wanted and isinstance(title, str):
                    # Codex appends a new record on rename. Last valid entry wins.
                    names[key] = " ".join(title.split())
    except OSError:
        pass
    result = {}
    for key, alias in sessions.items():
        title = names.get(key)
        if key in parents:
            ancestor, seen = key, set()
            while not title and ancestor in parents and ancestor not in seen:
                seen.add(ancestor)
                ancestor = parents[ancestor]
                title = names.get(ancestor)
            title = (title or alias) + " · 子任务"
        result[alias] = title or alias
    counts = Counter(result.values())
    return {alias: (name if counts[name] == 1 else f"{name}（{alias}）")
            for alias, name in result.items()}


class Collector:
    def __init__(self, home):
        self.home = Path(home)
        self.cache = {}

    def scan(self):
        saved, problems, compressed = {}, 0, 0
        for folder in ("sessions", "archived_sessions"):
            root = self.home / folder
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.jsonl*")):
                if path.name.endswith(".jsonl.zst"):
                    compressed += 1
                    continue
                if path.suffix != ".jsonl" or path.is_symlink():
                    continue
                try:
                    stat = path.stat()
                    sig = (stat.st_mtime_ns, stat.st_size)
                    cache = self.cache.get(path)
                    saved[path] = cache if cache and cache[0] == sig else (sig, read_log(path))
                except OSError:
                    problems += 1
        self.cache = saved
        return [v[1] for v in saved.values()], problems, compressed

    def report(self, fresh=None):
        logs, missing, compressed = self.scan()
        projects, sessions, duplicates = {}, {}, 0
        used = set()
        metrics = defaultdict(lambda: [0]*10)
        audits = defaultdict(int)
        limits = [x.limit for x in logs if x.limit]
        if fresh:
            limits.append(fresh)
        now = datetime.now()
        for log in sorted(logs, key=lambda x: (x.started, x.owner)):
            for ts, folder, model, u, rid in log.rows:
                if rid in used:
                    duplicates += 1
                    continue
                used.add(rid)
                date = datetime.fromtimestamp(ts).date().isoformat()
                if model == "codex-auto-review":
                    audits[date] += u.total
                    continue
                if not u.total:
                    continue
                folder = folder.rstrip("\\/").replace("\\", "/")
                if folder not in projects:
                    name = basename(folder)
                    label = name
                    n = 1
                    while label in projects.values():
                        n += 1
                        label = f"{name} · {n}"
                    projects[folder] = label
                if log.owner not in sessions:
                    number = len(sessions)+1
                    local = datetime.fromtimestamp(log.started or ts)
                    sessions[log.owner] = f"会话 {number:02} · {local:%m/%d %H:%M}"
                model = model[:80]
                key = (date, projects[folder], sessions[log.owner], model)
                row = metrics[key]
                for i,val in enumerate(u):
                    row[i] += val
                cost = estimate(model,u)
                row[6] += cost or 0
                row[7] += u.total if cost is not None else 0
                row[8] += 1
                row[9] = max(row[9], int(ts))
        return dict(today=now.date().isoformat(), generated=int(now.timestamp()),
                    rows=[[*key, *row] for key,row in sorted(metrics.items())],
                    sessionNames=session_names(self.home, logs, sessions),
                    audit=dict(audits), quota=max(limits, key=lambda x:x["time"], default=None),
                    checks=dict(files=len(logs), skipped=missing, compressed=compressed,
                                malformed=sum(x.errors for x in logs), legacy=sum(x.legacy for x in logs),
                                mismatch=sum(x.mismatch for x in logs), duplicates=duplicates))
