from datetime import date
from pathlib import Path

import numpy as np
import pytest
from netCDF4 import Dataset

from mergecptec.grib import PrecipGrid
from mergecptec.store import (
    GridMismatchError,
    append_daily,
    combine,
    dates_in_file,
    describe_file,
    read_info,
    validate_nc,
    write_daily,
)


def make_grid(value: float, masked: bool = True) -> PrecipGrid:
    lat = np.array([-1.0, 0.0, 1.0], dtype="float64")
    lon = np.array([10.0, 11.0, 12.0], dtype="float64")
    data = np.full((3, 3), value, dtype="float32")
    mask = np.zeros((3, 3), dtype=bool)
    if masked:
        mask[0, 0] = True
    return PrecipGrid(
        data=np.ma.masked_array(data, mask=mask, fill_value=np.nan),
        lat=lat,
        lon=lon,
        attrs={"grib_element": "PREC", "grib_unit": "[kg/(m^2)]"},
        band=1,
    )


def extra_attrs() -> dict[str, str]:
    return {"clip_type": "none", "source_url": "https://example.invalid/x.grib2"}


def test_write_read_and_validate(tmp_path: Path):
    path = tmp_path / "dia.nc"
    write_daily(path, date(2026, 12, 1), make_grid(5.0), extra_attrs())
    info = validate_nc(path)
    assert info.n_times == 1
    assert info.lat.tolist() == [-1.0, 0.0, 1.0]
    assert info.lon.tolist() == [10.0, 11.0, 12.0]

    with Dataset(path) as ds:
        assert ds.variables["prec"].units == "mm"
        assert ds.variables["prec"].shape == (1, 3, 3)
        data = ds.variables["prec"][0]
        assert np.ma.isMaskedArray(data)
        assert bool(np.ma.getmaskarray(data)[0, 0])
        assert float(data[1, 1]) == 5.0
        assert ds.variables["crs"].grid_mapping_name == "latitude_longitude"
        assert ds.getncattr("clip_type") == "none"
        assert ds.getncattr("source_url").endswith("x.grib2")


def test_combine_sorts_and_preserves_values(tmp_path: Path):
    paths = []
    for day, value in (
        (date(2026, 12, 1), 1.0),
        (date(2026, 11, 30), 2.0),
        (date(2026, 12, 2), 3.0),
    ):
        path = tmp_path / f"{day.isoformat()}.nc"
        write_daily(path, day, make_grid(value), extra_attrs())
        paths.append(path)

    output = tmp_path / "combinado.nc"
    combine([paths[0], paths[1], paths[2]], output, extra_attrs())
    info = validate_nc(output)
    assert [d.isoformat() for d in info.dates] == [
        "2026-11-30",
        "2026-12-01",
        "2026-12-02",
    ]
    with Dataset(output) as ds:
        assert float(ds.variables["prec"][0, 1, 1]) == 2.0
        assert float(ds.variables["prec"][1, 1, 1]) == 1.0
        assert float(ds.variables["prec"][2, 1, 1]) == 3.0


def test_append_in_order_duplicate_and_backfill(tmp_path: Path):
    base = tmp_path / "base.nc"
    day1 = tmp_path / "d1.nc"
    day2 = tmp_path / "d2.nc"
    day0 = tmp_path / "d0.nc"
    write_daily(day1, date(2026, 12, 1), make_grid(1.0), extra_attrs())
    write_daily(day2, date(2026, 12, 2), make_grid(2.0), extra_attrs())
    write_daily(day0, date(2026, 11, 30), make_grid(0.0), extra_attrs())

    assert append_daily(base, day1, extra_attrs()) == 1
    assert append_daily(base, day2, extra_attrs()) == 1
    assert append_daily(base, day2, extra_attrs()) == 0
    assert append_daily(base, day0, extra_attrs()) == 1

    info = validate_nc(base)
    assert [d.isoformat() for d in info.dates] == [
        "2026-11-30",
        "2026-12-01",
        "2026-12-02",
    ]
    with Dataset(base) as ds:
        values = [float(ds.variables["prec"][i, 1, 1]) for i in range(3)]
    assert values == [0.0, 1.0, 2.0]
    assert "3 dia" in describe_file(base)


def test_append_reset_and_grid_mismatch(tmp_path: Path):
    base = tmp_path / "base.nc"
    day1 = tmp_path / "d1.nc"
    day2 = tmp_path / "d2.nc"
    write_daily(day1, date(2026, 12, 1), make_grid(1.0), extra_attrs())
    write_daily(day2, date(2026, 12, 2), make_grid(2.0), extra_attrs())
    append_daily(base, day1, extra_attrs())
    assert append_daily(base, day2, extra_attrs(), reset=True) == 1
    assert dates_in_file(base) == [date(2026, 12, 2)]

    other = PrecipGrid(
        data=np.ma.masked_array(np.ones((2, 3), dtype="float32")),
        lat=np.array([0.0, 1.0]),
        lon=np.array([10.0, 11.0, 12.0]),
        attrs={},
        band=1,
    )
    bad = tmp_path / "bad.nc"
    write_daily(bad, date(2026, 12, 3), other, extra_attrs())
    with pytest.raises(GridMismatchError):
        append_daily(base, bad, extra_attrs())


def test_read_info_missing_variable(tmp_path: Path):
    path = tmp_path / "vazio.nc"
    with Dataset(path, "w") as ds:
        ds.createDimension("time", None)
    with pytest.raises(Exception):
        read_info(path)
