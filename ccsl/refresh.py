"""Background refresh of the cache, and of the cost archive.

The status line never touches the network itself. It starts a detached
process here and keeps drawing right away. That process takes a file lock so
several open windows do not all ask at once.

The same process keeps the cost archive growing. Claude Code deletes its
logs after 30 days by default; with the tracker on, the archive is updated
as often as it is cheap, so nobody needs a system timer for it.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

from . import cache, locks, paths, plan_history, sources

# The archive may take a thirtieth of the time: a run of ten seconds comes
# every quarter of an hour, one of ten minutes every five hours.
COLLECT_SHARE, COLLECT_SHARE_SOON = 30, 10
COLLECT_MIN, COLLECT_MAX = 15 * 60, 6 * 3600
# After an update old logs are read once more, in portions.
COLLECT_REST = 2 * 60
AGAIN_SECONDS = 60

# How long to stay away after the server said "too many requests" without
# naming a time.
RATE_LIMIT_PAUSE = 300
# A server that keeps saying "too many requests" gets more room each time,
# up to an hour.
RATE_LIMIT_MAX = 3600
# The plan changes rarely; asking once an hour is plenty.
PLAN_EVERY = 3600


def _wait_from(error, previous=0):
    """Seconds to stay away after a rate-limited answer, None for other errors.

    Retry-After is honoured; without it the pause starts at five minutes and
    doubles while the server keeps refusing.
    """
    if getattr(error, "code", None) != 429:
        return None
    try:
        asked = int(error.headers.get("Retry-After") or 0)
    except (AttributeError, TypeError, ValueError):
        asked = 0
    grown = min(RATE_LIMIT_MAX, previous * 2) if previous else RATE_LIMIT_PAUSE
    return max(RATE_LIMIT_PAUSE, asked, grown)


def rate_limited(path, account=None):
    """True while a rate-limit pause from the server is running."""
    return cache.wait_after_failure(path, account) > 0 and \
        cache.pause_after_failure(path, 0, account)


def due(cache_path, seconds, account=None):
    """Whether the usage lookup should run now: stale or another login's, and
    not pausing."""
    return (cache.is_stale(cache_path, seconds) or not cache.belongs(cache_path, account)) \
        and not cache.pause_after_failure(cache_path, seconds, account)


def plan_due(plan_file, account=None):
    return due(plan_file, PLAN_EVERY, account)


def run_once(cache_path, token, fetch=None, timeout=10, fetch_profile=None,
             plan_path=None, seconds=0, account=None):
    """Look up what is due and write the cache. Always returns 0.

    The token is passed in explicitly and never read here. Otherwise None
    would mean both "no token" and "go get it yourself", and a test could
    slip onto the network through exactly that.

    For the same reason the profile is only fetched on its own when the
    usage lookup is the real one. Whoever injects `fetch` gets no hidden
    network call for the plan.

    Usage and plan are separate lookups with separate files and separate
    pauses: one failing leaves the other untouched. Both are checked again
    after taking the lock, so a window that waited for it does not repeat
    the lookup another window just made. A rate limit on one means no
    request on the other in the same run.

    `account` is the fingerprint of the login the token belongs to. It is
    stored with every answer, so nobody reads it for another login.
    """
    if not token:
        return 0

    handle = locks.acquire(cache.lock_path(cache_path))
    if handle is None:
        return 0

    # Both lookups go to the same server: while it asks for a break, neither
    # is made.
    plan_file = plan_path or cache_path.with_name("plan.json")
    limited = rate_limited(cache_path, account) or rate_limited(plan_file, account)
    belonging = {"account": account} if account else {}
    try:
        if not limited and due(cache_path, seconds, account):
            try:
                lookup = fetch or sources.fetch_usage
                cache.write(cache_path, dict(
                    sources.reduce_usage(lookup(token, timeout=timeout)), **belonging))
                cache.forget_failure(cache_path)
            except Exception as error:
                wait = _wait_from(error, cache.wait_after_failure(cache_path, account))
                limited = limited or wait is not None
                cache.remember_failure(cache_path, wait, account)

        if fetch_profile is None and fetch is None:
            fetch_profile = sources.fetch_profile
        if fetch_profile is not None and not limited and plan_due(plan_file, account):
            try:
                plan = sources.reduce_profile(fetch_profile(token, timeout=timeout))
                if plan:
                    cache.write(plan_file, dict({"plan": plan}, **belonging))
                    plan_history.note(plan, path=Path(plan_file).with_name("plan-history.json"),
                                      account=account)
                cache.forget_failure(plan_file)
            except Exception as error:
                cache.remember_failure(plan_file, _wait_from(
                    error, cache.wait_after_failure(plan_file, account)), account)
    finally:
        locks.release(handle)
    return 0


def _collect_pause(stamp, soon=False):
    """Seconds between two runs, from how long the last one took."""
    try:
        parts = stamp.read_text(encoding="utf-8").split()
        if len(parts) > 2 and int(parts[2]):
            return COLLECT_REST
        took = float(parts[1])
        if soon:
            return min(COLLECT_MAX, max(COLLECT_REST, took * COLLECT_SHARE_SOON))
        return min(COLLECT_MAX, max(COLLECT_MIN, took * COLLECT_SHARE))
    except (OSError, ValueError, IndexError):
        return COLLECT_MIN


def collect_due(env=None, soon=False):
    """Whether the archive should be updated now. `soon` is for a project the
    summary does not know yet: it should not have to wait for its turn."""
    stamp = paths.data_file("collect.stamp", env)
    a = cache.age(stamp)
    return a is None or a > _collect_pause(stamp, soon)


def collect_if_due(cfg, env=None, collect=None, soon=False):
    """Update the cost archive if the tracker is on and the last run is old.

    Runs in the background process with low priority. Any failure is
    swallowed: the archive simply catches up next time.
    """
    if not cfg.get("cost_tracking") or not collect_due(env, soon):
        return False
    stamp = paths.data_file("collect.stamp", env)
    try:
        paths.ensure_data_dir(env)
        # A run that never gets to its end counts as a long one.
        begun = time.time()
        stamp.write_text("{:.0f} {}".format(begun, COLLECT_MAX), encoding="utf-8")
    except Exception:
        return False
    try:
        if hasattr(os, "nice"):
            os.nice(10)
    except Exception:
        pass
    try:
        if collect is None:
            from . import report_cli
            collect = report_cli.collect_and_summarize
        result = collect()
        waiting = result.get("waiting") if isinstance(result, dict) else 0
        stamp.write_text("{:.0f} {:.2f} {}".format(begun, time.time() - begun, waiting or 0),
                         encoding="utf-8")
        return True
    except Exception:
        return False


def detach(command, starter=None):
    """Start a process that outlives this one. Never raises.

    `starter` can be injected in tests. Without it a test that only wants to
    check that nothing raises would really start a process that goes onto the
    network.
    """
    try:
        extra = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            extra["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
        else:
            extra["start_new_session"] = True
        (starter or subprocess.Popen)(command, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      **extra)
    except Exception:
        pass


def spawn(python=None, script=None, starter=None, soon=False):
    """Start the refresh detached. Never raises."""
    script = Path(script) if script else Path(__file__).resolve().parent.parent / "statusline.py"
    detach([str(python or sys.executable), str(script), "--refresh"]
           + (["--soon"] if soon else []), starter)
