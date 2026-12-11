import io
import os
import struct

from mailcow_auto_discard.docker_api import Container, demux
from mailcow_auto_discard.transport_map import HEADER, TransportMap, render

POSTFIX = Container("abc", "postfix", False)


class FakeDocker:
    def __init__(self, code=0):
        self.calls = []
        self.code = code

    def exec(self, container, cmd, env=None, timeout=60):
        self.calls.append(cmd)
        if cmd[0] == "postmap" and self.code == 0:
            path = self.local_map + ".db"
            open(path, "w").close()
        return self.code, "", ""


def make(tmp_path, code=0):
    docker = FakeDocker(code)
    docker.local_map = str(tmp_path / "extra_transport.map")
    tm = TransportMap(docker.local_map, "/opt/postfix/conf/extra_transport.map", "discard:gone",
                      docker, lambda: POSTFIX)
    return tm, docker


def test_render_sorted():
    assert render(["b@x.example", "a@x.example"], "discard:gone") == (
        HEADER + "a@x.example\tdiscard:gone\nb@x.example\tdiscard:gone\n")


def test_sync_writes_and_reloads_only_on_change(tmp_path):
    tm, docker = make(tmp_path)
    assert tm.sync(["a@x.example"]) is True
    assert docker.calls == [["postmap", "/opt/postfix/conf/extra_transport.map"], ["postfix", "reload"]]
    assert oct(os.stat(tm.path).st_mode & 0o777) == "0o644"

    docker.calls.clear()
    assert tm.sync(["a@x.example"]) is False
    assert docker.calls == []

    assert tm.sync(["a@x.example", "b@x.example"]) is True
    assert len(docker.calls) == 2


def test_failed_postmap_is_retried(tmp_path):
    tm, docker = make(tmp_path, code=1)
    try:
        tm.sync(["a@x.example"])
    except Exception:
        pass
    docker.code = 0
    docker.calls.clear()
    # Same content, but no compiled map yet: postmap runs again.
    assert tm.sync(["a@x.example"]) is True
    assert docker.calls[0][0] == "postmap"


def test_demux():
    def frame(stream, data):
        return struct.pack(">BxxxI", stream, len(data)) + data

    raw = frame(1, b"out\n") + frame(2, b"err\n") + frame(1, b"x" * 70000) + b"\x01\x00"
    assert list(demux(io.BufferedReader(io.BytesIO(raw)))) == [(1, b"out\n"), (2, b"err\n"), (1, b"x" * 70000)]
