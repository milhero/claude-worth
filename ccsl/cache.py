"""Cache for the account lookups.

Writes go through a temporary file and a rename. The rename is atomic on all
three systems, so a reader running at the same moment never sees half a file.
"""

import json
import time
from pathlib import Path

from . import paths

# Upper bound of usefulness. Even with a very high cache_seconds, nothing
# older than this is shown: an hour-old percentage is worse than none.
MAX_AGE = 3600


def default_path(env=None):
    return paths.data_file("cache.json", env)


def lock_path(path=None):
    p = Path(path) if path else default_path()
    return p.with_name(p.name + ".lock")


def failure_path(path=None):
    p = Path(path) if path else default_path()
    return p.with_name(p.name + ".failed")


def _failure(path):
    """(seconds to stay away, login) of the last failed lookup."""
    try:
        parts = failure_path(path).read_text(encoding="utf-8").split()
        return int(parts[0]), (parts[1] if len(parts) > 1 else None)
    except (OSError, ValueError, IndexError):
        return 0, None


def _other_login(noted, account):
    return bool(account and noted and noted != account)


def wait_after_failure(path, account=None):
    """The pause the server asked this login for, 0 if none."""
    wait, noted = _failure(path)
    return 0 if _other_login(noted, account) else wait


def remember_failure(path, wait=None, account=None):
    """Note a failed lookup, optionally with how long to stay away.

    A failure here has no consequences.
    """
    try:
        failure_path(path).parent.mkdir(parents=True, exist_ok=True)
        failure_path(path).write_text(
            " ".join([str(int(wait or 0))] + ([account] if account else []))
            if wait or account else "", encoding="utf-8")
    except Exception:
        pass


def forget_failure(path):
    try:
        failure_path(path).unlink()
    except Exception:
        pass


def pause_after_failure(path, seconds, account=None):
    """True while a failed lookup is younger than its pause.

    Without this pause the cache would stay old and every redraw would start
    the next attempt right away. A server that asked for a longer break
    (rate limit) gets it. The pause of another login does not count.
    """
    a = age(failure_path(path))
    if a is None:
        return False
    asked, noted = _failure(path)
    return not _other_login(noted, account) and a < max(seconds, asked)


def plan_path(env=None):
    return paths.data_file("plan.json", env)


def now():
    return time.time()


def age(path):
    """Age in seconds, or None if the file is missing."""
    try:
        return time.time() - Path(path).stat().st_mtime
    except Exception:
        return None


def is_stale(path, seconds):
    a = age(path)
    return a is None or a > seconds


def belongs(path, account):
    """Whether the file holds an answer for this login."""
    if account is None:
        return True
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and data.get("account") == account


def read(path, max_age, account=None):
    """The cached data, or None if missing, broken, too old or another login's."""
    a = age(path)
    if a is None or a > min(max_age, MAX_AGE):
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or (account and data.get("account") != account):
        return None
    return data


def write(path, data):
    """Write atomically. A failure to write is no reason to stop."""
    try:
        paths.write_atomic(path, json.dumps(data, ensure_ascii=False))
    except Exception:
        pass


PLAN_MAX_AGE = 7 * 86400


def read_plan(env=None):
    """The stored plan answer. Unlike usage it stays good for a week."""
    path = plan_path(env)
    a = age(path)
    if a is None or a > PLAN_MAX_AGE:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}

