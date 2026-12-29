"""Which login is active, and which plan Claude Code noted for it.

Limits and plan belong to a login. Whoever switches logins must not see the
numbers of the other one, so everything looked up is stored together with a
short fingerprint of the login it was looked up with. The fingerprint is a
hash; no address, name or id ends up in our files.

At login Claude Code itself writes the plan into its global config. That
makes the right plan visible with the next redraw, without a lookup.
"""

import hashlib
import json
import os

from . import cache, paths, sources


def _login_ids(block):
    """(organization, account) of an OAuth block, or None."""
    org, person = block.get("organizationUuid"), block.get("accountUuid")
    if isinstance(org, str) and org and isinstance(person, str) and person:
        return org, person
    return None


def _fingerprint(ids):
    return hashlib.sha256(":".join(ids).encode("utf-8")).hexdigest()[:12] if ids else None


def _noted_login(env=None):
    """What Claude Code wrote into its global config at login."""
    try:
        data = json.loads(paths.global_config(env).read_text(encoding="utf-8"))
    except Exception:
        return {}
    block = data.get("oauthAccount") if isinstance(data, dict) else None
    return block if isinstance(block, dict) else {}


def hosted(env=None):
    """The login a host such as the desktop app gave this session, or None.

    The app has a login of its own and names it in the environment. The
    credentials file belongs to the terminal and may hold another account.
    """
    env = os.environ if env is None else env
    return _fingerprint(_login_ids({
        "organizationUuid": env.get("CLAUDE_CODE_ORGANIZATION_UUID"),
        "accountUuid": env.get("CLAUDE_CODE_ACCOUNT_UUID")}))


def _stored(env=None):
    """The login whose token lies on this machine."""
    held = _login_ids(sources._oauth(paths.credentials_file(env), keychain=False))
    return _fingerprint(held or _login_ids(_noted_login(env)))


def identity(env=None):
    """A fingerprint of the active login, or None when there is none.

    The host decides, then the credentials file. Older versions keep no ids
    there, and on macOS the login sits in the keychain, which is too slow to
    ask on every redraw; the global config names the same login.
    """
    return hosted(env) or _stored(env)


def token_fits(env=None):
    """Whether the stored token belongs to the active login. Asking with
    another one's token would show that account's plan and limits."""
    host = hosted(env)
    return host is None or host == _stored(env)


def profile(env=None):
    """{"plan", "at"} as noted by Claude Code for the active login, or None."""
    noted = _noted_login(env)
    who = _fingerprint(_login_ids(noted))
    if who is None or who != identity(env):
        return None
    plan = sources.reduce_profile({"organization": {
        "plan_display_label": noted.get("planDisplayName"),
        "rate_limit_tier": noted.get("organizationRateLimitTier"),
        "organization_type": noted.get("organizationType")}})
    if not plan:
        return None
    at = noted.get("profileFetchedAt")
    known = isinstance(at, (int, float)) and not isinstance(at, bool)
    return {"plan": plan, "at": at / 1000 if known else 0.0}


def current_plan(env=None):
    """(display, tier) of the active login, or None.

    Two answers may exist: the server's from our last lookup and the one
    Claude Code noted. Only those of the active login count, and of these the
    newer one.
    """
    answers = []
    who = identity(env)
    stored = cache.read_plan(env)
    if stored and (who is None or stored.get("account") == who):
        age = cache.age(cache.plan_path(env))
        answers.append((-(age or 0.0), sources.plan_from_cache(stored)))
    noted = profile(env)
    if noted:
        answers.append((noted["at"] - cache.now(), sources.plan_from_cache(noted)))
    answers = [a for a in answers if a[1]]
    return max(answers, key=lambda a: a[0])[1] if answers else None
