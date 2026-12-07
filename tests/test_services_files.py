"""Tests for local archive export file management helpers."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from zoneinfo import ZoneInfo

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.ufanet_intercom.services import (
    _archive_days,
    _async_resolve_time_zone,
    _archive_export_location,
    _call_event_datetime,
    _camera_export_prefix,
    _cleanup_export_files_sync,
    _delete_export_file_sync,
    _export_item,
    _file_size_if_exists_sync,
    _find_existing_call_export_sync,
    _list_export_files_sync,
    _required_file_size_sync,
    _seconds_hms,
    _temporary_link_token,
    _unlink_if_exists_sync,
    _validated_export_path,
)


def _write(path: Path, size: int, *, mtime: float | None = None) -> Path:
    path.write_bytes(b"x" * size)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_camera_prefix_sanitizes_filename_characters() -> None:
    assert _camera_export_prefix("CAM/1:2") == "ufanet_CAM_1_2_"


def test_archive_export_location_prefers_local_and_requires_media(
    tmp_path: Path,
) -> None:
    hass = MagicMock()
    hass.config.media_dirs = {}
    with pytest.raises(ServiceValidationError, match="no media directory"):
        _archive_export_location(hass)

    hass.config.media_dirs = {"other": str(tmp_path / "other")}
    key, path = _archive_export_location(hass)
    assert key == "other"
    assert path == tmp_path / "other" / "ufanet_intercom"
    assert path.is_dir()

    hass.config.media_dirs = {
        "other": str(tmp_path / "other2"),
        "local": str(tmp_path / "local"),
    }
    key, path = _archive_export_location(hass)
    assert key == "local"
    assert path == tmp_path / "local" / "ufanet_intercom"


@pytest.mark.parametrize(
    "filename",
    [
        "",
        "../ufanet_CAM_file.mp4",
        "sub/ufanet_CAM_file.mp4",
        "ufanet_OTHER_file.mp4",
        "ufanet_CAM_file.txt",
    ],
)
def test_validated_export_path_rejects_unowned_or_unsafe_names(
    tmp_path: Path,
    filename: str,
) -> None:
    with pytest.raises(ServiceValidationError):
        _validated_export_path(tmp_path, "ufanet_CAM_", filename)


def test_validated_export_path_accepts_owned_basename(tmp_path: Path) -> None:
    filename = "ufanet_CAM_2026-08-28_10-20-30_60s.mp4"
    assert (
        _validated_export_path(tmp_path, "ufanet_CAM_", filename) == tmp_path / filename
    )


def test_export_item_parses_manual_and_call_names(tmp_path: Path) -> None:
    manual = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-20-30_60s.mp4",
        10,
    )
    call = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-20-30_60s_call_012345abcdef.mp4",
        20,
    )

    manual_item = _export_item(manual, "local")
    call_item = _export_item(call, "local")

    assert manual_item["duration_seconds"] == 60
    assert manual_item["recorded_local"] == "2026-08-28 10:20:30"
    assert manual_item["source"] == "manual"
    assert manual_item["event_ref"] is None
    assert call_item["source"] == "call"
    assert call_item["event_ref"] == "012345abcdef"
    assert call_item["media_content_id"].endswith(call.name)


def test_list_exports_filters_camera_hidden_and_non_mp4_and_sorts(
    tmp_path: Path,
) -> None:
    now = time.time()
    old = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-00-00_60s.mp4",
        10,
        mtime=now - 10,
    )
    new = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-01-00_60s.mp4",
        20,
        mtime=now,
    )
    _write(tmp_path / "ufanet_OTHER_2026-08-28_10-02-00_60s.mp4", 30)
    _write(tmp_path / ".ufanet_CAM_partial.mp4", 40)
    _write(tmp_path / "ufanet_CAM_notes.txt", 50)

    items = _list_export_files_sync(tmp_path, "ufanet_CAM_", "local")

    assert [item["filename"] for item in items] == [new.name, old.name]


def test_delete_export_file_is_scoped_and_reports_missing(tmp_path: Path) -> None:
    filename = "ufanet_CAM_2026-08-28_10-00-00_60s.mp4"
    _write(tmp_path / filename, 10)

    assert _delete_export_file_sync(tmp_path, "ufanet_CAM_", filename) is True
    assert not (tmp_path / filename).exists()
    assert _delete_export_file_sync(tmp_path, "ufanet_CAM_", filename) is False


def test_existing_call_export_and_file_helpers_are_race_safe(tmp_path: Path) -> None:
    event_ref = "012345abcdef"
    path = _write(
        tmp_path / f"ufanet_CAM_2026-08-28_10-00-00_60s_call_{event_ref}.mp4",
        12,
    )

    assert _find_existing_call_export_sync(
        tmp_path,
        "ufanet_CAM_",
        event_ref,
    ) == (path, 12)
    assert _file_size_if_exists_sync(path) == 12
    assert _required_file_size_sync(path) == 12
    assert _unlink_if_exists_sync(path) is True
    assert _unlink_if_exists_sync(path) is False
    assert _file_size_if_exists_sync(path) is None


def test_cleanup_age_retention_deletes_old_files_but_keeps_named_file(
    tmp_path: Path,
) -> None:
    now = time.time()
    old = _write(
        tmp_path / "ufanet_CAM_2026-08-01_10-00-00_60s.mp4",
        10,
        mtime=now - 10 * 86400,
    )
    keep = _write(
        tmp_path / "ufanet_CAM_2026-08-01_11-00-00_60s.mp4",
        20,
        mtime=now - 10 * 86400,
    )
    fresh = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-00-00_60s.mp4",
        30,
        mtime=now,
    )

    result = _cleanup_export_files_sync(
        tmp_path,
        "ufanet_CAM_",
        retention_days=5,
        max_total_bytes=0,
        keep_filename=keep.name,
    )

    assert old.name in result["deleted_files"]
    assert keep.exists()
    assert fresh.exists()
    assert result["remaining_count"] == 2
    assert result["remaining_bytes"] == 50
    assert result["limit_satisfied"] is True


def test_cleanup_size_cap_removes_oldest_and_can_protect_new_file(
    tmp_path: Path,
) -> None:
    now = time.time()
    first = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-00-00_60s.mp4",
        40,
        mtime=now - 30,
    )
    second = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-01-00_60s.mp4",
        40,
        mtime=now - 20,
    )
    keep = _write(
        tmp_path / "ufanet_CAM_2026-08-28_10-02-00_60s.mp4",
        40,
        mtime=now - 10,
    )

    result = _cleanup_export_files_sync(
        tmp_path,
        "ufanet_CAM_",
        retention_days=0,
        max_total_bytes=80,
        keep_filename=keep.name,
    )

    assert not first.exists()
    assert second.exists()
    assert keep.exists()
    assert result["deleted_count"] == 1
    assert result["remaining_bytes"] == 80
    assert result["limit_satisfied"] is True


def test_cleanup_missing_directory_is_noop(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    assert _cleanup_export_files_sync(
        missing,
        "ufanet_CAM_",
        retention_days=30,
        max_total_bytes=100,
        keep_filename=None,
    ) == {
        "deleted_count": 0,
        "deleted_bytes": 0,
        "deleted_files": [],
        "remaining_count": 0,
        "remaining_bytes": 0,
        "limit_satisfied": True,
    }


def test_call_datetime_uses_aware_called_at_as_authoritative_instant() -> None:
    parsed = _call_event_datetime({"called_at": "2026-08-28T10:00:00+10:00"})
    assert parsed == datetime(2026, 8, 28, 0, 0, tzinfo=timezone.utc)
    assert _call_event_datetime({"called_at": "bad"}) is None
    assert _call_event_datetime({}) is None


def test_temporary_token_parser_is_strict() -> None:
    assert _temporary_link_token("https://example.test/key?token=abc") == "abc"
    assert _temporary_link_token("https://example.test/key") is None
    assert _temporary_link_token(None) is None


def test_archive_days_merges_small_jitter_and_splits_midnight() -> None:
    start = int(datetime(2026, 8, 27, 23, 59, 50, tzinfo=timezone.utc).timestamp())
    ranges = [
        (start, start + 10),
        (start + 12, start + 20),
    ]

    days = _archive_days(ranges, timezone.utc)

    assert len(days) == 2
    assert days[0]["date"] == "2026-08-27"
    assert days[0]["intervals"][0]["end"] == "24:00:00"
    assert days[1]["date"] == "2026-08-28"
    assert days[1]["total_duration"] == 8
    assert _seconds_hms(86400) == "24:00:00"
    assert _seconds_hms(3661) == "01:01:01"


@pytest.mark.parametrize(("month", "day", "wall_seconds"), [(3, 29, 12 * 3600), (10, 25, 12 * 3600)])
def test_archive_days_matches_local_wall_time_after_offset_change(month, day, wall_seconds):
    zone = ZoneInfo("Europe/Berlin")
    start = int(datetime(2026, month, day, 0, tzinfo=zone).timestamp())
    end = int(datetime(2026, month, day, 13, tzinfo=zone).timestamp())
    intervals = _archive_days([(start, end)], zone)[0]["intervals"]
    assert len(intervals) == 2
    latest = intervals[-1]
    noon = int(datetime(2026, month, day, 12, tzinfo=zone).timestamp())
    assert latest["start_second"] + noon - latest["from"] == wall_seconds
    assert latest["end_second"] == 13 * 3600


@pytest.mark.asyncio
async def test_time_zone_resolution_uses_home_assistant_async_loader(
    monkeypatch,
) -> None:
    loader = AsyncMock(return_value=timezone.utc)
    monkeypatch.setattr(
        "custom_components.ufanet_intercom.services.dt_util.async_get_time_zone",
        loader,
    )

    timezone_name, zone = await _async_resolve_time_zone("UTC")

    loader.assert_awaited_once_with("UTC")
    assert timezone_name == "UTC"
    assert zone is timezone.utc


@pytest.mark.asyncio
async def test_time_zone_resolution_falls_back_to_home_assistant_default(
    monkeypatch,
) -> None:
    loader = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "custom_components.ufanet_intercom.services.dt_util.async_get_time_zone",
        loader,
    )
    expected_zone = dt_util.get_default_time_zone()

    timezone_name, zone = await _async_resolve_time_zone("Invalid/Zone")

    loader.assert_awaited_once_with("Invalid/Zone")
    assert timezone_name == str(getattr(expected_zone, "key", None) or "UTC")
    assert zone is expected_zone


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("invalid", None),
        ("2026-01-01T01:02:03", datetime(2026, 1, 1, 1, 2, 3, tzinfo=timezone.utc)),
    ],
)
def test_call_timestamp_normalization_for_history(value, expected):
    assert _call_event_datetime({"called_at": value}) == expected


def test_invalid_guest_link_host_is_ignored():
    assert _temporary_link_token("https://[/example?token=fixture") is None


async def test_timezone_with_invalid_key_format_falls_back_to_home_assistant():
    _, tz = await _async_resolve_time_zone("/invalid/zone")
    assert tz is dt_util.get_default_time_zone()


def test_export_file_reference_keeps_file_inside_export_directory(tmp_path):
    root = tmp_path / "exports"
    root.mkdir()
    external = tmp_path / "external.mp4"
    external.write_bytes(b"fixture")
    name = "ufanet_CAM_2026-01-01_00-00-00_5s.mp4"
    (root / name).symlink_to(external)
    with pytest.raises(ServiceValidationError, match="Invalid archive export path"):
        _validated_export_path(root, "ufanet_CAM_", name)
    assert external.read_bytes() == b"fixture"


def test_file_cleanup_preserves_current_export_even_above_configured_limit(tmp_path):
    keep = _write(tmp_path / "ufanet_CAM_2026-01-01_00-00-00_5s.mp4", 100, mtime=1)
    newer = _write(tmp_path / "ufanet_CAM_2026-01-01_00-01-00_5s.mp4", 1)
    result = _cleanup_export_files_sync(tmp_path, "ufanet_CAM_", 1, 10, keep.name)
    assert keep.exists()
    assert not newer.exists()
    assert result["deleted_files"] == [newer.name]
    assert result["remaining_bytes"] == 100
    assert not result["limit_satisfied"]


@pytest.mark.parametrize("phase", ["age stat", "age unlink", "size stat", "size unlink", "remaining stat"])
def test_cleanup_handles_file_removed_by_another_job(tmp_path, monkeypatch, phase):
    file = _write(tmp_path / "ufanet_CAM_2026-01-01_00-00-00_5s.mp4", 100, mtime=1)
    restore_stat = Path.stat
    restore_unlink = Path.unlink
    reads = 0

    def stat(path, **kwargs):
        nonlocal reads
        if path == file:
            reads += 1
            if (phase in {"age stat", "size stat"} and reads == 1) or (phase == "remaining stat" and reads == 2):
                restore_unlink(path)
        return restore_stat(path, **kwargs)

    def unlink(path, **kwargs):
        restore_unlink(path, **kwargs)
        if path == file and phase in {"age unlink", "size unlink"}:
            raise FileNotFoundError(path)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "unlink", unlink)
    result = _cleanup_export_files_sync(
        tmp_path, "ufanet_CAM_", int(phase.startswith("age")),
        1 if phase.startswith("size") else 0, None,
    )
    assert result["deleted_count"] == 0
    assert result["remaining_bytes"] == 0
    assert not file.exists()


def test_call_export_search_skips_directory_and_concurrent_deletion(tmp_path, monkeypatch):
    event_ref = "012345abcdef"
    directory = tmp_path / f"ufanet_CAM_2026-01-01_00-00-00_5s_call_{event_ref}.mp4"
    directory.mkdir()
    transient = _write(tmp_path / f"ufanet_CAM_2026-01-01_00-01-00_5s_call_{event_ref}.mp4", 1)
    saved = _write(tmp_path / f"ufanet_CAM_2026-01-01_00-02-00_5s_call_{event_ref}.mp4", 3)
    restore_stat = Path.stat
    reads = 0

    def stat(path, **kwargs):
        nonlocal reads
        if path == transient:
            reads += 1
            if reads == 1:
                path.unlink()
        return restore_stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert _find_existing_call_export_sync(tmp_path, "ufanet_CAM_", event_ref) == (saved, 3)


def test_archive_ranges_merge_jitter_only_inside_same_clock_offset():
    stamp = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    spans = [(stamp + 10, stamp + 20), (stamp + 21, stamp + 30)]
    interval, = _archive_days(spans, timezone.utc)[0]["intervals"]
    assert interval["duration"] == 20
    assert interval["start_second"] == 10
    assert interval["end_second"] == 30


def test_archive_list_and_metadata_handle_missing_or_nonstandard_exports(tmp_path):
    assert _list_export_files_sync(tmp_path / "not-created", "ufanet_CAM_", "local") == []
    legacy = _write(tmp_path / "legacy.mp4", 2)
    result = _export_item(legacy, "local")
    assert result["recorded_local"] is None
    assert result["duration_seconds"] is None
    assert result["size_bytes"] == 2
