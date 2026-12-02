"""Recortes geográficos (caixa lon/lat ou polígono) e leitura do GRIB.

Toda geometria de entrada é interpretada como EPSG:4326 (WGS84). O recorte
por polígono usa ``all_touched=True`` no ``rasterio.mask``: qualquer célula
da grade MERGE de 0,1° que seja tocada pelo polígono é mantida. Células fora
do polígono (dentro da caixa envolvente) recebem valor faltante no NetCDF.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.mask import mask as rasterio_mask
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.geometry import (
    GeometryCollection,
    MultiPolygon,
    Polygon,
    box,
    mapping,
    shape,
)
from shapely.ops import unary_union
from shapely.validation import make_valid

try:  # Shapely >= 2
    from shapely import wkt as shapely_wkt
except Exception:  # pragma: no cover - fallback para versões antigas
    shapely_wkt = None


class ClipError(ValueError):
    """Recorte inválido ou sem interseção com a grade."""


@dataclass(frozen=True)
class ClipSpec:
    """Especificação de recorte pronta para ser aplicada a um raster."""

    kind: str  # "bbox" ou "polygon"
    geometry: Polygon | MultiPolygon
    tag: str
    description: str
    all_touched: bool = True
    source: str = ""
    lonlatbox: tuple[float, float, float, float] | None = None

    def as_attrs(self) -> dict[str, str]:
        """Atributos globais que documentam o recorte no NetCDF."""
        attrs = {
            "clip_type": self.kind,
            "clip_tag": self.tag,
            "clip_description": self.description,
            "clip_all_touched": "true" if self.all_touched else "false",
            "clip_wkt": self.geometry.wkt,
        }
        if self.lonlatbox is not None:
            west, east, south, north = self.lonlatbox
            attrs["clip_lonlatbox"] = (
                f"{west:g},{east:g},{south:g},{north:g}"
            )
        return attrs


def _as_polygonal(geom: Any) -> Polygon | MultiPolygon | None:
    """Valida/repara uma geometria e devolve apenas a parte poligonal."""
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        geom = make_valid(geom)
    if isinstance(geom, Polygon):
        return geom if not geom.is_empty else None
    if isinstance(geom, MultiPolygon):
        return geom if not geom.is_empty else None
    if isinstance(geom, GeometryCollection):
        parts: list[Polygon] = []
        for part in geom.geoms:
            poly = _as_polygonal(part)
            if poly is not None:
                parts.append(poly)
        if not parts:
            return None
        merged = unary_union(parts)
        return merged if isinstance(merged, (Polygon, MultiPolygon)) else None
    return None


def _merge_geometries(geoms: Iterable[Any]) -> Polygon | MultiPolygon:
    polygons: list[Polygon | MultiPolygon] = []
    for geom in geoms:
        poly = _as_polygonal(geom)
        if poly is not None:
            polygons.append(poly)
    if not polygons:
        raise ClipError(
            "O arquivo/geometria não contém nenhum polígono válido. "
            "Use Polygon ou MultiPolygon em EPSG:4326."
        )
    merged = unary_union(polygons)
    merged = _as_polygonal(merged)
    if merged is None:
        raise ClipError("Não foi possível obter um polígono válido da entrada.")
    return merged


def _walk_geojson(obj: Any, out: list[Any]) -> None:
    if not isinstance(obj, dict):
        raise ClipError("GeoJSON inválido: o objeto raiz não é um dicionário.")
    kind = str(obj.get("type", "")).lower()
    if kind == "featurecollection":
        for feature in obj.get("features", []):
            _walk_geojson(feature, out)
    elif kind == "feature":
        geometry = obj.get("geometry")
        if geometry:
            _walk_geojson(geometry, out)
    elif kind == "geometrycollection":
        for geometry in obj.get("geometries", []):
            _walk_geojson(geometry, out)
    elif kind in {"polygon", "multipolygon"}:
        out.append(shape(obj))
    elif kind:
        raise ClipError(
            f"Geometria '{kind}' não suportada. Use Polygon ou MultiPolygon."
        )
    else:
        raise ClipError("GeoJSON sem o campo 'type'.")


def _load_geojson(text: str) -> Polygon | MultiPolygon:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ClipError(f"GeoJSON inválido: {exc}") from exc
    geoms: list[Any] = []
    _walk_geojson(data, geoms)
    return _merge_geometries(geoms)


def _load_shapefile(path: Path) -> Polygon | MultiPolygon:
    try:
        import shapefile  # pyshp
    except ImportError as exc:  # pragma: no cover - dependência declarada
        raise ClipError(
            "Para ler Shapefile instale o pacote 'pyshp' "
            "(pip install pyshp)."
        ) from exc

    try:
        reader = shapefile.Reader(str(path))
    except Exception as exc:
        raise ClipError(f"Não foi possível abrir o Shapefile: {exc}") from exc

    geoms: list[Any] = []
    for shp in reader.shapes():
        geo = getattr(shp, "__geo_interface__", None)
        if geo:
            geoms.append(shape(geo))
            continue
        # Fallback para versões antigas do pyshp.
        points = list(shp.points)
        parts = list(shp.parts) + [len(points)]
        rings = [points[parts[i] : parts[i + 1]] for i in range(len(parts) - 1)]
        if rings:
            geoms.append(Polygon(rings[0], rings[1:]))
    if not geoms:
        raise ClipError("O Shapefile não contém polígonos.")
    return _merge_geometries(geoms)


def load_polygon(value: str | Path) -> Polygon | MultiPolygon:
    """Carrega polígono de GeoJSON, Shapefile, WKT (texto ou arquivo)."""
    text = str(value).strip()
    if not text:
        raise ClipError("Polígono vazio.")

    path = Path(text)
    if path.exists() and path.is_file():
        suffix = path.suffix.lower()
        if suffix == ".shp":
            return _load_shapefile(path)
        try:
            content = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            content = path.read_text(encoding="latin-1")
        if suffix in {".geojson", ".json"} or content.lstrip().startswith("{"):
            return _load_geojson(content)
        # Arquivo .wkt ou texto WKT.
        text = content

    if text.lstrip().startswith("{"):
        return _load_geojson(text)

    try:
        if shapely_wkt is not None:
            geom = shapely_wkt.loads(text)
        else:  # pragma: no cover
            from shapely.geometry import shape as _shape
            geom = _shape(json.loads(text))
    except Exception as exc:
        raise ClipError(
            "Não foi possível interpretar o polígono. Informe um GeoJSON "
            "(.geojson/.json), Shapefile (.shp) ou WKT (POLYGON/MULTIPOLYGON)."
        ) from exc
    return _merge_geometries([geom])


def lonlatbox_clip(
    west: float, east: float, south: float, north: float
) -> ClipSpec:
    """Cria um recorte de caixa. Ordem: oeste, leste, sul, norte."""
    values = [float(west), float(east), float(south), float(north)]
    if not all(math.isfinite(v) for v in values):
        raise ClipError("--lonlatbox contém valores não numéricos.")
    if west < -180 or east > 180 or south < -90 or north > 90:
        raise ClipError(
            "Coordenadas fora de EPSG:4326. "
            "Use longitude [-180, 180] e latitude [-90, 90]."
        )
    if west >= east:
        raise ClipError(
            f"Longitude oeste ({west:g}) deve ser menor que a leste ({east:g})."
        )
    if south >= north:
        raise ClipError(
            f"Latitude sul ({south:g}) deve ser menor que a norte ({north:g})."
        )
    geom = box(west, south, east, north)
    return ClipSpec(
        kind="bbox",
        geometry=geom,
        tag="bbox",
        description=(
            f"Caixa lon/lat oeste={west:g}, leste={east:g}, "
            f"sul={south:g}, norte={north:g} "
            "(células com centro dentro da caixa)"
        ),
        all_touched=False,
        source="lonlatbox",
        lonlatbox=(west, east, south, north),
    )


def polygon_clip(value: str | Path) -> ClipSpec:
    """Cria um recorte a partir de um polígono informado pelo usuário."""
    geom = load_polygon(value)
    minx, miny, maxx, maxy = geom.bounds
    if minx < -180.001 or maxx > 180.001 or miny < -90.001 or maxy > 90.001:
        raise ClipError(
            "O polígono está fora de EPSG:4326 (lon [-180, 180], "
            "lat [-90, 90]). Reprojete para WGS84 antes de usar."
        )
    source = str(value)
    return ClipSpec(
        kind="polygon",
        geometry=geom,
        tag="poly",
        description=(
            "Polígono "
            f"({geom.geom_type}, bounds=({minx:g},{miny:g},{maxx:g},{maxy:g}))"
        ),
        all_touched=True,
        source=source,
    )


def load_clip(
    polygon: str | Path | None = None,
    lonlatbox: Sequence[float] | None = None,
) -> ClipSpec | None:
    """Carrega o recorte escolhido, garantindo que apenas um seja usado."""
    if polygon and lonlatbox:
        raise ClipError("Use --polygon OU --lonlatbox, não os dois.")
    if lonlatbox:
        if len(lonlatbox) != 4:
            raise ClipError("--lonlatbox exige exatamente 4 valores.")
        return lonlatbox_clip(*lonlatbox)
    if polygon:
        return polygon_clip(polygon)
    return None


def _transform_to_dataset(
    geom: Polygon | MultiPolygon, dst_crs: CRS | None
) -> dict[str, Any]:
    """Converte EPSG:4326 -> CRS do raster (passa direto se não houver CRS)."""
    geo = mapping(geom)
    if dst_crs is None:
        return geo
    try:
        if dst_crs.to_epsg() == 4326:
            return geo
    except Exception:
        pass
    try:
        return transform_geom("EPSG:4326", dst_crs, geo, precision=-1)
    except Exception:
        # A grade MERGE é geográfica em graus; em caso de CRS exótico,
        # seguimos com as coordenadas originais em vez de falhar.
        return geo


def _clip_bbox(
    src: rasterio.io.DatasetReader,
    clip: ClipSpec,
    indexes: list[int],
) -> tuple[np.ma.MaskedArray, Any]:
    """Recorta caixa por centro de célula (sem linhas/colunas extras)."""
    if clip.lonlatbox is None:
        raise ClipError("Caixa lon/lat sem coordenadas.")
    west, east, south, north = clip.lonlatbox
    lon, lat = coords_from_transform(src.transform, src.height, src.width)
    cols = np.where((lon >= west) & (lon <= east))[0]
    rows = np.where((lat >= south) & (lat <= north))[0]
    if cols.size == 0 or rows.size == 0:
        raise ClipError(
            "A caixa lon/lat não contém nenhum centro de célula da grade. "
            f"Caixa: {clip.lonlatbox}."
        )
    window = Window(
        int(cols[0]),
        int(rows[0]),
        int(cols[-1] - cols[0] + 1),
        int(rows[-1] - rows[0] + 1),
    )
    data = src.read(indexes=indexes, window=window, masked=True)
    if data.ndim == 3:
        arr = data[0]
    else:  # pragma: no cover
        arr = data
    arr = np.ma.masked_invalid(arr)
    if arr.count() == 0:
        raise ClipError("A caixa lon/lat não selecionou nenhuma célula válida.")
    return arr, src.window_transform(window)


def clip_raster(
    src: rasterio.io.DatasetReader,
    clip: ClipSpec,
    indexes: int | Sequence[int],
) -> tuple[np.ma.MaskedArray, Any]:
    """Recorta um raster e devolve (array, transform).

    * Caixa lon/lat: células cujo centro cai dentro da caixa.
    * Polígono: ``all_touched=True`` (qualquer célula tocada é mantida).
    """
    if isinstance(indexes, int):
        indexes = [indexes]
    if clip.kind == "bbox" and clip.lonlatbox is not None:
        return _clip_bbox(src, clip, list(indexes))
    geometry = _transform_to_dataset(clip.geometry, src.crs)
    try:
        data, transform = rasterio_mask(
            src,
            [geometry],
            crop=True,
            all_touched=clip.all_touched,
            filled=False,
            indexes=list(indexes),
        )
    except ValueError as exc:
        raise ClipError(
            "O recorte não intersecta a grade do MERGE. "
            f"Bounds do polígono: {clip.geometry.bounds}."
        ) from exc

    if data.ndim == 3:
        arr = data[0]
    else:  # pragma: no cover - depende da versão do rasterio
        arr = data
    if np.ma.isMaskedArray(arr):
        if arr.count() == 0:
            raise ClipError(
                "O recorte intersecta a caixa da grade, mas não selecionou "
                "nenhuma célula válida."
            )
        arr = np.ma.masked_invalid(arr)
    return arr, transform


def coords_from_transform(
    transform: Any, height: int, width: int
) -> tuple[np.ndarray, np.ndarray]:
    """Gera vetores 1D de longitude e latitude (centros de célula)."""
    if abs(transform.b) > 1e-12 or abs(transform.d) > 1e-12:
        raise ClipError(
            "A grade MERGE possui rotação; este script espera grade regular."
        )
    cols = np.arange(width, dtype="float64") + 0.5
    rows = np.arange(height, dtype="float64") + 0.5
    lon = transform.c + cols * transform.a
    lat = transform.f + rows * transform.e
    return np.round(lon, 10), np.round(lat, 10)


def orient_ascending(
    data: np.ma.MaskedArray, lat: np.ndarray, lon: np.ndarray
) -> tuple[np.ma.MaskedArray, np.ndarray, np.ndarray]:
    """Coloca latitude e longitude em ordem crescente (padrão CF)."""
    if len(lat) > 1 and lat[0] > lat[-1]:
        data = data[::-1, :]
        lat = lat[::-1]
    if len(lon) > 1 and lon[0] > lon[-1]:
        data = data[:, ::-1]
        lon = lon[::-1]
    return data, lat, lon


def clip_summary(clip: ClipSpec | None) -> str:
    """Texto curto para logs e documentação."""
    if clip is None:
        return "grade completa (sem recorte)"
    return f"{clip.description} (all_touched={clip.all_touched})"
