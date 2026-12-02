from datetime import date
from pathlib import Path

import pytest

from mergecptec.cli import main
from mergecptec.geo import lonlatbox_clip, polygon_clip
from mergecptec.pipeline import (
    RunOptions,
    RunResult,
    exit_code_for,
    resolve_output_path,
)


def test_dry_run_bbox_returns_zero(tmp_path: Path, capsys):
    code = main(
        [
            "--start",
            "2026-11-01",
            "--end",
            "2026-11-03",
            "--lonlatbox",
            "-60",
            "-45",
            "-20",
            "-5",
            "--output-dir",
            str(tmp_path),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "Plano de execução" in out
    assert "2026-11-01" in out
    assert "MERGE_CPTEC_20261101_20261103_bbox.nc" in out
    assert "MERGE_CPTEC_20261101.grib2" in out


def test_dry_run_comma_lonlatbox(tmp_path: Path):
    code = main(
        [
            "--date",
            "2026-12-01",
            "--lonlatbox",
            "-60,-45,-20,-5",
            "--output-dir",
            str(tmp_path),
            "--dry-run",
        ]
    )
    assert code == 0


def test_invalid_date_exits_2(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        main(["--date", "2026-13-01", "--output-dir", str(tmp_path)])
    assert exc.value.code == 2


def test_date_and_range_conflict_exits_2(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--date",
                "2026-12-01",
                "--start",
                "2026-11-01",
                "--end",
                "2026-11-02",
                "--output-dir",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 2


def test_invalid_lonlatbox_exits_2(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--date",
                "2026-12-01",
                "--lonlatbox",
                "-60",
                "-45",
                "-20",
                "--output-dir",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 2


def test_both_clips_exits_2(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--date",
                "2026-12-01",
                "--lonlatbox",
                "-60",
                "-45",
                "-20",
                "-5",
                "--polygon",
                "POLYGON ((0 0, 1 0, 1 1, 0 0))",
                "--output-dir",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 2


def test_output_names_with_clip_and_suffix(tmp_path: Path):
    days = [date(2026, 12, 1)]
    opts = RunOptions(dates=days, output_dir=tmp_path)
    assert resolve_output_path(opts).name == "MERGE_CPTEC_20261201.nc"

    opts.clip = lonlatbox_clip(-60, -45, -20, -5)
    assert resolve_output_path(opts).name == "MERGE_CPTEC_20261201_bbox.nc"

    opts.suffix = "cerrado"
    assert resolve_output_path(opts).name == (
        "MERGE_CPTEC_20261201_bbox_cerrado.nc"
    )

    opts.dates = [date(2026, 11, 29), date(2026, 12, 1)]
    assert resolve_output_path(opts).name == (
        "MERGE_CPTEC_20261129_20261201_bbox_cerrado.nc"
    )

    opts.append = True
    assert resolve_output_path(opts).name == (
        "MERGE_CPTEC_BASE_bbox_cerrado.nc"
    )


def test_output_explicit_path_gets_nc_suffix(tmp_path: Path):
    opts = RunOptions(dates=[date(2026, 12, 1)], output=tmp_path / "minha_base")
    assert resolve_output_path(opts).name == "minha_base.nc"


def test_polygon_clip_metadata():
    clip = polygon_clip("POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))")
    attrs = clip.as_attrs()
    assert attrs["clip_type"] == "polygon"
    assert attrs["clip_all_touched"] == "true"
    assert "POLYGON" in attrs["clip_wkt"]


def test_exit_code_missing_ignored():
    result = RunResult(
        failed=[{"date": "2026-12-31", "kind": "missing", "message": "404"}]
    )
    assert exit_code_for(result, ignore_missing=False) == 1
    assert exit_code_for(result, ignore_missing=True) == 0


def test_exit_code_hard_failure_wins():
    result = RunResult(
        failed=[{"date": "2026-12-31", "kind": "error", "message": "boom"}]
    )
    assert exit_code_for(result, ignore_missing=True) == 1


def test_exit_code_dry_run():
    result = RunResult(dry_run=True)
    assert exit_code_for(result, ignore_missing=False) == 0
