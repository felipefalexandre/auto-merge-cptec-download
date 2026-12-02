import json
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from mergecptec.geo import (
    ClipError,
    clip_raster,
    coords_from_transform,
    load_clip,
    load_polygon,
    lonlatbox_clip,
    orient_ascending,
    polygon_clip,
)


@pytest.fixture()
def sample_raster(tmp_path: Path):
    path = tmp_path / "sample.tif"
    data = np.arange(1, 101, dtype="float32").reshape(10, 10)
    transform = from_origin(0, 10, 1, 1)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=10,
        width=10,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(data, 1)
    return path


def test_lonlatbox_validation():
    clip = lonlatbox_clip(-60, -45, -20, -5)
    assert clip.kind == "bbox"
    assert clip.all_touched is False
    assert clip.lonlatbox == (-60, -45, -20, -5)
    assert clip.geometry.bounds == (-60, -20, -45, -5)
    with pytest.raises(ClipError):
        lonlatbox_clip(-45, -60, -20, -5)
    with pytest.raises(ClipError):
        lonlatbox_clip(-60, -45, -5, -20)
    with pytest.raises(ClipError):
        lonlatbox_clip(-200, -45, -20, -5)


def test_load_clip_rejects_both():
    with pytest.raises(ClipError):
        load_clip(polygon="POLYGON ((0 0, 1 0, 1 1, 0 0))", lonlatbox=[0, 1, 0, 1])


def test_load_polygon_from_wkt_and_geojson(tmp_path: Path):
    wkt = "POLYGON ((0 0, 2 0, 2 2, 0 2, 0 0))"
    geom = load_polygon(wkt)
    assert geom.area == pytest.approx(4.0)

    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]],
                },
            }
        ],
    }
    path = tmp_path / "area.geojson"
    path.write_text(json.dumps(geojson), encoding="utf-8")
    geom = load_polygon(path)
    assert geom.area == pytest.approx(4.0)
    clip = polygon_clip(path)
    assert clip.kind == "polygon"
    assert clip.all_touched is True


def test_load_polygon_from_shapefile(tmp_path: Path):
    import shapefile

    path = tmp_path / "area.shp"
    with shapefile.Writer(str(path), shapeType=shapefile.POLYGON) as writer:
        writer.field("nome", "C")
        writer.poly([[(0, 0), (2, 0), (2, 2), (0, 2), (0, 0)]])
        writer.record("teste")
    geom = load_polygon(path)
    assert geom.area == pytest.approx(4.0)


def test_union_of_multiple_polygons():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
                },
            },
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[2, 2], [3, 2], [3, 3], [2, 3], [2, 2]]],
                },
            },
        ],
    }
    geom = load_polygon(json.dumps(geojson))
    assert geom.geom_type == "MultiPolygon"
    assert len(geom.geoms) == 2


def test_bbox_uses_cell_centers(sample_raster: Path):
    clip = lonlatbox_clip(2, 5, 2, 5)
    with rasterio.open(sample_raster) as src:
        arr, transform = clip_raster(src, clip, 1)
    assert arr.shape == (3, 3)
    assert int(np.ma.getmaskarray(arr).sum()) == 0
    # A janela ainda está na ordem norte->sul (a inversão para latitude
    # crescente acontece depois, em read_precip/orient_ascending).
    assert float(arr[0, 0]) == 53.0
    assert float(arr[-1, -1]) == 75.0


def test_polygon_all_touched_includes_edge_cells(sample_raster: Path):
    # Quadrado pequeno em torno do vértice (2,2): toca 4 células, mas não
    # contém o centro de nenhuma delas. all_touched deve manter as 4.
    clip = polygon_clip("POLYGON ((1.9 1.9, 2.1 1.9, 2.1 2.1, 1.9 2.1, 1.9 1.9))")
    with rasterio.open(sample_raster) as src:
        arr, _ = clip_raster(src, clip, 1)
    assert arr.shape == (2, 2)
    assert int(np.ma.getmaskarray(arr).sum()) == 0
    assert sorted(np.asarray(arr).ravel().tolist()) == [72.0, 73.0, 82.0, 83.0]


def test_polygon_masks_outside_area(sample_raster: Path):
    clip = polygon_clip("POLYGON ((2.2 2.2, 4.8 2.2, 2.2 4.8, 2.2 2.2))")
    with rasterio.open(sample_raster) as src:
        arr, _ = clip_raster(src, clip, 1)
    # O triângulo ocupa parte da caixa 3x3; o canto superior direito fica
    # fora do polígono e deve receber máscara.
    assert arr.shape == (3, 3)
    assert int(np.ma.getmaskarray(arr).sum()) >= 1


def test_coords_and_orientation():
    transform = from_origin(0, 3, 1, 1)
    lon, lat = coords_from_transform(transform, 3, 3)
    assert np.allclose(lon, [0.5, 1.5, 2.5])
    assert np.allclose(lat, [2.5, 1.5, 0.5])
    data = np.ma.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]], dtype="float32")
    data, lat2, lon2 = orient_ascending(data, lat, lon)
    assert np.allclose(lat2, [0.5, 1.5, 2.5])
    assert np.allclose(data[0], [7, 8, 9])
    assert np.allclose(lon2, [0.5, 1.5, 2.5])
