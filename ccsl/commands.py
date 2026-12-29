"""Paths named in shell commands."""

import json
import re

# Only the command field, not the whole text. CLAUDE.md and memory files name
# project paths and sit in every session's prompt; counting them would find
# the same project everywhere.
COMMAND_FIELD = re.compile(r'"command"\s*:\s*"((?:[^"\\]|\\.)*)"')

# Absolute paths in shell commands: POSIX (two parts at least), ~/..., and
# Windows drive paths.
POSIX_PATH = re.compile(r"(?<![\w/.~-])(/[A-Za-z0-9._@+-]+(?:/[A-Za-z0-9._@+-]+)+)")
HOME_PATH = re.compile(r"(?<![\w/])(~/[A-Za-z0-9._@+/-]+)")
WINDOWS_PATH = re.compile(r"(?<![\w])([A-Za-z]:[\\/][^\s\"'<>|;&*?]+)")


def unescape(json_string):
    """The text of a JSON string literal without its escapes."""
    try:
        return json.loads('"' + json_string + '"')
    except ValueError:
        return json_string


def paths_in_command(command):
    found = POSIX_PATH.findall(command) + HOME_PATH.findall(command)
    found += WINDOWS_PATH.findall(command)
    return [p.rstrip(".,:;)") for p in found]
