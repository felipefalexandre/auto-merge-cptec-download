"""Escrita, concatenação e append de arquivos NetCDF diários do MERGE."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence

import numpy as np
from netCDF4 import Dataset

from .dates import (
    CF_TIME_UNITS,
    cf_time_to_date,
    date_to_cf_time,
    date_to_iso,
)
from .grib import PrecipGrid

LOGGER = logging.getLogger(__name__)

FILL_VALUE = np.float32(-9999.0)
PREC_VAR = "prec"
MERGE_CRS_WKT = (
    'GEOGCS["MERGE sphere",DATUM["unknown",'
    'SPHEROID["Sphere",6371229,0]],PRIMEM["Greenwich",0],'
    'UNIT["degree",0.0174532925199433]]'
)


class StoreError(RuntimeError):
    """Erro ao gravar/concatenar NetCDF."""


class GridMismatchError(StoreError):
    """Arquivos com grades diferentes não podem ser concatenados."""


@dataclass
class NcInfo:
    """Metadados e eixos de um NetCDF MERGE."""

    path: Path
    lat: np.ndarray
    lon: np.ndarray
    times: np.ndarray
    attrs: dict[str, str]

    @property
    def n_times(self) -> int:
        return int(self.times.size)

    @property
    def dates(self) -> list[date]:
        return [cf_time_to_date(value) for value in self.times]


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _history_line(message: str) -> str:
    return f"{_now_utc()}: auto-merge-cptec-download: {message}"


def _temp_path(path: Path) -> Path:
    return path.with_name(f"{path.stem}.tmp{path.suffix or '.nc'}")


def _remove_if_exists(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:  # pragma: no cover - depende do sistema
        LOGGER.warning("Não foi possível remover %s: %s", path, exc)


def _clean_attrs(attrs: dict[str, object] | None) -> dict[str, str]:
    clean: dict[str, str] = {}
    if not attrs:
        return clean
    for key, value in attrs.items():
        if value is None:
            continue
        text = str(value)
        if text:
            clean[str(key)] = text
    return clean


def _default_attrs(
    lat: np.ndarray, lon: np.ndarray, extra: dict[str, object] | None
) -> dict[str, str]:
    attrs = {
        "Conventions": "CF-1.8",
        "title": "MERGE/CPTEC - Precipitação diária acumulada",
        "summary": (
            "Precipitação diária (24 h) do produto MERGE do CPTEC/INPE, "
            "combinando observações de superfície e estimativas GPM-IMERG. "
            "Convertida de GRIB2 para NetCDF."
        ),
        "source": "MERGE/CPTEC/INPE (GPM-IMERG)",
        "institution": "INPE/CPTEC - Instituto Nacional de Pesquisas Espaciais",
        "references": (
            "https://data.inpe.br/dados/merge/ ; "
            "Rozante et al. (2010) Wea. Forecasting 25, 885-894, "
            "doi:10.1175/2010WAF2222325.1 ; "
            "Rozante et al. (2024) Remote Sens. 16, 4722, "
            "doi:10.3390/rs16244722"
        ),
        "product": "MERGE_GPM_DAILY",
        "processing_level": "L4",
        "spatial_resolution": "0.1 degree",
        "units": "mm",
        "license": (
            "Dados: INPE/CPTEC (consulte os termos em "
            "https://data.inpe.br/dados/merge/). Script: MIT."
        ),
        "geospatial_lat_min": f"{float(lat.min()):.6f}",
        "geospatial_lat_max": f"{float(lat.max()):.6f}",
        "geospatial_lon_min": f"{float(lon.min()):.6f}",
        "geospatial_lon_max": f"{float(lon.max()):.6f}",
        "geospatial_lat_resolution": (
            f"{float(np.median(np.abs(np.diff(lat)))):.6f}"
            if lat.size > 1
            else "0"
        ),
        "geospatial_lon_resolution": (
            f"{float(np.median(np.abs(np.diff(lon)))):.6f}"
            if lon.size > 1
            else "0"
        ),
        "date_created": _now_utc(),
    }
    attrs.update(_clean_attrs(extra))
    return attrs


def _create_dataset(path: Path, lat: np.ndarray, lon: np.ndarray, attrs: dict[str, str]) -> Dataset:
    """Cria a estrutura CF de um arquivo MERGE (time ilimitado)."""
    ds = Dataset(str(path), "w", format="NETCDF4")
    ds.createDimension("time", None)
    ds.createDimension("lat", int(lat.size))
    ds.createDimension("lon", int(lon.size))

    time_var = ds.createVariable("time", "f8", ("time",))
    time_var.units = CF_TIME_UNITS
    time_var.calendar = "standard"
    time_var.standard_name = "time"
    time_var.long_name = "time"
    time_var.axis = "T"

    lat_var = ds.createVariable("lat", "f8", ("lat",))
    lat_var.units = "degrees_north"
    lat_var.standard_name = "latitude"
    lat_var.long_name = "latitude"
    lat_var.axis = "Y"
    lat_var[:] = lat

    lon_var = ds.createVariable("lon", "f8", ("lon",))
    lon_var.units = "degrees_east"
    lon_var.standard_name = "longitude"
    lon_var.long_name = "longitude"
    lon_var.axis = "X"
    lon_var[:] = lon

    crs = ds.createVariable("crs", "i4", ())
    crs.grid_mapping_name = "latitude_longitude"
    crs.longitude_of_prime_meridian = 0.0
    crs.semi_major_axis = 6371229.0
    crs.inverse_flattening = 0.0
    crs.crs_wkt = MERGE_CRS_WKT
    crs.long_name = "coordinate reference system"

    chunks = (1, max(1, min(int(lat.size), 256)), max(1, min(int(lon.size), 256)))
    prec = ds.createVariable(
        PREC_VAR,
        "f4",
        ("time", "lat", "lon"),
        zlib=True,
        complevel=4,
        shuffle=True,
        fill_value=FILL_VALUE,
        chunksizes=chunks,
    )
    prec.units = "mm"
    prec.long_name = "Precipitação diária acumulada"
    prec.standard_name = "precipitation_amount"
    prec.comment = (
        "Acumulado de 24 h. 1 kg m-2 equivale a 1 mm. "
        "Células fora do recorte ou sem dado recebem _FillValue."
    )
    prec.cell_methods = "time: sum"
    prec.coordinates = "lat lon"
    prec.grid_mapping = "crs"
    prec.missing_value = FILL_VALUE

    for key, value in attrs.items():
        try:
            ds.setncattr(key, value)
        except Exception as exc:  # pragma: no cover - atributo inválido
            LOGGER.warning("Atributo global ignorado (%s): %s", key, exc)

    history = attrs.get("history", "")
    line = _history_line("arquivo criado a partir de GRIB2 do MERGE")
    ds.history = f"{history}\n{line}".strip()
    return ds


def _write_slice(ds: Dataset, index: int, time_value: float, data: np.ndarray) -> None:
    """Grava uma fatia diária no índice ``index`` do eixo time."""
    arr = np.ma.masked_invalid(np.ma.asarray(data))
    if arr.ndim != 2:
        raise StoreError(f"Esperado array 2D, recebido shape={arr.shape}")
    ds.variables["time"][index] = float(time_value)
    ds.variables[PREC_VAR][index, :, :] = np.ma.filled(arr, FILL_VALUE)


def _set_time_coverage(ds: Dataset, times: Sequence[float]) -> None:
    if not times:
        return
    ordered = sorted(float(t) for t in times)
    ds.time_coverage_start = f"{cf_time_to_date(ordered[0]).isoformat()}T12:00:00Z"
    ds.time_coverage_end = f"{cf_time_to_date(ordered[-1]).isoformat()}T12:00:00Z"


def _read_slice(path: Path, index: int) -> np.ndarray:
    with Dataset(str(path), "r") as ds:
        return np.array(ds.variables[PREC_VAR][index, :, :], copy=True)


def read_info(path: Path) -> NcInfo:
    """Lê eixos, tempos e atributos globais de um NetCDF MERGE."""
    path = Path(path)
    try:
        with Dataset(str(path), "r") as ds:
            for name in ("time", "lat", "lon", PREC_VAR):
                if name not in ds.variables:
                    raise StoreError(f"Variável '{name}' ausente em {path}")
            times = np.array(ds.variables["time"][:], dtype="float64").reshape(-1)
            lat = np.array(ds.variables["lat"][:], dtype="float64")
            lon = np.array(ds.variables["lon"][:], dtype="float64")
            attrs = {
                name: str(ds.getncattr(name))
                for name in ds.ncattrs()
                if name != "history"
            }
            history = str(ds.getncattr("history")) if "history" in ds.ncattrs() else ""
            if history:
                attrs["history"] = history
    except StoreError:
        raise
    except Exception as exc:
        raise StoreError(f"Não foi possível abrir {path}: {exc}") from exc

    if times.size == 0:
        raise StoreError(f"Arquivo sem registros no eixo time: {path}")
    return NcInfo(path=path, lat=lat, lon=lon, times=times, attrs=attrs)


def validate_nc(path: Path) -> NcInfo:
    """Valida dimensões e variáveis mínimas de um NetCDF gerado."""
    info = read_info(path)
    with Dataset(str(path), "r") as ds:
        n_time = len(ds.dimensions["time"])
        if n_time != info.n_times:
            raise StoreError(
                f"time tem {n_time} registros, mas o vetor tem {info.n_times}."
            )
        shape = ds.variables[PREC_VAR].shape
        expected = (info.n_times, info.lat.size, info.lon.size)
        if tuple(shape) != expected:
            raise StoreError(
                f"Shape de prec {shape} diferente do esperado {expected}."
            )
    return info


def _check_same_grid(a: NcInfo, b: NcInfo) -> None:
    if a.lat.shape != b.lat.shape or a.lon.shape != b.lon.shape:
        raise GridMismatchError(
            f"Grades diferentes: {a.path.name} {a.lat.shape}/{a.lon.shape} "
            f"vs {b.path.name} {b.lat.shape}/{b.lon.shape}."
        )
    if not np.allclose(a.lat, b.lat, atol=1e-8, rtol=0):
        raise GridMismatchError(
            f"Latitudes diferentes entre {a.path.name} e {b.path.name}. "
            "Use o mesmo recorte para concatenar."
        )
    if not np.allclose(a.lon, b.lon, atol=1e-8, rtol=0):
        raise GridMismatchError(
            f"Longitudes diferentes entre {a.path.name} e {b.path.name}. "
            "Use o mesmo recorte para concatenar."
        )


def write_daily(
    path: Path,
    day: date,
    grid: PrecipGrid,
    extra_attrs: dict[str, object] | None = None,
) -> Path:
    """Grava um NetCDF diário de forma atômica."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = _temp_path(path)
    _remove_if_exists(temp)

    attrs = _default_attrs(grid.lat, grid.lon, extra_attrs)
    attrs.setdefault("time_coverage_start", f"{date_to_iso(day)}T12:00:00Z")
    attrs.setdefault("time_coverage_end", f"{date_to_iso(day)}T12:00:00Z")
    attrs["merge_date"] = date_to_iso(day)

    ds = None
    try:
        ds = _create_dataset(temp, grid.lat, grid.lon, attrs)
        _write_slice(ds, 0, date_to_cf_time(day), grid.data)
        ds.close()
        ds = None
        validate_nc(temp)
        os.replace(temp, path)
        LOGGER.info(
            "NetCDF diário gravado: %s (%d x %d, %.1f KiB)",
            path.name,
            grid.lat.size,
            grid.lon.size,
            path.stat().st_size / 1024,
        )
        return path
    except Exception:
        if ds is not None:
            try:
                ds.close()
            except Exception:
                pass
        _remove_if_exists(temp)
        raise


def combine(
    files: Sequence[Path],
    output: Path,
    extra_attrs: dict[str, object] | None = None,
) -> Path:
    """Concatena NetCDFs diários em um único arquivo, em ordem de data."""
    files = [Path(item) for item in files]
    if not files:
        raise StoreError("Nenhum arquivo para concatenar.")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = _temp_path(output)
    _remove_if_exists(temp)

    infos = [read_info(item) for item in files]
    infos.sort(key=lambda info: float(info.times[0]))
    base_info = infos[0]
    for info in infos[1:]:
        _check_same_grid(base_info, info)

    attrs = _default_attrs(base_info.lat, base_info.lon, extra_attrs)
    history = base_info.attrs.get("history", "")
    if history:
        attrs["history"] = history
    attrs["merge_concatenated_files"] = str(len(infos))

    ds = None
    try:
        ds = _create_dataset(temp, base_info.lat, base_info.lon, attrs)
        target_index = 0
        all_times: list[float] = []
        seen_dates: set[date] = set()
        for info in infos:
            with Dataset(str(info.path), "r") as source:
                for source_index, time_value in enumerate(info.times):
                    day = cf_time_to_date(float(time_value))
                    if day in seen_dates:
                        LOGGER.warning(
                            "Data duplicada %s em %s; mantendo a primeira ocorrência.",
                            day,
                            info.path.name,
                        )
                        continue
                    seen_dates.add(day)
                    data = np.array(
                        source.variables[PREC_VAR][source_index, :, :], copy=True
                    )
                    _write_slice(ds, target_index, float(time_value), data)
                    all_times.append(float(time_value))
                    target_index += 1
        if target_index == 0:
            raise StoreError("Nenhuma data válida para concatenar.")
        _set_time_coverage(ds, all_times)
        ds.close()
        ds = None
        validate_nc(temp)
        os.replace(temp, output)
        LOGGER.info(
            "NetCDF concatenado: %s (%d dias, %.1f MiB)",
            output.name,
            target_index,
            output.stat().st_size / (1024 * 1024),
        )
        return output
    except Exception:
        if ds is not None:
            try:
                ds.close()
            except Exception:
                pass
        _remove_if_exists(temp)
        raise


def _append_in_place(base: Path, daily: Path, info_base: NcInfo, info_new: NcInfo) -> int:
    """Acrescenta ao final de ``base`` (caso comum do cron)."""
    new_indices = list(range(info_new.n_times))
    start = info_base.n_times
    with Dataset(str(base), "a") as ds:
        all_times = list(info_base.times.astype(float))
        with Dataset(str(daily), "r") as source:
            for offset, source_index in enumerate(new_indices):
                time_value = float(info_new.times[source_index])
                data = np.array(
                    source.variables[PREC_VAR][source_index, :, :], copy=True
                )
                _write_slice(ds, start + offset, time_value, data)
                all_times.append(time_value)
        _set_time_coverage(ds, all_times)
        ds.sync()
    validate_nc(base)
    LOGGER.info(
        "Adicionados %d dia(s) a %s (total: %d).",
        len(new_indices),
        base.name,
        start + len(new_indices),
    )
    return len(new_indices)


def _rewrite_sorted(
    base: Path,
    daily: Path,
    info_base: NcInfo,
    info_new: NcInfo,
    extra_attrs: dict[str, object] | None,
) -> int:
    """Reescreve a base em ordem temporal quando chega uma data antiga."""
    entries: list[tuple[float, Path, int]] = []
    for index, value in enumerate(info_base.times):
        entries.append((float(value), base, index))
    for index, value in enumerate(info_new.times):
        entries.append((float(value), daily, index))
    entries.sort(key=lambda item: item[0])

    temp = _temp_path(base)
    _remove_if_exists(temp)
    attrs = _default_attrs(info_base.lat, info_base.lon, extra_attrs)
    history = info_base.attrs.get("history", "")
    if history:
        attrs["history"] = history
    attrs["merge_reordered"] = "true"

    ds = None
    try:
        ds = _create_dataset(temp, info_base.lat, info_base.lon, attrs)
        all_times: list[float] = []
        for target, (time_value, source_path, source_index) in enumerate(entries):
            data = _read_slice(source_path, source_index)
            _write_slice(ds, target, time_value, data)
            all_times.append(time_value)
        _set_time_coverage(ds, all_times)
        ds.close()
        ds = None
        validate_nc(temp)
        os.replace(temp, base)
    except Exception:
        if ds is not None:
            try:
                ds.close()
            except Exception:
                pass
        _remove_if_exists(temp)
        raise

    LOGGER.info(
        "Base reordenada e atualizada: %s (%d dias).", base.name, len(entries)
    )
    return info_new.n_times


def append_daily(
    base: Path,
    daily: Path,
    extra_attrs: dict[str, object] | None = None,
    *,
    reset: bool = False,
) -> int:
    """Adiciona um NetCDF diário à base, sem duplicar datas.

    Retorna o número de dias efetivamente adicionados (0 se já existia).
    ``reset=True`` recria a base apenas com o arquivo informado.
    """
    base = Path(base)
    daily = Path(daily)
    if reset or not base.exists():
        combine([daily], base, extra_attrs)
        return 1

    info_base = read_info(base)
    info_new = read_info(daily)
    _check_same_grid(info_base, info_new)

    existing_days = set(info_base.dates)
    duplicate = [d for d in info_new.dates if d in existing_days]
    if len(duplicate) == len(info_new.dates):
        LOGGER.info(
            "Data(s) já presente(s) em %s; nada a fazer: %s",
            base.name,
            ", ".join(d.isoformat() for d in duplicate),
        )
        return 0

    # Remove do arquivo diário as datas já existentes (caso de lote).
    if duplicate:
        LOGGER.warning(
            "Datas já existentes serão ignoradas: %s",
            ", ".join(d.isoformat() for d in duplicate),
        )
        # Mantém apenas as fatias novas em um arquivo temporário.
        remaining = [
            idx
            for idx, day in enumerate(info_new.dates)
            if day not in existing_days
        ]
        if not remaining:
            return 0
        temp_new = _temp_path(daily)
        _remove_if_exists(temp_new)
        ds_new = None
        try:
            ds_new = _create_dataset(temp_new, info_new.lat, info_new.lon, info_new.attrs)
            for target, source_index in enumerate(remaining):
                _write_slice(
                    ds_new,
                    target,
                    float(info_new.times[source_index]),
                    _read_slice(daily, source_index),
                )
            _set_time_coverage(
                ds_new, [float(info_new.times[i]) for i in remaining]
            )
            ds_new.close()
            ds_new = None
            validate_nc(temp_new)
            info_new = read_info(temp_new)
            daily = temp_new
        finally:
            if ds_new is not None:
                try:
                    ds_new.close()
                except Exception:
                    pass
            # O temporário é removido no final do append.

    # Caso comum: datas novas são posteriores à última data da base.
    if info_base.n_times == 0 or float(info_new.times.min()) > float(info_base.times.max()):
        added = _append_in_place(base, daily, info_base, info_new)
    else:
        added = _rewrite_sorted(base, daily, info_base, info_new, extra_attrs)

    if daily.name.endswith(".tmp.nc"):
        _remove_if_exists(daily)
    return added


def dates_in_file(path: Path) -> list[date]:
    """Lista as datas presentes em um NetCDF (ordem de armazenamento)."""
    return read_info(path).dates


def describe_file(path: Path) -> str:
    """Resumo legível de um arquivo NetCDF."""
    info = read_info(path)
    dates = info.dates
    return (
        f"{path.name}: {info.n_times} dia(s), {dates[0].isoformat()} a "
        f"{dates[-1].isoformat()}, grade {info.lat.size}x{info.lon.size}, "
        f"{path.stat().st_size / (1024 * 1024):.1f} MiB"
    )
