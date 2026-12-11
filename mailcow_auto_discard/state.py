"""Persistent state: discarded recipients and the log position already processed."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

STATE_VERSION = 2


class StateError(Exception):
    pass


def now() -> datetime:
    """Current time, timezone-aware, in the container's local timezone (TZ)."""
    return datetime.now().astimezone()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    # Files written before 1.0.0 hold naive local times.
    return parsed if parsed.tzinfo else parsed.astimezone()


_DOCKER_TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$")


def docker_ts_to_since(ts: str) -> str | None:
    """Convert a Docker log timestamp (RFC 3339, nanoseconds) to the API's "since" format."""
    m = _DOCKER_TS_RE.match(ts)
    if not m:
        return None
    base, frac, zone = m.groups()
    dt = datetime.fromisoformat(base + ("+00:00" if zone == "Z" else zone))
    return f"{int(dt.timestamp())}.{(frac or '').ljust(9, '0')[:9]}"


def since_minus(since: str, seconds: int) -> str:
    whole, _, frac = since.partition(".")
    return f"{int(whole) - seconds}.{frac or '0'}"


@dataclass
class Entry:
    added_at: str
    expires_at: str | None
    sender: str | None = None
    reason: str | None = None


class State:
    def __init__(self, path: str):
        self.path = path
        self.recipients: dict[str, Entry] = {}
        # Docker "since" value of the last log line processed.
        self.cursor: str | None = None

    @classmethod
    def load(cls, path: str) -> State:
        state = cls(path)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return state
        except (OSError, ValueError) as e:
            # Starting empty would wipe the transport map, so refuse instead.
            raise StateError(f"cannot read state file {path}: {e}") from e

        if not isinstance(data, dict):
            raise StateError(f"unexpected content in state file {path}")
        if "version" in data:
            state.cursor = data.get("cursor")
            entries = data.get("recipients", {})
        else:
            entries = data  # pre-1.0.0 layout: {recipient: {added_at, expires_at}}

        for recipient, raw in entries.items():
            try:
                parse_time(raw["added_at"])
                parse_time(raw.get("expires_at"))
            except (KeyError, TypeError, ValueError) as e:
                raise StateError(f"bad entry for {recipient!r} in {path}: {e}") from e
            state.recipients[recipient.lower()] = Entry(
                added_at=raw["added_at"],
                expires_at=raw.get("expires_at"),
                sender=raw.get("sender"),
                reason=raw.get("reason"),
            )
        return state

    def save(self) -> None:
        data = {
            "version": STATE_VERSION,
            "cursor": self.cursor,
            "recipients": {r: asdict(e) for r, e in sorted(self.recipients.items())},
        }
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise

    def add(self, recipient: str, at: datetime, expiration_days: int, sender: str, reason: str) -> bool:
        if recipient in self.recipients:
            return False
        expires = (at + timedelta(days=expiration_days)).isoformat() if expiration_days else None
        self.recipients[recipient] = Entry(at.isoformat(), expires, sender, reason)
        return True

    def expire(self, at: datetime) -> list[str]:
        expired = [
            r for r, e in self.recipients.items() if e.expires_at and parse_time(e.expires_at) <= at
        ]
        for r in expired:
            del self.recipients[r]
        return expired

    def remove_matching(self, matcher) -> list[str]:
        removed = [r for r in self.recipients if r in matcher]
        for r in removed:
            del self.recipients[r]
        return removed

