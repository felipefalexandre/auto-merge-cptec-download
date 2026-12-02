"""Leitura do GRIB2 do MERGE com rasterio/GDAL."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from .geo import ClipSpec, clip_raster, coords_from_transform, orient_ascending

LOGGER = logging.getLogger(__name__)

PRECIP_ELEMENTS = {"PREC", "PRECIP", "PRATE", "APCP", "TP", "PCP"}


class GribError(RuntimeError):
    """Erro ao ler ou interpretar o GRIB2."""


@dataclass
class PrecipGrid:
    """Grade diária de precipitação já recortada e orientada."""

    data: np.ma.MaskedArray
    lat: np.ndarray
    lon: np.ndarray
    attrs: dict[str, str]
    band: int

    @property
    def shape(self) -> tuple[int, int]:
        return self.data.shape

    @property
    def n_valid(self) -> int:
        return int(self.data.count())


def find_precip_band(src: rasterio.io.DatasetReader) -> int:
    """Localiza a banda de precipitação (PREC) entre as mensagens GRIB2.

    Os arquivos MERGE têm normalmente duas mensagens: precipitação (PREC) e
    número de estações (NEST). A seleção é feita pelos metadados GRIB, não
    pela posição, para tolerar mudanças de ordem.
    """
    best_band: int | None = None
    best_score = -1
    descriptions: list[str] = []

    for band in range(1, src.count + 1):
        tags = src.tags(band)
        element = str(tags.get("GRIB_ELEMENT", "")).upper()
        comment = str(tags.get("GRIB_COMMENT", ""))
        unit = str(tags.get("GRIB_UNIT", ""))
        descriptions.append(f"{band}: {element} {comment} {unit}".strip())

        score = -1
        if element in PRECIP_ELEMENTS:
            score = 100
        elif "precipitation" in comment.lower():
            score = 80
        elif "precip" in element.lower():
            score = 60
        elif "kg/(m^2)" in unit.lower() or "kg m" in unit.lower():
            score = 40

        if score > best_score:
            best_score = score
            best_band = band

    if best_band is None or best_score < 0:
        raise GribError(
            "Nenhuma banda de precipitação encontrada no GRIB2. "
            f"Bandas disponíveis: {'; '.join(descriptions)}"
        )

    LOGGER.debug(
        "Banda de precipitação selecionada: %s (%s)",
        best_band,
        descriptions[best_band - 1],
    )
    return best_band


def _string_attrs(tags: dict[str, Any]) -> dict[str, str]:
    """Normaliza metadados GRIB para atributos NetCDF (somente strings)."""
    wanted = (
        "GRIB_ELEMENT",
        "GRIB_COMMENT",
        "GRIB_UNIT",
        "GRIB_SHORT_NAME",
        "GRIB_REF_TIME",
        "GRIB_VALID_TIME",
        "GRIB_FORECAST_SECONDS",
        "GRIB_DISCIPLINE",
        "GRIB_IDS",
    )
    attrs: dict[str, str] = {}
    for key in wanted:
        if key in tags and str(tags[key]).strip():
            attrs[key.lower()] = str(tags[key]).strip()
    return attrs


def read_precip(grib_path: Path, clip: ClipSpec | None = None) -> PrecipGrid:
    """Lê a precipitação diária do GRIB2 e aplica o recorte, se houver.

    O recorte é feito antes de qualquer escrita, diretamente na janela do
    GRIB, economizando memória e disco.
    """
    grib_path = Path(grib_path)
    try:
        with rasterio.open(grib_path) as src:
            band = find_precip_band(src)
            tags = src.tags(band)

            if clip is None:
                raw = src.read(band, masked=True)
                transform = src.transform
            else:
                raw, transform = clip_raster(src, clip, band)

            filled = np.asarray(np.ma.filled(raw, np.nan), dtype="float32")
            mask = np.ma.getmaskarray(raw)
            if mask.shape != filled.shape:
                mask = np.zeros(filled.shape, dtype=bool)
            arr = np.ma.masked_array(
                filled,
                mask=mask | ~np.isfinite(filled),
                fill_value=np.nan,
            )

            height, width = arr.shape
            lon, lat = coords_from_transform(transform, height, width)
            arr, lat, lon = orient_ascending(arr, lat, lon)

            if arr.count() == 0:
                raise GribError(
                    f"Todas as células ficaram mascaradas em {grib_path.name}."
                )

            attrs = _string_attrs(tags)
            attrs.update(
                {
                    "source_band": str(band),
                    "source_grid": f"{width}x{height}",
                    "source_transform": " ".join(f"{v:.10g}" for v in transform[:6]),
                    "source_bounds": (
                        f"{transform.c:g},{transform.f + transform.e * height:g},"
                        f"{transform.c + transform.a * width:g},{transform.f:g}"
                    ),
                    "source_dtype": str(src.dtypes[band - 1]),
                    "source_crs": src.crs.to_string() if src.crs else "",
                    "source_resolution": (
                        f"{abs(transform.a):g},{abs(transform.e):g}"
                    ),
                    "source_nodata": (
                        str(src.nodata) if src.nodata is not None else ""
                    ),
                }
            )
            # Remove chaves vazias para não gravar atributos inúteis.
            attrs = {key: value for key, value in attrs.items() if value}

            valid_min = float(arr.min())
            valid_max = float(arr.max())
            LOGGER.debug(
                "Precipitação lida: shape=%s válidos=%d min=%.2f max=%.2f",
                arr.shape,
                arr.count(),
                valid_min,
                valid_max,
            )
            if valid_min < 0:
                LOGGER.warning(
                    "Foram encontrados valores negativos de precipitação em %s "
                    "(mínimo %.3f). Os valores foram mantidos.",
                    grib_path.name,
                    valid_min,
                )

            return PrecipGrid(data=arr, lat=lat, lon=lon, attrs=attrs, band=band)
    except GribError:
        raise
    except Exception as exc:
        raise GribError(
            f"Falha ao ler o GRIB2 {grib_path}: {exc}"
        ) from exc
