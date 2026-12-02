"""Download dos arquivos MERGE/CPTEC com retentativas e escrita atômica."""

from __future__ import annotations

import logging
import os
from datetime import date
from pathlib import Path
from typing import Iterable

import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from urllib3.util.retry import Retry

from .dates import date_to_compact

LOGGER = logging.getLogger(__name__)

DEFAULT_BASE_URL = (
    "https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY"
)
DEFAULT_USER_AGENT = (
    "auto-merge-cptec-download/1.0 "
    "(+https://github.com/felipefalexandre/auto-merge-cptec-download)"
)
CHUNK_SIZE = 1024 * 128


class DownloadError(RuntimeError):
    """Falha de rede ou arquivo inválido."""


class MissingDataError(DownloadError):
    """O arquivo não existe no servidor (HTTP 404)."""


def merge_url(base_url: str, day: date, extension: str) -> str:
    """Monta a URL de um arquivo diário do MERGE.

    Exemplo:
    ``.../DAILY/2026/12/MERGE_CPTEC_20261201.grib2``
    """
    extension = extension.lstrip(".")
    compact = date_to_compact(day)
    return (
        f"{base_url.rstrip('/')}/{day.year:04d}/{day.month:02d}/"
        f"MERGE_CPTEC_{compact}.{extension}"
    )


def build_session(retries: int = 3, backoff_factor: float = 1.0) -> requests.Session:
    """Sessão HTTP com retentativas para falhas transitórias."""
    retry = Retry(
        total=max(0, int(retries)),
        connect=max(0, int(retries)),
        read=max(0, int(retries)),
        status=max(0, int(retries)),
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(
        {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept-Encoding": "identity",
        }
    )
    return session


def download_file(
    session: requests.Session,
    url: str,
    destination: Path,
    *,
    timeout: float = 120.0,
    overwrite: bool = False,
) -> Path:
    """Baixa ``url`` para ``destination`` de forma atômica.

    O arquivo é gravado em ``.part`` e só é renomeado após o download
    completo. Um HTTP 404 vira :class:`MissingDataError`.
    """
    destination = Path(destination)
    if destination.exists() and destination.stat().st_size > 0 and not overwrite:
        LOGGER.debug("Arquivo já existe, reaproveitando: %s", destination)
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    try:
        with session.get(url, stream=True, timeout=timeout) as response:
            if response.status_code == 404:
                raise MissingDataError(
                    f"Arquivo não encontrado no servidor (HTTP 404): {url}"
                )
            if response.status_code != 200:
                raise DownloadError(
                    f"HTTP {response.status_code} ao baixar {url}"
                )

            expected = response.headers.get("Content-Length")
            expected_size = int(expected) if expected and expected.isdigit() else None

            written = 0
            with partial.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)

            if expected_size is not None and written != expected_size:
                raise DownloadError(
                    f"Download incompleto de {url}: {written} de "
                    f"{expected_size} bytes."
                )
            if written == 0:
                raise DownloadError(f"Download vazio: {url}")

        os.replace(partial, destination)
        LOGGER.info(
            "Baixado %s (%.1f KiB)", destination.name, destination.stat().st_size / 1024
        )
        return destination
    except RequestException as exc:
        raise DownloadError(f"Falha ao baixar {url}: {exc}") from exc
    finally:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                LOGGER.warning("Não foi possível remover arquivo parcial: %s", partial)


def validate_grib(path: Path) -> None:
    """Confere a assinatura GRIB e um tamanho mínimo plausível."""
    path = Path(path)
    if not path.exists() or path.stat().st_size < 1024:
        raise DownloadError(f"Arquivo GRIB2 ausente ou muito pequeno: {path}")
    with path.open("rb") as handle:
        magic = handle.read(4)
    if magic != b"GRIB":
        raise DownloadError(
            f"Arquivo baixado não é um GRIB2 válido (assinatura {magic!r}): {path}. "
            "O servidor pode ter retornado uma página de erro."
        )


def download_day(
    session: requests.Session,
    day: date,
    base_url: str,
    work_dir: Path,
    *,
    metadata: bool = False,
    timeout: float = 120.0,
    overwrite: bool = False,
) -> tuple[Path, list[Path]]:
    """Baixa o GRIB2 do dia e, opcionalmente, .ctl e .idx.

    Retorna ``(caminho_grib, caminhos_metadados)``.
    """
    compact = date_to_compact(day)
    grib_path = work_dir / f"MERGE_CPTEC_{compact}.grib2"
    download_file(
        session,
        merge_url(base_url, day, "grib2"),
        grib_path,
        timeout=timeout,
        overwrite=overwrite,
    )
    validate_grib(grib_path)

    metadata_paths: list[Path] = []
    if metadata:
        for extension in ("ctl", "idx"):
            path = work_dir / f"MERGE_CPTEC_{compact}.{extension}"
            try:
                download_file(
                    session,
                    merge_url(base_url, day, extension),
                    path,
                    timeout=timeout,
                    overwrite=overwrite,
                )
                metadata_paths.append(path)
            except DownloadError as exc:
                # Metadados são opcionais: não impedem a conversão do GRIB.
                LOGGER.warning("Metadado .%s indisponível: %s", extension, exc)
    return grib_path, metadata_paths


def move_metadata(paths: Iterable[Path], metadata_dir: Path) -> list[Path]:
    """Move .ctl/.idx para uma pasta de metadados, preservando o nome."""
    metadata_dir.mkdir(parents=True, exist_ok=True)
    moved: list[Path] = []
    for source in paths:
        target = metadata_dir / source.name
        os.replace(source, target)
        moved.append(target)
    return moved
