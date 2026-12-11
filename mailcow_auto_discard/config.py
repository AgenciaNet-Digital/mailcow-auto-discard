"""Settings read from environment variables."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

DEFAULT_ACTION = "discard:Auto-discarded due to permanent non-existent bounce"


class ConfigError(Exception):
    pass


def split_list(raw: str | None) -> tuple[str, ...]:
    """Split a comma and/or whitespace separated list, lowercased."""
    return tuple(item.lower() for item in re.split(r"[,\s]+", raw or "") if item)


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _int(name: str, default: int, minimum: int = 0) -> int:
    raw = _env(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    if raw.lower() in ("1", "true", "yes", "on"):
        return True
    if raw.lower() in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


@dataclass(frozen=True)
class Config:
    watched_senders: tuple[str, ...]
    excluded_recipients: tuple[str, ...]
    expiration_days: int
    sync_interval: int
    lookback_seconds: int
    dry_run: bool
    transport_action: str
    state_file: str
    map_file: str
    postfix_map_file: str
    docker_socket: str
    compose_project: str | None
    postfix_container: str | None
    mysql_container: str | None
    db_user: str
    db_pass: str
    db_name: str
    log_level: str

    @classmethod
    def from_env(cls) -> Config:
        # WATCHED_SENDER_DOMAINS is the name used before 1.0.0; it also accepted addresses.
        watched = split_list(_env("WATCHED_SENDERS") or _env("WATCHED_SENDER_DOMAINS"))
        if not watched:
            raise ConfigError("WATCHED_SENDERS is empty: list the sender domains or addresses to watch")

        action = _env("TRANSPORT_ACTION", DEFAULT_ACTION)
        if not re.match(r"^[a-z0-9_-]+:", action):
            raise ConfigError(f"TRANSPORT_ACTION must look like 'transport:nexthop', got {action!r}")
        if "\n" in action:
            raise ConfigError("TRANSPORT_ACTION must be a single line")

        db_pass = _env("DBPASS")
        if not db_pass:
            raise ConfigError("DBPASS is empty: pass DBPASS=${DBPASS} from mailcow.conf")

        return cls(
            watched_senders=watched,
            excluded_recipients=split_list(_env("EXCLUDED_RECIPIENTS")),
            expiration_days=_int("EXPIRATION_DAYS", 30),
            sync_interval=_int("SYNC_INTERVAL_SECONDS", 60, minimum=5),
            lookback_seconds=_int("LOOKBACK_SECONDS", 3600),
            dry_run=_bool("DRY_RUN"),
            transport_action=action,
            state_file=_env("STATE_FILE", "/app/state/extra_transport_state.json"),
            map_file=_env("MAP_FILE", "/etc/postfix/extra_transport.map"),
            postfix_map_file=_env("POSTFIX_MAP_FILE", "/opt/postfix/conf/extra_transport.map"),
            docker_socket=_env("DOCKER_SOCKET", "/var/run/docker.sock"),
            compose_project=_env("COMPOSE_PROJECT_NAME"),
            postfix_container=_env("POSTFIX_CONTAINER"),
            # DBHOST is the name used before 1.0.0.
            mysql_container=_env("MYSQL_CONTAINER") or _env("DBHOST"),
            db_user=_env("DBUSER", "mailcow"),
            db_pass=db_pass,
            db_name=_env("DBNAME", "mailcow"),
            log_level=_env("LOG_LEVEL", "INFO").upper(),
        )
