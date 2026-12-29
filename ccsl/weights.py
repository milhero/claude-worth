"""What the kinds of tokens cost, measured in input tokens.

Only the RATIOS are written down here, never a price in dollars. Prices follow
from Claude Code's own cost lines (archive.derive_prices), so they cannot go
stale; with the right ratios every cost line gives exactly the list price.

Published at https://platform.claude.com/docs/en/about-claude/pricing. Thinking
tokens are deliberately absent: they are already part of the output tokens.
"""

import re

OUT = 5.0
READ = 0.1
WRITE_5M, WRITE_1H = 1.25, 2.0
# Newer models read the cache for less: family, first version, share.
CHEAP_READS = {"fable": ((5, 1), 0.025), "mythos": ((5, 1), 0.025),
               "opus": ((5, 5), 0.05), "sonnet": ((5, 5), 0.05)}
# Fast mode doubles every price of a request.
FAST = 2
# Haiku 5.5 costs five times as much once a prompt is longer than this.
LONG_HAIKU, LONG_PROMPT = 5, 100_000
# Dollars per web search. They are part of a cost line but no tokens.
SEARCH = 0.01

# How the archive names the kinds, with their name in an answer of the log.
TOKENS = (("in", "input_tokens"), ("out", "output_tokens"),
          ("cache_read", "cache_read_input_tokens"),
          ("cache_write", "cache_creation_input_tokens"))
# The part of cache_write that was written for an hour.
HOUR = "cache_write_1h"
FIELDS = tuple(name for name, _ in TOKENS) + (HOUR,)

_SPELLING = re.compile(r"(\[[^\]]*\])$|-\d{8}$")
_TIMES = re.compile(r"\[x(\d+)\]")
_FAMILY = re.compile(r"claude-([a-z]+)-(\d+)(?:-(\d+))?$")


def base_model(name):
    """One name per model: the cost line adds "[1m]" for large contexts or a
    release date, the answers in the log do not."""
    before = None
    while name != before:
        before, name = name, _SPELLING.sub("", name)
    return name


def _version(model):
    found = _FAMILY.match(base_model(model or ""))
    return (found[1], (int(found[2]), int(found[3] or 0))) if found else (None, (0, 0))


def read_share(model):
    family, version = _version(model)
    since, share = CHEAP_READS.get(family, ((0, 0), READ))
    return share if version >= since else READ


def weighted(values, model=None):
    """Tokens of one model brought to one common measure.

    Without a word on how long the cache was written for, it was an hour: that
    is what a conversation on a subscription does.
    """
    write = values.get("cache_write") or 0
    hour = values.get(HOUR)
    hour = write if hour is None else min(hour, write)
    times = _TIMES.search(model or "")
    return ((values.get("in") or 0) + OUT * (values.get("out") or 0)
            + read_share(model) * (values.get("cache_read") or 0)
            + WRITE_5M * (write - hour) + WRITE_1H * hour) \
        * (int(times[1]) if times else 1) * (values.get("premium") or 1)


def of_answer(usage, model, subagent=False):
    """(name of the model, [tokens in the order of FIELDS]) of one answer.

    An answer at a multiple of the price carries that in the name: "[x2]".
    """
    values = [usage.get(source) or 0 for _, source in TOKENS]
    made = usage.get("cache_creation")
    if isinstance(made, dict):
        hour = made.get("ephemeral_1h_input_tokens") or 0
    else:
        hour = 0 if subagent else values[3]
    family, version = _version(model)
    times = FAST if usage.get("speed") == "fast" else 1
    if family == "haiku" and version >= (5, 5) \
            and values[0] + values[2] + values[3] > LONG_PROMPT:
        times *= LONG_HAIKU
    return (model or "?") + ("[x{}]".format(times) if times > 1 else ""), values + [hour]


def of_segment(values, subagent=False):
    """A list of tokens from the timeline by name. Older ones do not say how
    long the cache was written for; subagents do it for five minutes."""
    named = dict(zip(FIELDS, values))
    if HOUR not in named:
        named[HOUR] = 0 if subagent else named.get("cache_write", 0)
    return named
