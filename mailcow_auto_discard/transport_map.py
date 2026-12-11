"""Writes the postfix transport map and has postfix compile and load it."""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable, Iterable

from .docker_api import Container, DockerClient

log = logging.getLogger(__name__)

HEADER = (
    "# Managed by mailcow-auto-discard: changes made here are overwritten.\n"
    "# To keep a recipient off this list, add it to EXCLUDED_RECIPIENTS.\n"
)
# Files postmap may produce, depending on the table type (hash, btree, lmdb, cdb).
_COMPILED_SUFFIXES = (".db", ".lmdb", ".cdb")


class TransportMapError(Exception):
    pass


def render(recipients: Iterable[str], action: str) -> str:
    return HEADER + "".join(f"{r}\t{action}\n" for r in sorted(recipients))


class TransportMap:
    def __init__(
        self,
        path: str,
        postfix_path: str,
        action: str,
        docker: DockerClient,
        postfix: Callable[[], Container],
    ):
        self.path = path
        self.postfix_path = postfix_path
        self.action = action
        self.docker = docker
        self.postfix = postfix

    def _compiled_is_current(self) -> bool:
        try:
            source = os.stat(self.path).st_mtime
        except FileNotFoundError:
            return False
        for suffix in _COMPILED_SUFFIXES:
            try:
                if os.stat(self.path + suffix).st_mtime >= source:
                    return True
            except FileNotFoundError:
                continue
        return False

    def sync(self, recipients: Iterable[str]) -> bool:
        """Bring the map in line with `recipients`. Returns True if postfix was updated."""
        content = render(recipients, self.action)
        try:
            with open(self.path, encoding="utf-8") as f:
                current = f.read()
        except FileNotFoundError:
            current = None
        if content == current and self._compiled_is_current():
            return False

        if content != current:
            directory = os.path.dirname(self.path) or "."
            fd, tmp = tempfile.mkstemp(dir=directory, prefix=".extra_transport-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(content)
                os.chmod(tmp, 0o644)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
                raise

        container = self.postfix()
        self._run(container, ["postmap", self.postfix_path], "postmap")
        self._run(container, ["postfix", "reload"], "postfix reload")
        return True

    def _run(self, container: Container, cmd: list[str], label: str) -> None:
        code, out, err = self.docker.exec(container, cmd)
        for line in (out + err).splitlines():
            if line.strip():
                log.info("[%s] %s", label, line.strip())
        if code != 0:
            raise TransportMapError(f"{label} exited with code {code}")
