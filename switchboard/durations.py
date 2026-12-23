"""Reading run times like "30m", "1h30m", "90s" or "until-done"."""
from __future__ import annotations

import re

UNTIL_DONE = "until-done"

_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m|s)")


def parse_run_for(text) -> float | None:
    """Returns seconds, or None for "until-done" (run until the process ends).

    Accepts "30m", "1h", "1h30m", "90s", "45" (minutes) or "until-done".
    Raises ValueError for anything else, so a typo in a join file is caught early.
    """
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        if text <= 0:
            raise ValueError("run time must be more than zero")
        return float(text) * 60
    s = str(text).strip().lower().replace(" ", "")
    if s in ("until-done", "untildone", "done", ""):
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        secs = float(s) * 60
    else:
        pos, secs = 0, 0.0
        for m in _PART.finditer(s):
            if m.start() != pos:
                raise ValueError(f"can't read run time {text!r}")
            n, unit = float(m.group(1)), m.group(2)
            secs += n * {"h": 3600, "m": 60, "s": 1}[unit]
            pos = m.end()
        if pos != len(s) or pos == 0:
            raise ValueError(f"can't read run time {text!r} (use e.g. 30m, 1h30m or until-done)")
    if secs <= 0:
        raise ValueError("run time must be more than zero")
    return secs


def format_secs(secs: float | None) -> str:
    """60 -> "1m", 5400 -> "1h30m", None -> "until done"."""
    if secs is None:
        return "until done"
    secs = int(round(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    out = ""
    if h:
        out += f"{h}h"
    if m:
        out += f"{m}m"
    if s and not h:
        out += f"{s}s"
    return out or "0s"
