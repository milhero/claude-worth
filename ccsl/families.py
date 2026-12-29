"""Which projects are parts of another one.

Work on one thing rarely stays in one folder: test benches, clones, bundles,
folders for screenshots. Each of them would become a project of its own and
hide what the main one really cost. So they are shown and summed under it.

Four signs say that a project is a part, from the surest to the weakest:

  clone   its repository was cloned from the main project's folder, or both
          have the same remote.
  folder  its folder is named after the main one: engine and engine-lab.
  name    both share a telling word AND at least half of its work happened in
          sessions that also worked on the main project.
  beside  it is a plain folder, no repository, and the work right before and
          after it was nearly always the same project.

Common sessions alone never suffice: two projects of one's own often share an
evening. A rule beats all of it: "parent": "Name" puts a project under
another one, "parent": "" keeps it apart.

Once found, a link stays until the evidence has clearly gone, so numbers do
not jump back and forth around a threshold.
"""

import collections
import json
import re
from pathlib import Path

from . import attribution, paths, timeline
from .rules import normalize

# Share of the part's work done in sessions with the main project, and next
# to it. A link that exists holds until half of that.
TOGETHER, BESIDE, HOLD = 0.5, 0.8, 0.5
# How much bigger the main project has to be.
BIGGER = {"clone": 0.0, "remote": 1.0, "folder": 1.0, "name": 2.0, "beside": 5.0}
KINDS = ("clone", "remote", "folder", "name", "beside")
# What every second folder is called connects nothing.
EVERYDAY = frozenset(
    "app apps web api server client site test tests testing new old neu alt copy kopie main "
    "src bin lib libs tool tools docs doc data scripts script project projects projekt "
    "projekte backup build dist demo tmp temp work the and und my mein".split())
MIN_WORDS = 4      # letters in common, so "mc" alone connects nothing
MIN_INITIALS = 3


def default_path(env=None):
    return paths.data_file("project-families.json", env)


def load(path=None, env=None):
    try:
        links = json.loads(Path(path or default_path(env)).read_text(encoding="utf-8"))["links"]
        return {c: dict(link) for c, link in links.items() if link.get("parent")}
    except Exception:
        return {}


def save(links, path=None, env=None):
    paths.write_atomic(path or default_path(env), json.dumps(
        {"links": links}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def _words(name):
    return [w for w in re.split(r"[\W_]+", name.lower()) if w]


def _telling(words):
    return {w for w in words if w not in EVERYDAY and not w.isdigit()}


def _origin(folder):
    """The remote of a repository in one spelling, without any login in it."""
    try:
        text = Path(folder, ".git", "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = re.search(r'\[remote "origin"\][^\[]*?\burl\s*=\s*(\S+)', text)
    if not found:
        return None
    url = re.sub(r"^file://", "", found.group(1))
    if url.startswith(("/", "~")) or url[1:3] in (":/", ":\\"):
        return normalize(re.sub(r"/\.git/?$", "", url))
    url = re.sub(r"^\w+://", "", url).rsplit("@", 1)[-1]
    return re.sub(r"\.git/?$", "", url).replace(":", "/").rstrip("/").lower()


class _Evidence:
    """Everything the records tell about how projects relate."""

    def __init__(self, records, ctx, prices):
        self.usd = collections.Counter()
        self.together = collections.defaultdict(collections.Counter)
        self.beside = collections.defaultdict(collections.Counter)
        self.folders = collections.defaultdict(collections.Counter)
        for record in records or []:
            own = collections.Counter()
            for (_, name), usd in attribution.bookings(record, ctx, prices).items():
                own[name] += usd
            for name, usd in own.items():
                self.usd[name] += usd
                for other in own:
                    if other != name:
                        self.together[name][other] += usd
            self._places(record, ctx)
            self._neighbours(record, ctx, prices)
        del self.usd[attribution.UNASSIGNED]

        self.repository, self.origin, self.folder, self.words = {}, {}, {}, {}
        for name in self.usd:
            known = self.folders[name].most_common()
            self.folder[name] = known[0][0] if known else None
            self.repository[name] = any(ctx.git_root(f) == f for f, _ in known)
            # A clone lying in a corner of a project does not speak for it.
            origins = {_origin(f) for f, _ in known}
            self.origin[name] = origins.pop() if len(origins) == 1 else None
            words = _words(name)
            if self.folder[name]:
                words += _words(self.folder[name].rsplit("/", 1)[-1])
            self.words[name] = _telling(words)
            initials = "".join(w[0] for w in dict.fromkeys(_words(name)))
            if len(initials) >= MIN_INITIALS:
                self.words[name].add(initials)

    def _places(self, record, ctx):
        places = record.get("places")
        if places is None:
            places = [(p, None) for p in record.get("cwd") or {}]
        for path, root in places:
            name, rank = ctx.classify(path)
            folder = root or ctx.git_root(path)
            if not folder or folder in ctx.neutral:
                folder = ctx.project_folder(path) or path
            if rank == "project":
                self.folders[name][folder] += 1

    def _neighbours(self, record, ctx, prices):
        costs = timeline.costs(record, prices)
        if costs is None:
            return
        segments, names = record["segments"], timeline.projects(record, ctx)
        main = [i for i, s in enumerate(segments) if not s.get("log")]
        for order, share in ((main, 0.5), (main[::-1], 0.5)):
            now = before = None
            for i in order:
                if names[i] is None:
                    continue
                if names[i] != now:
                    now, before = names[i], now
                self.beside[now][before] += costs[i] * share
        for i, segment in enumerate(segments):
            if segment.get("log") and names[i]:
                # A subagent's neighbour is whoever started it.
                started = [names[m] for m in main if segments[m]["t"] <= segment["t"]]
                if started and started[-1] != names[i]:
                    self.beside[names[i]][started[-1]] += costs[i]

    def share_together(self, child, parent):
        return self.together[child][parent] / self.usd[child] if self.usd[child] else 0.0

    def share_beside(self, child, parent):
        whole = sum(self.beside[child].values())
        return self.beside[child][parent] / whole if whole else 0.0

    def why(self, child, parent, named, held):
        """The surest sign that child is a part of parent, or None."""
        ratio = self.usd[parent] / self.usd[child] if self.usd[child] else 0.0
        ease = HOLD if held else 1.0
        origin, folder = self.origin[child], self.folder[parent]
        words = self.words[child] & self.words[parent]
        base = folder.rsplit("/", 1)[-1].lower() if folder else ""
        mine = self.folder[child].rsplit("/", 1)[-1].lower() if self.folder[child] else ""
        signs = {
            "clone": origin and origin in self.folders[parent],
            "remote": origin and origin == self.origin[parent],
            "folder": len(base) >= MIN_WORDS and base not in EVERYDAY
            and re.match(re.escape(base) + r"[-_. ]", mine),
            "name": (sum(map(len, words)) >= MIN_WORDS
                     or any(len(w) >= MIN_INITIALS and w not in _words(parent) for w in words))
            and self.share_together(child, parent) >= TOGETHER * ease,
            "beside": not self.repository[child] and child not in named
            and self.share_beside(child, parent) >= BESIDE * ease,
        }
        for kind in KINDS:
            if signs[kind] and ratio >= (min(1.0, BIGGER[kind]) if held else BIGGER[kind]):
                return kind
        return None


def find(records, ctx, prices, user_rules=(), before=None):
    """{part: {"parent": main project, "why": sign}}, one level deep."""
    known = _Evidence(records, ctx, prices)
    before = before or {}
    ruled = {r["project"]: r["parent"] or None for r in user_rules or ()
             if r.get("project") and isinstance(r.get("parent"), str)}
    named = {r.get("project") for r in user_rules or ()}
    # Notes and settings belong to every project, so to none.
    able = [n for n in known.usd if known.folders[n] or n not in _side_work(ctx)]

    links = {}
    for child in able:
        if child in ruled:
            if ruled[child] and ruled[child] != child:
                links[child] = {"parent": ruled[child], "why": "rule"}
            continue
        best = None
        for parent in able:
            if parent == child:
                continue
            held = (before.get(child) or {}).get("parent") == parent
            why = known.why(child, parent, named, held)
            if why:
                rank = (held, -KINDS.index(why), known.share_together(child, parent),
                        known.usd[parent])
                if best is None or rank > best[0]:
                    best = (rank, parent, "clone" if why == "remote" else why)
        if best:
            links[child] = {"parent": best[1], "why": best[2]}
    return _to_the_top(links)


def _side_work(ctx):
    return {r.get("project") for r in ctx.rules if r.get("rank") == "secondary"}


def _to_the_top(links):
    """Parts of parts belong to the main project. Circles are cut."""
    result = {}
    for child, link in links.items():
        seen, top = [child], link["parent"]
        while top in links and top not in seen:
            seen.append(top)
            top = links[top]["parent"]
        if top in seen:
            # A circle: its first name in the alphabet leads it.
            circle = seen[seen.index(top):]
            top = min(circle)
        if top != child:
            result[child] = dict(link, parent=top)
    return result


def arrange(projects, links, fields):
    """Rows for a table: main projects with their sum, their parts below.

    The projects themselves stay as they are. A main project without work of
    its own in this selection still gets its row.
    """
    links = links or {}
    rows, order = {}, []

    def row(name):
        if name not in rows:
            rows[name] = {"name": name, "parts": []}
            rows[name].update(dict.fromkeys(fields, 0.0))
            order.append(name)
        return rows[name]

    for project in projects:
        parent = (links.get(project["name"]) or {}).get("parent")
        target = row(parent or project["name"])
        for field in fields:
            target[field] += project.get(field) or 0
        if parent:
            target["parts"].append(project)
    for one in rows.values():
        one["parts"].sort(key=lambda p: -(p.get("api_usd") or 0))
        for field in fields:
            one[field] = round(one[field], 6)
    return sorted((rows[n] for n in order), key=lambda r: -(r.get("api_usd") or 0))
