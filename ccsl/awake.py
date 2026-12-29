"""Keep the computer awake while there is work, and go on at a set time.

A session that ran into its usage limit can only go on after the reset if the
computer is awake then. So two things are kept here:

* Booked times. One small file per session says when it goes on and with which
  words. The mod inside the session (hooks/register.tsx) hands them in when the
  time has come; a booking that was taken is marked and used only once. A
  session the limit stopped has one too when nobody asked for it yet: it is
  only the offer to go on, and holds nothing awake.
* A single background process. It holds the computer awake while a session is
  at work or a time is booked, and ends by itself when neither is left. Only
  the system is held, the screen may go dark.

Windows: the process asks for the system to stay on and also sets a timer that
wakes a computer someone put to sleep by hand. Neither needs admin rights.
macOS: caffeinate holds the system. Waking a sleeping Mac at a set time needs
root there, so it is held until then instead. A closed lid still wins.

On battery only work in progress counts: a night of waiting would empty it.
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import locks, paths, processes, session_project, sources

CHECK_EVERY = 15
# Between two answers a session is idle for a moment; do not let go at once.
LET_GO_AFTER = 90
# After its time a booking has this long to be picked up while held awake.
PICK_UP = 600
# A booking nobody came for, its session being closed, is dropped after a day.
FORGET_AFTER = 86400
# The server's reset is a round minute; ask a little later. Several sessions
# do not all start in the same second.
AFTER_RESET, SPREAD = 60, 60
# A session that meets the limit again right after it was woken tries this often.
RETRY_AFTER, RETRY_WITHIN, RETRIES = 180, 900, 3
FULL = 99


# --- Booked times --------------------------------------------------------------

def bookings_dir(env=None):
    return paths.data_file("wakes", env)


def _booking(session, env=None):
    return bookings_dir(env) / session_project.state_path(session, env).name


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data["at"], (int, float)) else None
    except Exception:
        return None


def book(session, at, text, env=None, limit=False, by="person", **more):
    """Note when a session goes on.

    limit: it waits for a reset, and only while its work is unfinished. A time
    the person named holds in any case.
    by: "person", "setting" (keep_going), or None for an offer nobody took yet.
    more: "stopped", the limit has already stopped it; "declined", the person
    does not want it to go on by itself; "tries" and "stuck", see refused;
    "before", the reset a stopped session waited for until a time was named.
    """
    _write(session, dict({"session": session, "at": at, "text": text, "limit": limit,
                          "by": by}, **more), env)


def _write(session, booking, env=None):
    paths.write_atomic(_booking(session, env), json.dumps(booking, ensure_ascii=False))


def counts(booking, going):
    """Whether it wakes the session. going: the setting keep_going, as it is now."""
    by = booking.get("by", "person")
    return not booking.get("done") and (by == "person" or (by == "setting" and going))


def offered(booking, going, now=None):
    """Whether a session stands still and nobody has said yet to go on.

    It stands a day beyond the reset: whoever comes back then can go on at once.
    """
    return bool(booking.get("stopped") and not booking.get("done")
                and booking["at"] > (now or time.time()) - FORGET_AFTER
                and not counts(booking, going))


def booked(session, env=None):
    found = _load(_booking(session, env))
    return found if found and not found.get("taken") else None


def resumed(session, env=None):
    """The booking a session at work was woken by, until that work is done."""
    found = _load(_booking(session, env))
    return found if found and found.get("taken") else None


def just_resumed(session, now=None, env=None):
    found = resumed(session, env)
    return found if found and (now or time.time()) - found["taken"] <= RETRY_WITHIN else None


def accept(session, env=None):
    """The person wants the offered session to go on when the limit has reset."""
    found = booked(session, env)
    _write(session, dict(found, by="person", declined=False, stuck=False, tries=0), env)
    return found["at"]


def withdraw(session, env=None):
    """The person no longer wants it. A session the limit holds is offered again."""
    found = booked(session, env)
    if found and found.get("stopped") and not found.get("done"):
        # Back to the reset it waited for before the person named a time.
        found.update(found.pop("before", None) or {})
        _write(session, dict(found, by=None, declined=True), env)
        return True
    return bool(found) and cancel(session, env)


def cancel(session, env=None):
    try:
        _booking(session, env).unlink()
        return True
    except OSError:
        return False


def settle(session, env=None, agents=0):
    """The session is at work by other means, or came to its end: nothing holds it now.

    What the person asked for stays noted, for the case that it is stopped again.
    agents: helpers still running. The work it was woken for goes on with them,
    and their end starts the session once more, which settles it then.
    """
    found = _load(_booking(session, env))
    if not found or not any(found.get(key) for key in ("limit", "stopped", "taken")) \
            or (found.get("taken") and agents):
        return
    if found.get("by", "person") == "person" and not found.get("taken"):
        _write(session, dict(found, done=True), env)
    else:
        cancel(session, env)


def late(session, since, going, env=None):
    """A time that passed while the session was closed is only offered.

    since: when it was opened. Whoever opens it later may just want to read.
    """
    found = booked(session, env)
    if found and isinstance(since, (int, float)) and found["at"] < since and counts(found, going):
        _write(session, dict(found, by=None, stopped=True), env)


def refused(session, now=None, env=None):
    """The work a session was woken for broke off. Try again soon, else offer it.

    The server may reset a little later than it said, this clock be ahead, or
    the network not be back yet after a sleep. Whoever counted on the session
    must not find it standing still without a word.
    """
    now, found = now or time.time(), resumed(session, env)
    if not found:
        return False
    if just_resumed(session, now, env) and found.get("tries", 0) < RETRIES:
        _write(session, dict(found, taken=None, at=now + RETRY_AFTER,
                             tries=found.get("tries", 0) + 1), env)
        return True
    _write(session, dict(found, taken=None, at=now, by=None, stopped=True, stuck=True), env)
    return False


def switched(on, now=None, env=None):
    """keep_going was changed: sessions a limit holds follow, those of the person do not."""
    now = now or time.time()
    for path in bookings_dir(env).glob("*.json"):
        found = _load(path)
        if found and found.get("limit") and not found.get("taken") \
                and found.get("by", "person") != "person":
            # A reset that has passed is over: nobody expects work to begin now.
            by = "setting" if on and found["at"] > now else None
            paths.write_atomic(path, json.dumps(dict(found, by=by, declined=False),
                                                ensure_ascii=False))


def take(session, now=None, env=None, going=True, at_work=False):
    """The booking whose time has come. It is marked, so nobody takes it twice.

    at_work: the session is working already. A time the person named is met with
    that. One that waits for a reset stays until the work is done, see settle.
    """
    now = now or time.time()
    path, found = _booking(session, env), booked(session, env)
    if not found or found["at"] > now or not counts(found, going):
        return None
    if at_work:
        if not found.get("limit"):
            cancel(session, env)
        return None
    mine = path.with_name(path.name + ".{}".format(os.getpid()))
    try:
        os.replace(str(path), str(mine))
        mine.unlink()
        _write(session, dict(found, taken=now), env)
    except OSError:
        return None
    return found


def all_booked(now=None, env=None, going=True, running=None):
    """The times still worth waiting for.

    running: the sessions there are. In one that was closed nothing can go on.
    """
    now, times = now or time.time(), []
    for path in bookings_dir(env).glob("*.json"):
        found = _load(path)
        if found is None:
            continue
        if max(found["at"], found.get("taken") or 0) < now - FORGET_AFTER:
            try:
                path.unlink()
            except OSError:
                pass
        elif found["at"] >= now - PICK_UP and counts(found, going) and not found.get("taken") \
                and (running is None or found.get("session") in running):
            times.append(found["at"])
    return sorted(times)


def needs(going, now=None, env=None):
    """(working, times): what the computer has to stay awake for.

    Work counts with the setting keep_going, and in a session that was woken:
    what goes on after a reset is not to be cut off by the computer's sleep.
    """
    open_now = processes.sessions(env)
    busy = [s["sessionId"] for s in open_now if s.get("status") == "busy"]
    working = any(going or resumed(session, env) for session in busy)
    return working, all_booked(now, env, going, {s["sessionId"] for s in open_now})


def after_reset(windows, now=None, spread=0):
    """When work can go on: just after the last full window resets, or None.

    A window at 99 percent only counts as the full one where none is at 100.
    """
    now, times = now or time.time(), []
    full = min(100, max([w.get("percent", 0) for w in windows] or [0]))
    for w in windows:
        when = sources._from_iso(w.get("resets_at"))
        if w.get("percent", 0) >= max(full, FULL) and when and when.timestamp() > now:
            times.append(when.timestamp())
    return max(times) + AFTER_RESET + spread % SPREAD if times else None


def parse_time(text, now=None):
    """Seconds since the epoch from "3 min", "2 h", "2 Stunden" or "07:05"."""
    now, text = now or time.time(), str(text or "").strip().lower()
    span = re.match(r"^(?:in\s+)?(\d{1,4})\s*(?:(m|min|mins|minutes?|minuten)|"
                    r"h|hrs?|hours?|std|stunden?)\.?$", text)
    if span:
        return now + int(span.group(1)) * (60 if span.group(2) else 3600)
    clock = re.match(r"^(?:um\s+|at\s+)?(\d{1,2})[:.](\d{2})(?:\s*uhr)?$", text)
    if not clock or int(clock.group(1)) > 23 or int(clock.group(2)) > 59:
        return None
    # Without a zone, so that 07:05 is 07:05 also after a night of clock change.
    here = datetime.fromtimestamp(now)
    then = here.replace(hour=int(clock.group(1)), minute=int(clock.group(2)),
                        second=0, microsecond=0)
    return (then if then > here else then + timedelta(days=1)).timestamp()


# --- Holding the computer awake ---------------------------------------------------

class Windows:
    CONTINUOUS, SYSTEM = 0x80000000, 0x00000001

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
        self.kernel.SetThreadExecutionState.restype = wintypes.DWORD
        self.kernel.CreateWaitableTimerW.argtypes = (wintypes.LPVOID, wintypes.BOOL,
                                                     wintypes.LPCWSTR)
        self.kernel.CreateWaitableTimerW.restype = wintypes.HANDLE
        self.kernel.SetWaitableTimer.argtypes = (
            wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG,
            wintypes.LPVOID, wintypes.LPVOID, wintypes.BOOL)
        self.kernel.CancelWaitableTimer.argtypes = (wintypes.HANDLE,)
        self.alarm = None

    def hold(self, on):
        # The system forgets this by itself when the process ends.
        return bool(self.kernel.SetThreadExecutionState(
            self.CONTINUOUS | (self.SYSTEM if on else 0)))

    def wake_at(self, at):
        """Set or clear the timer that ends a sleep. True if the system agrees."""
        if self.alarm is None:
            self.alarm = self.kernel.CreateWaitableTimerW(None, True, None)
        if at is None:
            return bool(self.kernel.CancelWaitableTimer(self.alarm))
        # Absolute time, counted from 1601 in units of 100 ns: a span would
        # stand still while the computer sleeps.
        due = self.ctypes.c_longlong(int((at + 11644473600) * 10_000_000))
        self.ctypes.set_last_error(0)
        done = self.kernel.SetWaitableTimer(self.alarm, self.ctypes.byref(due), 0,
                                            None, None, True)
        return bool(done) and self.ctypes.get_last_error() != 50  # not supported

    def on_battery(self):
        status = (self.ctypes.c_ubyte * 12)()
        return bool(self.kernel.GetSystemPowerStatus(status)) and status[0] == 0


class Mac:
    def __init__(self):
        self.child = None

    def hold(self, on):
        running = self.child is not None and self.child.poll() is None
        if on and not running:
            # -w: caffeinate ends with this process, however that ends.
            self.child = subprocess.Popen(
                ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif not on and running:
            self.child.terminate()
            self.child.wait(timeout=5)
        return True

    def wake_at(self, at):
        return at is None

    def on_battery(self):
        try:
            out = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True,
                                 text=True, timeout=5).stdout
        except Exception:
            return False
        return "'Battery Power'" in out


def is_held():
    """Whether this system can be kept awake at all."""
    return sys.platform in ("win32", "darwin")


def system():
    """The way this system is held awake, or None where there is none."""
    if sys.platform == "win32":
        return Windows()
    return Mac() if sys.platform == "darwin" else None


def wanted(working, times, battery):
    """Whether the computer has to stay awake now."""
    return bool(working or (times and not battery))


def status_path(env=None):
    return paths.data_file("awake.json", env)


def run(keep_going, env=None, machine=None, clock=time.time, sleep=time.sleep):
    """The background process: hold while needed, then end. One per computer.

    keep_going is a function, so a changed setting counts at once.
    """
    machine = machine or system()
    if machine is None:
        return 0
    handle = locks.acquire(paths.data_file("awake.lock", env))
    if handle is None:
        return 0
    needed_at, held, alarm = clock(), None, None
    try:
        while True:
            now = clock()
            working, times = needs(bool(keep_going()), now, env)
            if working or times:
                needed_at = now
            hold = wanted(working, times, machine.on_battery()) or \
                (bool(held) and now - needed_at < LET_GO_AFTER)
            upcoming = next((t for t in times if t > now), None)
            if hold != held or upcoming != alarm:
                machine.hold(hold)
                rings = machine.wake_at(upcoming - 30 if upcoming else None)
                held, alarm = hold, upcoming
                _note({"pid": os.getpid(), "holding": hold, "working": working,
                       "next": upcoming, "wakes_from_sleep": bool(upcoming and rings)}, env)
            if not times and not working and now - needed_at >= LET_GO_AFTER:
                return 0
            sleep(CHECK_EVERY)
    finally:
        machine.hold(False)
        _note({"pid": None, "holding": False}, env)
        locks.release(handle)


def _note(what, env=None):
    try:
        paths.write_atomic(status_path(env), json.dumps(what))
    except OSError:
        pass


def running(env=None):
    """Whether the background process holds its lock right now."""
    handle = locks.acquire(paths.data_file("awake.lock", env))
    locks.release(handle)
    return handle is None


def spawn(python=None, script=None):
    """Start the background process detached. Never raises."""
    from . import refresh
    refresh.detach([str(python or sys.executable),
                    str(script or Path(__file__).resolve().parent.parent / "statusline.py"),
                    "--awake"])
