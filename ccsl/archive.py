"""Condense Claude Code's logs into a lasting archive.

Claude Code deletes its logs after 30 days by default. Whoever wants to look
at costs over longer stretches has to condense them first. One session
becomes one line; a gigabyte of logs becomes a few hundred kilobytes.

What gets stored are the RAW SIGNALS of the attribution, never its result:
how much output went to which working directory and which touched path.
Project rules change, and only this way can the attribution be recomputed
long after the logs are gone.

Costs are read per PROCESS, not per file. Claude Code writes a cost line
with the counter of the process whenever a process ends. Several processes
often write into one session file (a second window, a resume), and one
process can write into two files when work continues under a new id after a
full context. The last cost line of a file is therefore not the session's
total; read naively, real data lost 278 $ and counted 365 $ twice.
"""

import json
import re
import time
from pathlib import Path

from . import locks, paths, timeline, weights
from . import rules as rules_mod
from .rules import is_temp, normalize
from .commands import COMMAND_FIELD, paths_in_command, unescape
from .weights import HOUR, base_model, weighted as weighted_tokens

# Edited and written files. The working directory has its own signal; matching
# "cwd" here as well would count its parent folder a second time.
FILE_FIELD = re.compile(r'"(?:file_path|notebook_path)"\s*:\s*"((?:[^"\\]|\\.){3,400})"')

# How deep a path is kept. Only WHERE a file lives matters for attribution,
# never its name; the git root is stored separately, so deep repositories
# are covered either way.
PATH_DEPTH = 8
COMMAND_DEPTH = 6

AVERAGE = "*"

# Raised when a log yields more than it used to. Logs read by an older version
# are then read once more, as long as they still exist.
VERSION = 3

# Ways a session goes on from another one that copy a part of it.
COPIES = ("fork", "compact", "resume")
_REQUEST = re.compile(r'"requestId"\s*:\s*"([^"]+)"')


def price_of(prices, model):
    """Dollars per weighted token of a model, the average for unknown ones."""
    return (prices or {}).get(base_model(model)) or (prices or {}).get(AVERAGE)


def value(record):
    """What a session cost: Claude Code's own count plus the work of processes
    that were killed before they could write theirs. None if unknown."""
    usd, missing = record.get("usd"), record.get("missing_usd")
    if not _num(usd):
        return missing if _num(missing) else None
    return usd + (missing if _num(missing) else 0.0)

# Fields of the cost line per model and their name in the archive
MODEL_FIELDS = (("usd", "costUSD"), ("in", "inputTokens"), ("out", "outputTokens"),
                ("thinking", "thinkingTokens"), ("cache_read", "cacheReadInputTokens"),
                ("cache_write", "cacheCreationInputTokens"),
                (HOUR, "cacheCreationEphemeral1hInputTokens"),
                ("searches", "webSearchRequests"))


def archive_path(env=None):
    return paths.data_file("cost-archive.jsonl", env)


def state_path(env=None):
    return paths.data_file("collect-state.json", env)


def _is_absolute(p):
    return p.startswith("/") or (len(p) > 2 and p[1] == ":" and p[2] == "/")


def _split(p):
    """(anchor, parts): '/a/b' -> ('/', [a, b]); 'C:/a' -> ('C:/', [a])."""
    if len(p) > 2 and p[1] == ":":
        return p[:3], [x for x in p[3:].split("/") if x]
    return "/", [x for x in p.split("/") if x]


def shorten_file(path):
    anchor, parts = _split(path)
    parts = parts[:-1]                      # the file name goes
    return anchor + "/".join(parts[:PATH_DEPTH]) if parts else ""


def shorten_command_path(path):
    anchor, parts = _split(path)
    if len(parts) > 1 and "." in parts[-1]:
        parts = parts[:-1]
    parts = parts[:COMMAND_DEPTH]
    return anchor + "/".join(parts) if parts else ""


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _remember_process(processes, line):
    """Keep, per process, the cost line with the highest counter.

    A process is recognised by its start time. A resumed process takes over
    start time and counter of its predecessor and counts on from there, so
    within one process the highest counter is the right one.
    """
    usd = line.get("totalCostUSD")
    if not _num(usd):
        return
    key = str(line.get("startTime") or 0)
    before = processes.get(key)
    if before is None or usd >= before["totalCostUSD"]:
        processes[key] = line


def _lines(files):
    for name in files:
        try:
            with Path(name).open(encoding="utf-8", errors="replace") as f:
                for line in f:
                    yield line
        except OSError:
            continue


def _numbered_lines(files):
    """(position of the file, line) over several logs."""
    for number, name in enumerate(files):
        for line in _lines([name]):
            yield number, line


def _sum_models(lines):
    models, unsaid = {}, set()
    for line in lines:
        for name, values in (line.get("modelUsage") or {}).items():
            if not isinstance(values, dict):
                continue
            entry = models.setdefault(name, {f: 0 for f, _ in MODEL_FIELDS})
            for field, source in MODEL_FIELDS:
                value = values.get(source)
                if _num(value):
                    entry[field] += value
            if not _num(values.get("cacheCreationEphemeral1hInputTokens")):
                # Older cost lines do not tell. The log does.
                unsaid.add(name)
    for name in unsaid:
        del models[name][HOUR]
    return models


def _total(lines, field):
    values = [x.get(field) for x in lines if _num(x.get(field))]
    return sum(values) if values else None


class Signals:
    """Collects where a session's output went, filtered and shortened."""

    def __init__(self, ctx=None, temps=None):
        self.ctx = ctx
        self.temps = temps or rules_mod.temp_dirs()
        self.home = normalize(str(paths.home()))
        self.cwd, self.paths, self.commands = {}, {}, {}
        self.roots = {}

    def _note_root(self, key, full):
        """Remember the repository of a signal, found from the FULL path.

        Keys are shortened to keep the archive small; the repository has to
        be looked up before that, or a deep repository would be cut off.
        """
        if self.ctx is None or self.roots.get(key):
            return
        self.roots[key] = self.ctx.git_root(full)

    def add_cwd(self, cwd, weight):
        p = normalize(cwd)
        if not p or is_temp(p, self.temps):
            return
        self.cwd[p] = self.cwd.get(p, 0) + weight
        self._note_root(p, p)

    def add_file(self, path, weight):
        p = normalize(path)
        if not p or not _is_absolute(p) or is_temp(p, self.temps):
            return
        short = shorten_file(p)
        if short:
            self.paths[short] = self.paths.get(short, 0) + weight
            self._note_root(short, p.rsplit("/", 1)[0])

    def add_command(self, command, weight):
        for raw in paths_in_command(command):
            p = normalize(raw)
            if not _is_absolute(p) or is_temp(p, self.temps):
                continue
            short = shorten_command_path(p)
            if not short:
                continue
            # Commands mention plenty of system paths (/usr/bin/env, /etc/...).
            # Keep what can say something about a project: inside the home
            # folder, inside a repository, or covered by a rule or root.
            keep = short == self.home or short.startswith(self.home + "/")
            if not keep and self.ctx is not None:
                keep = bool(self.ctx.git_root(p)) or self.ctx.classify(p)[1] != "neutral"
            if keep:
                self.commands[short] = self.commands.get(short, 0) + weight
                self._note_root(short, p)

    def git_roots(self):
        return {p: r for p, r in self.roots.items() if r}


def subagent_logs(file):
    """Transcripts of the subagents a session started.

    Claude Code keeps them next to the session's log, in
    <session id>/subagents/. Their cost is already in the session's cost line
    (they run in the same process), but where they worked is only in here.
    """
    return sorted(agent_logs(Path(file).with_suffix("") / "subagents"))


def agent_logs(folder):
    """Every subagent's transcript. Those of a workflow lie one folder deeper,
    next to a journal that is none."""
    try:
        return [p for p in Path(folder).rglob("*.jsonl") if p.name != "journal.jsonl"]
    except OSError:
        return []


def read_session(file, ctx=None, extra=None, copied=0):
    """Condense one session file (and its subagents' logs).

    copied is the number of answers at its beginning that were taken over from
    another session. None if there is neither cost nor tokens.
    """
    processes = {}
    session_id = None
    first_ms = last_ms = None
    signals = Signals(ctx)
    tokens = {}
    places = timeline.Places(ctx or rules_mod.Context([]), signals.temps)
    streams = []
    in_logs = set()
    # One API answer produces several log lines, and each carries the WHOLE
    # usage of that request. Without this set the same tokens count several
    # times; on real data that was a factor of 2.5.
    counted_requests = set()
    taken_over, came_from = set(), []

    logs = [file] + list(extra if extra is not None else subagent_logs(file))
    for number, line in _numbered_lines(logs):
        if len(streams) <= number:
            streams += [timeline.Stream(places, in_logs)
                        for _ in range(number + 1 - len(streams))]
        record = None
        if number == 0 and '"derived-from"' in line[:60]:
            came_from = _came_from(line) or came_from
            continue
        if "cost-state" in line:
            # The word alone is not enough: a session talking about the
            # tracker mentions it in ordinary messages.
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("type") == "cost-state":
                _remember_process(processes, record)
                session_id = session_id or record.get("sessionId")
                continue
        # A rough pre-filter so not every line gets parsed. It may only
        # sieve out; the parsed object decides below.
        if "assistant" not in line:
            continue
        if record is None:
            try:
                record = json.loads(line)
            except ValueError:
                continue
        if not isinstance(record, dict) or record.get("type") != "assistant":
            continue
        if number == 0 and copied:
            known_as = record.get("requestId")
            if len(taken_over) < copied and known_as:
                taken_over.add(known_as)
            if len(taken_over) < copied or known_as in taken_over:
                continue
        ms = timeline.time_ms(record.get("timestamp"))
        if first_ms is None:
            first_ms = ms
        if ms is not None:
            last_ms = max(last_ms or ms, ms)
        streams[number].add(record, ms, subagent=number > 0)
        message = record.get("message") or {}
        usage = message.get("usage") or {}
        out = usage.get("output_tokens") or 0

        request = record.get("requestId")
        already = bool(request) and request in counted_requests
        if request:
            counted_requests.add(request)

        model = message.get("model")
        if model and usage and not already:
            _add(tokens, *weights.of_answer(usage, model, subagent=number > 0))

        if not out:
            continue
        if record.get("cwd"):
            signals.add_cwd(record["cwd"], out)
        for raw in FILE_FIELD.findall(line):
            signals.add_file(unescape(raw), out)
        # Where the shell worked. For sessions that do everything through
        # commands this is often the only signal.
        for command in COMMAND_FIELD.findall(line):
            signals.add_command(unescape(command), out)

    measured = bool(processes)
    if not measured and not tokens:
        return None

    lines = list(processes.values())
    if measured:
        models = _complete(_sum_models(lines), tokens)
        missing = _missing(tokens, models)
        usd = sum(x["totalCostUSD"] for x in lines)
        starts = [x.get("startTime") for x in lines if _num(x.get("startTime"))]
        begin = first_ms or (min(starts) if starts else None)
    else:
        # Without a cost line only the counted tokens remain.
        models = {name: dict(values, usd=None) for name, values in tokens.items()}
        usd = None
        missing = {}
        begin = first_ms

    file = Path(file)
    return {
        "session": session_id or file.stem,
        "copied": copied,
        "came_from": came_from,
        "folder": file.parent.name,
        # Start of the work, not of the process: a resumed process takes over
        # the start time of its predecessor but only works from its first
        # answer on.
        "start_ms": begin or int(file.stat().st_mtime * 1000),
        "first_ms": first_ms,
        "last_ms": last_ms,
        "usd": usd,
        "estimated": not measured,
        "processes": {k: x["totalCostUSD"] for k, x in processes.items()},
        "duration_ms": _total(lines, "totalDuration"),
        "api_ms": _total(lines, "totalAPIDuration"),
        "lines_added": _total(lines, "totalLinesAdded"),
        "lines_removed": _total(lines, "totalLinesRemoved"),
        "models": models,
        "cwd": signals.cwd,
        "paths": signals.paths,
        "commands": signals.commands,
        "git_roots": signals.git_roots(),
        "missing": missing,
        "places": places.listed,
        "segments": [s for number, one in enumerate(streams) for s in one.segments(number)],
    }


def _add(models, name, values):
    entry = models.setdefault(name, dict.fromkeys(weights.FIELDS, 0))
    for field, value in zip(weights.FIELDS, values):
        entry[field] += value


def _complete(models, counted):
    """Add to cost lines what only the log knows: how much of the cache was
    written for an hour, and whether answers cost a multiple."""
    write, hour, plain, real = {}, {}, {}, {}
    for name, values in counted.items():
        key = base_model(name)
        write[key] = write.get(key, 0) + values["cache_write"]
        hour[key] = hour.get(key, 0) + values[HOUR]
        plain[key] = plain.get(key, 0) + weighted_tokens(values, key)
        real[key] = real.get(key, 0) + weighted_tokens(values, name)
    for name, values in models.items():
        key = base_model(name)
        if HOUR not in values:
            part = hour[key] / write[key] if write.get(key) else 1.0
            values[HOUR] = round((values.get("cache_write") or 0) * part)
            values["guessed"] = True
        if plain.get(key) and real[key] > plain[key]:
            values["premium"] = round(real[key] / plain[key], 6)
    return models


def _came_from(line):
    """Ids of the sessions a log says it took a part over from."""
    try:
        listed = json.loads(line).get("sessions")
    except (ValueError, AttributeError):
        return []
    return [s["id"] for s in listed if isinstance(s, dict) and s.get("via") in COPIES
            and isinstance(s.get("id"), str)] if isinstance(listed, list) else []


def _requests(file):
    """The ids of the answers in a log, in order, each once."""
    found = {}
    for line in _lines([file]):
        if '"assistant"' in line:
            for request in _REQUEST.findall(line)[:1]:
                found[request] = True
    return found


def _count_copied(record, file, records, files):
    """How many answers at the beginning of a log another session gave.

    A branch copies the conversation so far, a new session after a full
    context the end of it, both with the ids of the answers. The log names
    where it came from; older ones only share the start time of the process.
    """
    before = set()
    for other in records:
        name = other["session"]
        if name == record["session"] or name not in files:
            continue
        said = name in (record.get("came_from") or ())
        if not said and (record["session"] in (other.get("came_from") or ())
                         or not set(record.get("processes") or ())
                         & set(other.get("processes") or ())
                         or _begin(other) >= _begin(record)):
            continue
        before.update(_requests(files[name]))
    count = 0
    if before:
        for request in _requests(file):
            if request not in before:
                break
            count += 1
    return count


def _begin(record):
    return record.get("first_ms") or record.get("start_ms") or 0, record["session"]


def bring_up_to_date(record):
    """Complete a record an older version left. Its log may be gone, so what it
    does not tell is taken from its timeline."""
    models = record.get("models")
    if not isinstance(models, dict) or all(
            HOUR in v for v in models.values() if isinstance(v, dict)):
        return
    models = {k: v for k, v in models.items() if isinstance(v, dict)}
    counted = {}
    for segment in record.get("segments") or ():
        agent = bool(segment.get("log"))
        for name, values in (segment.get("tokens") or {}).items():
            _add(counted, name, weights.of_segment(values, agent).values())
    _complete(models, counted)
    if record.get("missing"):
        record["missing"] = _missing(counted, models)
        if not record["missing"]:
            record.pop("missing_usd", None)


def _missing(counted, measured):
    """{model: weighted tokens} the log holds beyond the cost lines.

    A process writes its cost when it ends. One that gets killed writes
    nothing, and when the session is resumed the new process counts from
    zero: a day of work then showed up as six dollars. The answers of both
    are in the log, so what the cost lines do not cover is known.
    """
    def by_model(models):
        sums = {}
        for name, values in models.items():
            key = base_model(name)
            sums[key] = sums.get(key, 0.0) + weighted_tokens(values, name)
        return sums

    covered = by_model(measured)
    gaps = {name: round(mass - covered.get(name, 0.0), 1)
            for name, mass in by_model(counted).items()}
    return {name: gap for name, gap in gaps.items() if gap > 0}


def settle_processes(records):
    """A process that wrote into several sessions counts only once.

    When work continues under a new id after a full context, the process
    takes its counter along. The earlier session keeps its amount, every
    later one only gets the increase. The sum across sessions is then
    exactly the process's highest counter.

    Always computed from the stored raw values, so it can be repeated at
    will. Returns the number of sessions whose amount changed.
    """
    per_process = {}
    for record in records or []:
        if not isinstance(record, dict) or record.get("estimated"):
            continue
        procs = record.get("processes")
        if not isinstance(procs, dict) or not procs:
            continue
        for key, value in procs.items():
            if _num(value):
                per_process.setdefault(key, []).append(record)

    shares = {}
    for key, group in per_process.items():
        group.sort(key=lambda r: r.get("first_ms") or r.get("start_ms") or 0)
        highest = 0.0
        for record in group:
            value = record["processes"][key]
            shares[id(record)] = shares.get(id(record), 0.0) + max(0.0, value - highest)
            highest = max(highest, value)

    changed = 0
    for record in records or []:
        if isinstance(record, dict) and id(record) in shares:
            new = round(shares[id(record)], 6)
            if record.get("usd") != new:
                record["usd"] = new
                changed += 1
    return changed


def derive_prices(records):
    """Price per weighted token, from the measured sessions.

    No external price table: sessions with a cost line carry tokens AND cost
    per model, the price follows from them. That cannot go stale and covers
    models no table knows yet.

    Lines that say how long the cache was written for give the exact price. A
    guess only counts for a model without any of them.
    """
    known, guessed = {}, {}
    for record in records or []:
        if record.get("estimated"):
            continue
        for model, values in (record.get("models") or {}).items():
            if not isinstance(values, dict) or not _num(values.get("usd")):
                continue
            sums = guessed if values.get("guessed") and values.get("cache_write") else known
            entry = sums.setdefault(base_model(model), {"usd": 0.0, "tokens": 0.0})
            entry["usd"] += values["usd"] - weights.SEARCH * (values.get("searches") or 0)
            entry["tokens"] += weighted_tokens(values, model)

    prices = {}
    total_usd = total_tokens = 0.0
    for model, entry in {**guessed, **{m: e for m, e in known.items() if e["tokens"]}}.items():
        if entry["tokens"] > 0 and entry["usd"] > 0:
            prices[model] = entry["usd"] / entry["tokens"]
            total_usd += entry["usd"]
            total_tokens += entry["tokens"]
    if total_tokens > 0:
        prices[AVERAGE] = total_usd / total_tokens
    return prices


def recompute(records, prices):
    """Compute from tokens what no cost line tells: whole sessions without one
    and the missing part of the others.

    Every time, not only the new ones: the prices come from the archive
    itself and get more precise with every measured session.
    """
    if not prices:
        return 0
    done = 0
    for record in records or []:
        if not record.get("estimated"):
            missing = record.get("missing")
            if missing:
                record["missing_usd"] = round(sum(
                    mass * (price_of(prices, model) or 0.0)
                    for model, mass in missing.items()), 6)
            continue
        total = 0.0
        for model, values in (record.get("models") or {}).items():
            price = price_of(prices, model)
            if price:
                total += weighted_tokens(values, model) * price
        if total > 0:
            record["usd"] = round(total, 6)
            done += 1
    return done


def _token_mass(record):
    return sum(weighted_tokens(v, name) for name, v in (record.get("models") or {}).items()
               if isinstance(v, dict))


SIGNAL_KEYS = ("cwd", "paths", "commands", "git_roots", "missing", "places", "segments")


def should_replace(old, new):
    """True if the freshly read state should replace the archived one.

    Origin comes first: a measured number always replaces an estimated one,
    never the other way round. Among measured ones the file wins, a log does
    not lose lines. Among estimated ones the token mass decides, because the
    archived record already carries dollars and the fresh one does not yet.
    """
    # An imported record (from an earlier version or another tool) gives way
    # as soon as its log can be read again: the log is the original.
    if old.get("imported") and not new.get("imported"):
        return True
    old_est, new_est = bool(old.get("estimated")), bool(new.get("estimated"))
    if old_est != new_est:
        return old_est
    if not new_est:
        # The log does not lose lines: whatever it says now is right, also
        # when only the signals changed (a subagent's log grew, say).
        return any(new.get(k) != old.get(k) for k in SIGNAL_KEYS + ("processes", "models"))
    if (new.get("copied") or 0) != (old.get("copied") or 0):
        # Without the answers of another session it may well be less.
        return True
    if new.get("segments") and not old.get("segments"):
        return _token_mass(new) >= _token_mass(old)
    return _token_mass(new) > _token_mass(old)


def read(path=None):
    """All archived sessions, oldest first."""
    path = Path(path) if path else archive_path()
    records = []
    if not path.exists():
        return records
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("session"):
                records.append(record)
    return records


def _read_state(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def collect(source=None, target=None, ctx=None, state=None, full=False,
            again_seconds=None):
    """Add new or changed sessions to the archive.

    Files that did not change since the last run are skipped. Sessions whose
    log is already deleted stay as they are: the archive is then their only
    source.

    After an update, unchanged logs are read once more for what the new
    version keeps. again_seconds limits the time spent on that in one run;
    the newest logs come first, the rest waits for the next run ("waiting").
    """
    source = Path(source) if source else paths.logs_dir()
    target = Path(target) if target else archive_path()
    state_file = Path(state) if state else target.with_name("collect-state.json")

    handle = locks.acquire(target.with_name(target.name + ".lock"))
    if handle is None:
        return {"new": 0, "replaced": 0, "recomputed": 0, "skipped": 0,
                "again": 0, "waiting": 0, "total": None, "busy": True}
    try:
        known = {r["session"]: r for r in read(target)}
        before = json.dumps(known, sort_keys=True)
        seen = {} if full else _read_state(state_file)
        now_seen = {}

        new = replaced = skipped = again = waiting = 0
        work, older = [], []
        folders = sorted(source.iterdir()) if source.exists() else []
        for folder in folders:
            if not folder.is_dir():
                continue
            for file in sorted(folder.glob("*.jsonl")):
                try:
                    st = file.stat()
                except OSError:
                    continue
                extra = subagent_logs(file)
                mark = [int(st.st_mtime), st.st_size]
                for sub in extra:
                    try:
                        sub_st = sub.stat()
                    except OSError:
                        continue
                    mark = [max(mark[0], int(sub_st.st_mtime)), mark[1] + sub_st.st_size]
                before_mark = seen.get(str(file))
                # The state also remembers which session a file held. A file
                # is only skipped while that session is still in the
                # archive: after a deleted or restored archive, everything
                # is read again.
                if isinstance(before_mark, list) and before_mark[:2] == mark \
                        and len(before_mark) > 2 and before_mark[2] in known:
                    now_seen[str(file)] = before_mark
                    if len(before_mark) > 3 and before_mark[3] == VERSION:
                        continue
                    older.append((file, extra, mark))
                    continue
                work.append((file, extra, mark))

        older.sort(key=lambda job: -job[2][0])
        begun = time.monotonic()
        fresh = []
        for position, (file, extra, mark) in enumerate(work + older):
            if position >= len(work):
                if again and again_seconds is not None \
                        and time.monotonic() - begun >= again_seconds:
                    waiting = len(work) + len(older) - position
                    break
                again += 1
            try:
                record = read_session(file, ctx, extra)
            except Exception:
                record = None
            if record is None:
                skipped += 1
                continue
            now_seen[str(file)] = mark + [record["session"], VERSION]
            fresh.append((file, extra, record))

        # Which answers are copies shows only next to the other sessions.
        files = {mark[2]: name for name, mark in now_seen.items()}
        around = list({**known, **{r["session"]: r for _, _, r in fresh}}.values())
        for file, extra, record in fresh:
            session = record["session"]
            old = known.get(session)
            copied = (old or {}).get("copied")
            if copied is None:
                copied = _count_copied(record, file, around, files)
            if copied:
                record = read_session(file, ctx, extra, copied)
                if record is None:
                    known.pop(session, None)
                    continue
            if old is not None:
                if not should_replace(old, record):
                    old.setdefault("copied", copied)
                    continue
                replaced += 1
            else:
                new += 1
            known[session] = record
        for record in known.values():
            bring_up_to_date(record)

        # Only once every file is read can processes that wrote into several
        # sessions be recognised. Then sessions without a cost line get their
        # cost from the measured prices.
        records = list(known.values())
        settle_processes(records)
        recomputed = recompute(records, derive_prices(records))

        if json.dumps(known, sort_keys=True) != before:
            lines = "".join(json.dumps(r, ensure_ascii=False) + "\n"
                            for r in sorted(records, key=lambda r: r.get("start_ms") or 0))
            paths.write_atomic(target, lines)
        try:
            paths.write_atomic(state_file, json.dumps(now_seen))
        except OSError:
            pass
        return {"new": new, "replaced": replaced, "recomputed": recomputed,
                "skipped": skipped, "again": again, "waiting": waiting,
                "total": len(known), "busy": False}
    finally:
        locks.release(handle)


def logs_without_cost_lines(source=None, days=7, now=None):
    """(log files touched in the last days, of those with a cost line).

    Claude Code's log format is undocumented. If it changes, the tracker
    would quietly measure nothing; this is what the self-check looks at.
    """
    import time
    source = Path(source) if source else paths.logs_dir()
    now = now or time.time()
    recent = with_cost = 0
    if not source.exists():
        return 0, 0
    for folder in source.iterdir():
        if not folder.is_dir():
            continue
        for file in folder.glob("*.jsonl"):
            try:
                if now - file.stat().st_mtime > days * 86400:
                    continue
            except OSError:
                continue
            recent += 1
            try:
                with file.open(encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if "cost-state" in line:
                            with_cost += 1
                            break
            except OSError:
                continue
    return recent, with_cost
