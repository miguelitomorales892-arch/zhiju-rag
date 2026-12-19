"""日备份发布、保留边界及失败时对已有副本的保护。"""

from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pytest

from zhiju.cli.backup import MARKER, _publish


def _stage(path: Path, payload: str) -> None:
    with ZipFile(path, "x") as archive:
        archive.comment = MARKER
        archive.writestr("database.dump", payload)


def test_rotation_keeps_seven_successful_dates_and_manual_files(tmp_path: Path) -> None:
    manual = tmp_path / "zhiju-2026-01-02.zip"
    with ZipFile(manual, "x") as archive:
        archive.writestr("manual.txt", "保留")
    staged = tmp_path / "new.zip"
    for day in (1, 3, 5, 6, 7, 8, 9, 10, 10):
        _stage(staged, str(day))
        _publish(staged, tmp_path / f"zhiju-2026-01-{day:02d}.zip")

    assert not (tmp_path / "zhiju-2026-01-01.zip").exists()
    assert (tmp_path / "zhiju-2026-01-03.zip").exists()
    assert len(list(tmp_path.glob("*.zip"))) == 8
    _stage(staged, "不能覆盖手工归档")
    with pytest.raises(FileExistsError):
        _publish(staged, manual)
    with ZipFile(manual) as archive:
        assert archive.read("manual.txt").decode() == "保留"


def test_incomplete_archive_cannot_replace_previous_backup(tmp_path: Path) -> None:
    previous = tmp_path / "zhiju-2026-01-01.zip"
    _stage(previous, "original")
    staged = tmp_path / "new.zip"
    staged.write_bytes(b"truncated")
    with pytest.raises(BadZipFile):
        _publish(staged, previous)
    with ZipFile(previous) as archive:
        assert archive.read("database.dump") == b"original"
