"""Teste de integração real com o servidor do INPE.

Desabilitado por padrão. Para rodar:

    $env:MERGE_RUN_INTEGRATION="1"; python -m pytest -m integration
"""

import os
from datetime import date
from pathlib import Path

import pytest

from mergecptec.download import build_session, download_day
from mergecptec.geo import lonlatbox_clip
from mergecptec.grib import read_precip
from mergecptec.store import validate_nc, write_daily

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("MERGE_RUN_INTEGRATION") != "1",
        reason="Defina MERGE_RUN_INTEGRATION=1 para acessar o servidor do INPE.",
    ),
]


def test_live_download_clip_and_convert(tmp_path: Path):
    session = build_session(retries=2)
    try:
        grib, _ = download_day(
            session,
            date(2018, 1, 15),
            "https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY",
            tmp_path,
            timeout=120,
        )
    finally:
        session.close()

    clip = lonlatbox_clip(-60, -45, -20, -5)
    grid = read_precip(grib, clip)
    output = tmp_path / "teste_integracao.nc"
    write_daily(output, date(2018, 1, 15), grid, {"clip_type": "bbox"})
    info = validate_nc(output)
    assert info.n_times == 1
    assert 140 <= info.lat.size <= 160
    assert 140 <= info.lon.size <= 160
    assert str(grib).endswith(".grib2")
