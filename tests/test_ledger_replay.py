"""任务 44：replay 复现上一批组集合（与 parity 一致率口径相同）。"""

from __future__ import annotations

from fault_triage.ledger import (
    replay_compare,
    replay_entries,
    replay_group_fps,
    write_batch_state,
)
from fault_triage.models import GroupState, RootCauseGroup


def _group(index: int) -> RootCauseGroup:
    return RootCauseGroup(
        group_id=f"G{index:03d}", interface_code="IF-A", error_code="E1",
        group_fp=f"fp-{index}", state=GroupState.CONFIRMED,
        window_start="S", window_end="E", idempotency_key=f"key-{index}",
    )


def test_replay_reproduces_previous_group_set(tmp_path):
    original = [_group(i) for i in range(1, 4)]
    state_path = write_batch_state(tmp_path / "batch_state.json", original, batch_id="B-1")

    replayed = replay_entries(state_path)

    assert [row["group_id"] for row in replayed] == [g.group_id for g in original]
    assert replay_group_fps(state_path) == [g.group_fp for g in original]


def test_replay_compare_rate_and_diff(tmp_path):
    original = [_group(i) for i in range(1, 4)]
    state_path = write_batch_state(tmp_path / "batch_state.json", original, batch_id="B-1")

    same = replay_compare(state_path, original)
    assert same["rate"] == 1.0
    assert same["diff"] == {"missing": [], "extra": []}

    changed = [_group(1), _group(2), _group(99)]
    diff = replay_compare(state_path, changed)
    assert diff["rate"] < 1.0
    assert diff["diff"]["missing"] == ["fp-3"]
    assert diff["diff"]["extra"] == ["fp-99"]


def test_replay_from_group_objects_and_empty():
    groups = [_group(i) for i in range(1, 3)]
    assert replay_group_fps(groups) == ["fp-1", "fp-2"]
    assert replay_compare([], [])["rate"] == 1.0
