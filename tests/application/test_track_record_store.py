from application.track_record_store import TrackRecordStore, verify_append_only


def test_read_missing_file_is_empty(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert TrackRecordStore(str(tmp_path)).read("monthly") == []


def test_append_new_is_idempotent_by_key(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = TrackRecordStore(str(tmp_path / "tr"))
    rows = [{"key": "a", "v": 1}, {"key": "b", "v": 2}]
    assert store.append_new("monthly", rows) == 2
    assert store.append_new("monthly", rows + [{"key": "c", "v": 3}]) == 1
    assert [r["key"] for r in store.read("monthly")] == ["a", "b", "c"]


def test_first_value_wins(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = TrackRecordStore(str(tmp_path))
    store.append_new("monthly", [{"key": "a", "v": 1}])
    store.append_new("monthly", [{"key": "a", "v": 99}])
    assert store.read("monthly") == [{"key": "a", "v": 1}]


def test_verify_append_only() -> None:
    assert verify_append_only("", "x\n")
    assert verify_append_only("a\n", "a\nb\n")
    assert not verify_append_only("a\nb\n", "a\nB\n")
    assert not verify_append_only("a\nb\n", "a\n")
