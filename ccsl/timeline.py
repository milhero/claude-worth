"""When a session worked where, answer by answer.

A session can run for days and touch several projects. Splitting its total
afterwards puts everything on the day it started and weighs a sentence like a
hundred thousand re-read tokens. So the archive keeps a timeline: SEGMENTS of
consecutive answers in the same place on the same day, with their tokens per
model and the places they touched. Booking them is a separate step, because
rules change and the archive has to outlive them.

Which project a segment belongs to is decided over the whole session at once
(Viterbi). Every place touched is evidence for its project: writing a file
weighs most, reading less, a path in a shell command least. Changing the
project costs a fixed amount of evidence. A glance into another repository
therefore changes nothing, while real work there does, and it is booked from
its first answer, because the decision is made knowing what came after.

The status line uses the same weights, only without the look ahead (follow).
"""

import copy
from datetime import datetime

from .rules import is_temp, normalize
from .commands import paths_in_command

# Evidence per answer for a place: written, read, named in a command.
WRITE, READ, COMMAND = 4.0, 2.0, 1.0
# Standing in a directory says little per answer, but it adds up.
STAND, STAND_STEP = 1.0, 0.25
STAND_MAX = 4.0
# No single segment may outweigh everything around it.
SEGMENT_MAX = 12.0
# What a change of project has to bring along. One written file is enough
# when the work stays there; coming back costs the same again.
SWITCH = 3.0
# A plain folder is weaker evidence than a repository or a rule: it is often
# just where a report or a screenshot was put.
FOLDER = 0.4

WRITERS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
KINDS = ("write", "read", "command", "stand")
TOKENS = (("in", "input_tokens"), ("out", "output_tokens"),
          ("cache_read", "cache_read_input_tokens"),
          ("cache_write", "cache_creation_input_tokens"))
# Folders kept below a repository, enough for rules that split a monorepo.
DEPTH_IN_REPO = 3
DEPTH = 8


def time_ms(text):
    if not isinstance(text, str):
        return None
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def touched(record):
    """[(kind, raw path)] of one assistant log line."""
    found = []
    content = (record.get("message") or {}).get("content")
    for item in content if isinstance(content, list) else ():
        if not isinstance(item, dict) or item.get("type") != "tool_use":
            continue
        given = item.get("input")
        if not isinstance(given, dict):
            continue
        kind = "write" if item.get("name") in WRITERS else "read"
        for field in ("file_path", "notebook_path"):
            if isinstance(given.get(field), str):
                found.append((kind, given[field].rsplit("/", 1)[0]
                              if "/" in given[field] else given[field].rsplit("\\", 1)[0]))
        if isinstance(given.get("path"), str):
            found.append(("read", given["path"]))
        if isinstance(given.get("command"), str):
            # The same path twice in one command is one hint, not two.
            found += [("command", p) for p in dict.fromkeys(paths_in_command(given["command"]))]
    return found


class Places:
    """The places of one session: shortened, without file names, each once."""

    def __init__(self, ctx, temps, listed=()):
        self.ctx, self.temps = ctx, temps
        self.listed, self.known = [list(p) for p in listed], {}
        self.index = {p[0]: i for i, p in enumerate(self.listed)}

    def find(self, kind, raw):
        """(index, anchor) of a path, or None when it says nothing.

        The anchor is what a segment stays in: the repository, or without one
        the project folder.
        """
        command = kind == "command"
        key = (command, raw)
        if key not in self.known:
            self.known[key] = self._find(command, raw)
        return self.known[key]

    def _find(self, command, raw):
        p = normalize(raw)
        if not p or not (p.startswith("/") or p[1:3] == ":/") or p in self.ctx.neutral \
                or is_temp(p, self.temps):
            return None
        root = self.ctx.git_root(p)
        if root in self.ctx.neutral:
            root = None
        folder = self.ctx.project_folder(p)
        if command:
            # Commands name plenty of system paths; keep what a rule, a
            # repository or a project folder knows.
            if not root and not folder and self.ctx.classify(p)[1] == "neutral":
                return None
            # Only the last part can be a file, and its name is nobody's business.
            head, _, last = p.rpartition("/")
            if "." in last and head and p != root:
                p = head
        if root and (p == root or p.startswith(root + "/")):
            p = "/".join([root] + p[len(root) + 1:].split("/")[:DEPTH_IN_REPO]).rstrip("/")
        else:
            p = "/".join(p.split("/")[:DEPTH + 1])
        if p not in self.index:
            self.index[p] = len(self.listed)
            self.listed.append([p, root])
        return self.index[p], root or folder or p


class Stream:
    """The answers of one log file, in order."""

    def __init__(self, places, counted):
        self.places, self.counted = places, counted
        self.requests, self.order = {}, []

    def add(self, record, ms):
        message = record.get("message") or {}
        usage = message.get("usage") or {}
        rid = record.get("requestId")
        entry = self.requests.get(rid) if rid else None
        if entry is None:
            entry = {"ms": ms, "cwd": record.get("cwd"), "model": message.get("model"),
                     "tokens": None, "seen": {}}
            self.order.append(entry)
            if rid:
                self.requests[rid] = entry
            # The same answer may also stand in another log of the session.
            if usage and not (rid and rid in self.counted):
                entry["tokens"] = [usage.get(source) or 0 for _, source in TOKENS]
            if rid:
                self.counted.add(rid)
        for kind, raw in touched(record):
            place = self.places.find(kind, raw)
            if place:
                entry["seen"][(kind, place[0])] = place[1]

    def segments(self, number):
        return [run["data"] for run in self.runs(number)]

    def runs(self, number, last_cwd=None, now=None):
        """The segments with their anchor and day, going on from `now`."""
        done = [now] if now else []
        for entry in self.order:
            if entry["ms"] is None:
                entry["ms"] = now["end"] if now else 0
            day = str(local_day(entry["ms"]))
            stand = self.places.find("stand", entry["cwd"]) if entry["cwd"] else None
            anchor = self._anchor(entry["seen"])
            if anchor is None and stand and entry["cwd"] != last_cwd:
                anchor = stand[1]
            last_cwd = entry["cwd"]
            if now is None or day != now["day"] or \
                    (anchor is not None and now["anchor"] not in (None, anchor)):
                now = {"day": day, "anchor": anchor or (now and now["anchor"]), "end": 0, "data": {
                    "t": entry["ms"], "n": 0, "log": number, "tokens": {}}}
                done.append(now)
            elif now["anchor"] is None:
                now["anchor"] = anchor
            data = now["data"]
            now["end"] = entry["ms"]
            data["n"] += 1
            if entry["tokens"] and any(entry["tokens"]):
                sums = data["tokens"].setdefault(entry["model"] or "?", [0, 0, 0, 0])
                for i, value in enumerate(entry["tokens"]):
                    sums[i] += value
            marks = list(entry["seen"]) + ([("stand", stand[0])] if stand else [])
            for kind, place in marks:
                counts = data.setdefault(kind, {})
                counts[str(place)] = counts.get(str(place), 0) + 1
        return done

    @staticmethod
    def _anchor(seen):
        weights = {"write": WRITE, "read": READ, "command": COMMAND}
        sums = {}
        for (kind, _), anchor in seen.items():
            sums[anchor] = sums.get(anchor, 0) + weights[kind]
        return max(sums, key=sums.get) if sums else None


def local_day(ms):
    return datetime.fromtimestamp(ms / 1000).date()


def gains(segment, places, ctx, rank="project"):
    """{project: evidence} of one segment, for the given rank."""
    sums = {}
    n = segment.get("n") or 1
    for kind in KINDS:
        per_name = {}
        for place, count in (segment.get(kind) or {}).items():
            path, root = places[int(place)]
            name, found, weight = _classify(ctx, path, root, kind != "command")
            if found == rank and name:
                per_name[name] = per_name.get(name, 0) + count * weight
        for name, count in per_name.items():
            if kind == "stand":
                value = min(STAND_MAX, STAND + STAND_STEP * count)
            else:
                # Many files in one answer are one step of work, not many.
                value = min(count, 2 * n) * {"write": WRITE, "read": READ,
                                             "command": COMMAND}[kind]
            sums[name] = sums.get(name, 0) + value
    return {name: min(SEGMENT_MAX, value) for name, value in sums.items()}


def _classify(ctx, path, root, use_roots):
    key = (path, use_roots)
    if key not in ctx.memo:
        if root:
            ctx.known_roots.setdefault(path, root)
        name, rank = ctx.classify(path, use_roots=use_roots)
        weak = rank == "project" and ctx.is_plain_folder(path)
        ctx.memo[key] = (name, rank, FOLDER if weak else 1.0)
    return ctx.memo[key]


def decide(evidence, start=None):
    """The most plausible project per step, None where nothing is known.

    evidence is a list of {project: gain}. start is a project to begin with;
    leaving it costs like any other change.
    """
    names = sorted({name for step in evidence for name in step} | ({start} if start else set()))
    if not names:
        return [None] * len(evidence)
    score = {n: (0.0 if n == start or not start else -SWITCH) for n in names}
    back = []
    for step in evidence:
        best = max(names, key=lambda n: score[n])
        came, new = {}, {}
        for n in names:
            stay, change = score[n], score[best] - SWITCH
            came[n] = n if stay >= change else best
            new[n] = max(stay, change) + step.get(n, 0.0)
        back.append(came)
        score = new
    path = [max(names, key=lambda n: score[n])]
    for came in reversed(back[1:]):
        path.append(came[path[-1]])
    return path[::-1]


def _advance(score, gain):
    """One step of `decide`, forwards only. The best project stands at zero;
    the empty name stands for every project not seen yet."""
    before = dict(score or {"": 0.0})
    unseen, best = before.get("", 0.0), max(before.values())
    after = {n: max(before.get(n, unseen), best - SWITCH) + gain.get(n, 0.0)
             for n in set(before) | set(gain)}
    top = max(after.values())
    return {n: round(v - top, 4) for n, v in after.items() if not n or v > after[""]}


def follow(records, ctx, state=None):
    """Take in the next answers of a running session.

    The state holds the scores before the segment in progress, that segment
    itself and the project they lead to. It is what `decide` would know at
    this point, no matter in how many portions the answers came.
    """
    state = dict(state or {})
    scores, run = state.get("scores"), state.get("run")
    places = Places(ctx, ctx.temps, state.get("places") or ())
    stream = Stream(places, set())
    for record in records:
        stream.add(record, time_ms(record.get("timestamp")))
    runs = stream.runs(0, state.get("cwd"), copy.deepcopy(run))
    if not runs:
        return state
    if stream.order:
        state["cwd"] = stream.order[-1]["cwd"]
    for done in runs[:-1]:
        scores = _advance(scores, gains(done["data"], places.listed, ctx))
    run = runs[-1]

    now = _advance(scores, gains(run["data"], places.listed, ctx))
    names = sorted((n for n in now if n), key=lambda n: (-now[n], n != state.get("name"), n))
    # Only the places of the segment in progress are needed again.
    used = sorted({int(p) for kind in KINDS for p in run["data"].get(kind) or {}})
    moved = {str(old): str(new) for new, old in enumerate(used)}
    data = {"n": run["data"]["n"], "tokens": {}}
    for kind in KINDS:
        if run["data"].get(kind):
            data[kind] = {moved[p]: c for p, c in run["data"][kind].items()}
    state.update({"scores": scores, "run": dict(run, data=data),
                  "places": [places.listed[i] for i in used],
                  "name": names[0] if names else None})
    return state


def projects(record, ctx):
    """The project of every segment, None where the session shows none."""
    # Booking and families both ask. The record is kept along with the answer,
    # so its id stays its own.
    known = ctx.decided.get(id(record))
    if known is None:
        known = ctx.decided[id(record)] = (record, _projects(record, ctx))
    return known[1]


def started_in(record):
    """The folder a session began in: the first one its log names."""
    return next(iter(record.get("cwd") or {}), None)


def _projects(record, ctx):
    segments, places = record.get("segments") or [], record.get("places") or []
    whole = ctx.session_project(started_in(record))
    if whole:
        return [whole] * len(segments)
    for rank in ("project", "secondary"):
        evidence = [gains(s, places, ctx, rank) for s in segments]
        if any(evidence):
            break
    logs = {}
    for i, segment in enumerate(segments):
        logs.setdefault(segment.get("log") or 0, []).append(i)
    result = [None] * len(segments)
    main = logs.pop(0, [])
    for i, name in zip(main, decide([evidence[i] for i in main])):
        result[i] = name
    for members in logs.values():
        # A subagent works for whoever started it, until its files say otherwise.
        begin = segments[members[0]]["t"]
        before = [i for i in main if segments[i]["t"] <= begin] or main[:1]
        start = result[before[-1]] if before else None
        for i, name in zip(members, decide([evidence[i] for i in members], start)):
            result[i] = name
    return result


def raw_cost(segment, prices):
    from . import archive
    return sum(archive.weighted_tokens(dict(zip([f for f, _ in TOKENS], values)))
               * (archive.price_of(prices, model) or 0.0)
               for model, values in (segment.get("tokens") or {}).items())


def costs(record, prices):
    """The session's dollars per segment, or None without a usable timeline."""
    from . import archive
    total = archive.value(record)
    segments = record.get("segments")
    if total is None or not segments:
        return None
    raw = [raw_cost(s, prices) for s in segments]
    if not sum(raw):
        return None
    factor = total / sum(raw)
    return [r * factor for r in raw]


def per_day(record, prices):
    """{day: dollars} of a session, or None without a usable timeline."""
    spread = costs(record, prices or {})
    if spread is None:
        return None
    days = {}
    for segment, usd in zip(record["segments"], spread):
        day = local_day(segment["t"])
        days[day] = days.get(day, 0.0) + usd
    return days


def book(record, ctx, prices):
    """{(day, project): dollars}, or None without a usable timeline.

    The dollars are Claude Code's own total, spread by what each answer cost.
    """
    from .attribution import UNASSIGNED
    spread = costs(record, prices or {})
    if spread is None:
        return None
    booked = {}
    for segment, name, usd in zip(record["segments"], projects(record, ctx), spread):
        key = (local_day(segment["t"]), name or UNASSIGNED)
        booked[key] = booked.get(key, 0.0) + usd
    return booked
