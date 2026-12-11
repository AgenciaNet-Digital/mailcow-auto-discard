import json
from datetime import datetime, timedelta

import pytest

from mailcow_auto_discard.postfix_log import AddressMatcher
from mailcow_auto_discard.state import State, StateError, docker_ts_to_since, since_minus


def test_migrates_pre_1_0_layout(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({
        "a@remote.example": {"added_at": "2026-10-30T15:45:52.183393", "expires_at": "2027-10-30T15:45:52.183393"},
        "b@remote.example": {"added_at": "2026-10-30T15:45:52.183393", "expires_at": None},
    }))
    state = State.load(str(path))
    assert set(state.recipients) == {"a@remote.example", "b@remote.example"}
    assert state.cursor is None

    state.cursor = "1796995980.000000000"
    state.save()
    saved = json.loads(path.read_text())
    assert saved["version"] == 2
    assert saved["cursor"] == "1796995980.000000000"
    assert saved["recipients"]["a@remote.example"]["added_at"] == "2026-10-30T15:45:52.183393"

    again = State.load(str(path))
    assert again.cursor == state.cursor
    assert set(again.recipients) == set(state.recipients)


def test_missing_file_is_empty(tmp_path):
    state = State.load(str(tmp_path / "none.json"))
    assert state.recipients == {}


def test_corrupt_file_refuses_to_start(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json")
    with pytest.raises(StateError):
        State.load(str(path))


def test_add_and_expire_with_naive_legacy_times(tmp_path):
    state = State(str(tmp_path / "s.json"))
    now = datetime.now().astimezone()
    assert state.add("new@remote.example", now, 30, "s@w.example", "5.1.1")
    assert not state.add("new@remote.example", now, 30, "s@w.example", "5.1.1")
    assert state.add("forever@remote.example", now, 0, "s@w.example", "5.1.1")
    # Naive timestamp as written by the old script.
    state.recipients["old@remote.example"] = type(state.recipients["new@remote.example"])(
        added_at="2020-01-01T00:00:00", expires_at=(datetime.now() - timedelta(days=1)).isoformat())
    assert state.expire(now) == ["old@remote.example"]
    assert state.expire(now + timedelta(days=31)) == ["new@remote.example"]
    assert set(state.recipients) == {"forever@remote.example"}


def test_remove_matching(tmp_path):
    state = State(str(tmp_path / "s.json"))
    now = datetime.now().astimezone()
    state.add("a@keep.example", now, 30, "", "")
    state.add("b@drop.example", now, 30, "", "")
    assert state.remove_matching(AddressMatcher(["drop.example"])) == ["b@drop.example"]
    assert list(state.recipients) == ["a@keep.example"]


def test_docker_timestamps():
    assert docker_ts_to_since("2026-12-11T13:33:00.123456789Z") == "1796995980.123456789"
    assert docker_ts_to_since("2026-12-11T13:33:00.5Z") == "1796995980.500000000"
    assert docker_ts_to_since("2026-12-11T13:33:00Z") == "1796995980.000000000"
    assert docker_ts_to_since("2026-12-11T10:33:00.1-03:00") == "1796995980.100000000"
    assert docker_ts_to_since("garbage") is None
    assert since_minus("1796995980.123456789", 60) == "1796995920.123456789"
