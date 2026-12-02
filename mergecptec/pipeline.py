"""Orquestração: download -> leitura/recorte -> NetCDF -> concatenação/append."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from . import __version__
from .dates import date_to_compact, date_to_iso, format_date_list
from .download import (
    DEFAULT_BASE_URL,
    DownloadError,
    MissingDataError,
    build_session,
    download_day,
    merge_url,
    move_metadata,
)
from .geo import ClipSpec, clip_summary
from .grib import read_precip
from .store import (
    StoreError,
    append_daily,
    combine,
    dates_in_file,
    describe_file,
    write_daily,
)

LOGGER = logging.getLogger(__name__)


@dataclass
class RunOptions:
    """Configuração completa de uma execução da CLI."""

    dates: list[date]
    output_dir: Path = Path("dados/merge")
    output: Path | None = None
    clip: ClipSpec | None = None
    append: bool = False
    overwrite: bool = False
    skip_existing: bool = False
    keep_grib: bool = False
    keep_daily: bool = False
    metadata: bool = False
    ignore_missing: bool = False
    dry_run: bool = False
    suffix: str = ""
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 120.0
    retries: int = 3
    command: str = ""


@dataclass
class RunResult:
    success: int = 0
    skipped: int = 0
    failed: list[dict[str, str]] = field(default_factory=list)
    output: Path | None = None
    dry_run: bool = False

    @property
    def hard_failures(self) -> list[dict[str, str]]:
        return [item for item in self.failed if item.get("kind") != "missing"]

    @property
    def missing_failures(self) -> list[dict[str, str]]:
        return [item for item in self.failed if item.get("kind") == "missing"]


def sanitize_suffix(value: str) -> str:
    """Deixa o sufixo seguro para nome de arquivo."""
    value = str(value or "").strip()
    if not value:
        return ""
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value)
    return value.strip("_.")


def _name_parts(clip: ClipSpec | None, suffix: str) -> str:
    parts = ""
    if clip is not None:
        parts += f"_{clip.tag}"
    clean_suffix = sanitize_suffix(suffix)
    if clean_suffix and clean_suffix != (clip.tag if clip is not None else ""):
        parts += f"_{clean_suffix}"
    return parts


def resolve_output_path(opts: RunOptions) -> Path:
    """Define o arquivo de saída padrão (ou usa --output)."""
    if opts.output is not None:
        output = Path(opts.output).expanduser()
        if output.suffix.lower() != ".nc":
            output = output.with_name(output.name + ".nc")
        return output

    parts = _name_parts(opts.clip, opts.suffix)
    if opts.append:
        name = f"MERGE_CPTEC_BASE{parts}.nc"
    elif len(opts.dates) == 1:
        name = f"MERGE_CPTEC_{date_to_compact(opts.dates[0])}{parts}.nc"
    else:
        name = (
            f"MERGE_CPTEC_{date_to_compact(opts.dates[0])}_"
            f"{date_to_compact(opts.dates[-1])}{parts}.nc"
        )
    return Path(opts.output_dir).expanduser() / name


def sha256_file(path: Path) -> str:
    """SHA-256 do arquivo (proveniência do GRIB baixado)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:  # pragma: no cover - depende do sistema
        LOGGER.warning("Não foi possível remover %s: %s", path, exc)


def _move_if_keep_grib(grib_path: Path, grib_dir: Path) -> None:
    grib_dir.mkdir(parents=True, exist_ok=True)
    target = grib_dir / grib_path.name
    os.replace(grib_path, target)
    LOGGER.info("GRIB2 preservado em %s", target)


def _extra_attrs(
    opts: RunOptions,
    day: date,
    grib_path: Path,
    checksum: str,
    grid_attrs: dict[str, str],
) -> dict[str, str]:
    attrs: dict[str, str] = {
        "source_url": merge_url(opts.base_url, day, "grib2"),
        "source_file": grib_path.name,
        "source_checksum": f"sha256:{checksum}",
        "merge_date": date_to_iso(day),
        "merge_processing_software": f"auto-merge-cptec-download {__version__}",
        "merge_processing_command": opts.command,
        "merge_processed_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        ),
    }
    if opts.clip is not None:
        attrs.update(opts.clip.as_attrs())
    else:
        attrs["clip_type"] = "none"
        attrs["clip_all_touched"] = "false"
    attrs.update(grid_attrs)
    return attrs


def _base_attrs(opts: RunOptions) -> dict[str, str]:
    attrs: dict[str, str] = {
        "source_base_url": opts.base_url,
        "merge_processing_software": f"auto-merge-cptec-download {__version__}",
        "merge_processing_command": opts.command,
    }
    if opts.clip is not None:
        attrs.update(opts.clip.as_attrs())
    else:
        attrs["clip_type"] = "none"
        attrs["clip_all_touched"] = "false"
    return attrs


def _print_plan(opts: RunOptions, output: Path, existing_days: set[date]) -> None:
    mode = "append (base existente)" if opts.append else "arquivo do período"
    if opts.overwrite:
        mode += ", reconstruindo"
    print("Plano de execução")
    print(f"  Datas..........: {format_date_list(opts.dates, limit=8)}")
    print(f"  Total de dias..: {len(opts.dates)}")
    print(f"  Recorte........: {clip_summary(opts.clip)}")
    print(f"  Destino........: {output}")
    print(f"  Modo...........: {mode}")
    print(f"  GRIB2..........: {'manter' if opts.keep_grib else 'remover após conversão'}")
    print(f"  Metadados......: {'baixar .ctl/.idx' if opts.metadata else 'não baixar'}")
    print("  Arquivos:")
    for day in opts.dates:
        status = ""
        if opts.append and day in existing_days and not opts.overwrite:
            status = "  [já existe, será ignorado]"
        print(f"    - {day.isoformat()}{status}")
        print(f"      {merge_url(opts.base_url, day, 'grib2')}")


def run(opts: RunOptions) -> RunResult:
    """Executa o pipeline completo e devolve um resumo."""
    result = RunResult()
    if not opts.dates:
        raise ValueError("Nenhuma data para processar.")

    output = resolve_output_path(opts)
    result.output = output

    if opts.dry_run:
        existing_days: set[date] = set()
        if opts.append and output.exists() and not opts.overwrite:
            try:
                existing_days = set(dates_in_file(output))
            except StoreError as exc:
                LOGGER.warning("Não foi possível ler a base existente: %s", exc)
        _print_plan(opts, output, existing_days)
        result.dry_run = True
        return result

    output_dir = Path(opts.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)

    # Sem append, --skip-existing evita refazer o período inteiro.
    if (
        not opts.append
        and opts.skip_existing
        and output.exists()
        and not opts.overwrite
    ):
        LOGGER.info("Saída já existe; nada a fazer (--skip-existing): %s", output)
        result.skipped = len(opts.dates)
        result.output = output
        return result

    base_target = output
    staging: Path | None = None
    existing_days: set[date] = set()

    if opts.append:
        if opts.overwrite:
            staging = base_target.with_name(
                f"{base_target.stem}.stage{base_target.suffix or '.nc'}"
            )
            _safe_unlink(staging)
            LOGGER.info(
                "Modo --overwrite: a base será reconstruída em arquivo temporário."
            )
        elif base_target.exists():
            try:
                existing_days = set(dates_in_file(base_target))
            except StoreError as exc:
                raise StoreError(
                    f"A base existente não pôde ser lida: {base_target}: {exc}"
                ) from exc
            LOGGER.info(
                "Base existente: %s (%d dia(s)). Datas já presentes serão ignoradas.",
                base_target.name,
                len(existing_days),
            )
            pending = [day for day in opts.dates if day not in existing_days]
            if not pending:
                LOGGER.info("Todas as datas solicitadas já estão na base.")
                result.skipped = len(opts.dates)
                return result

    if opts.append and opts.overwrite:
        dates_to_process = list(opts.dates)
    else:
        dates_to_process = [
            day for day in opts.dates if not (opts.append and day in existing_days)
        ]

    metadata_dir = output_dir / "metadata"
    grib_dir = output_dir / "grib"
    daily_files: list[Path] = []
    target_for_append = staging if staging is not None else base_target
    added_to_append = 0

    LOGGER.info("Recorte: %s", clip_summary(opts.clip))
    LOGGER.info("Saída: %s", output)
    LOGGER.info(
        "Processando %d data(s): %s",
        len(dates_to_process),
        format_date_list(dates_to_process, limit=10),
    )

    session = build_session(retries=opts.retries)
    try:
        with tempfile.TemporaryDirectory(
            prefix=".merge_cptec_", dir=str(output_dir)
        ) as temp_name:
            work_dir = Path(temp_name)
            total = len(dates_to_process)

            for index, day in enumerate(dates_to_process, start=1):
                label = f"[{index}/{total}] {day.isoformat()}"
                LOGGER.info("%s iniciando", label)
                grib_path: Path | None = None
                metadata_paths: list[Path] = []
                try:
                    grib_path, metadata_paths = download_day(
                        session,
                        day,
                        opts.base_url,
                        work_dir,
                        metadata=opts.metadata,
                        timeout=opts.timeout,
                    )
                    grid = read_precip(grib_path, opts.clip)
                    checksum = sha256_file(grib_path)
                    attrs = _extra_attrs(
                        opts, day, grib_path, checksum, grid.attrs
                    )

                    if opts.append:
                        daily = work_dir / f"MERGE_CPTEC_{date_to_compact(day)}.nc"
                        write_daily(daily, day, grid, attrs)
                        added = append_daily(
                            target_for_append,
                            daily,
                            _base_attrs(opts),
                            reset=(opts.overwrite and added_to_append == 0),
                        )
                        added_to_append += added
                        # O NetCDF diário é temporário no modo append.
                        _safe_unlink(daily)
                    elif len(opts.dates) == 1:
                        write_daily(output, day, grid, attrs)
                    else:
                        daily = (
                            output_dir
                            / f"MERGE_CPTEC_{date_to_compact(day)}"
                            f"{_name_parts(opts.clip, opts.suffix)}.nc"
                        )
                        write_daily(daily, day, grid, attrs)
                        daily_files.append(daily)

                    if opts.metadata and metadata_paths:
                        move_metadata(metadata_paths, metadata_dir)
                    if opts.keep_grib and grib_path is not None:
                        _move_if_keep_grib(grib_path, grib_dir)
                    elif grib_path is not None:
                        _safe_unlink(grib_path)

                    result.success += 1
                    LOGGER.info("%s concluído", label)
                except MissingDataError as exc:
                    result.failed.append(
                        {
                            "date": day.isoformat(),
                            "kind": "missing",
                            "message": str(exc),
                        }
                    )
                    LOGGER.warning("%s sem dado no servidor: %s", label, exc)
                except (DownloadError, StoreError, OSError, ValueError) as exc:
                    result.failed.append(
                        {
                            "date": day.isoformat(),
                            "kind": "error",
                            "message": str(exc),
                        }
                    )
                    LOGGER.error("%s falhou: %s", label, exc)
                except Exception as exc:  # pragma: no cover - salvaguarda
                    result.failed.append(
                        {
                            "date": day.isoformat(),
                            "kind": "error",
                            "message": f"{type(exc).__name__}: {exc}",
                        }
                    )
                    LOGGER.exception("%s falhou de forma inesperada", label)
                finally:
                    # O GRIB só é preservado com --keep-grib. Sem a flag,
                    # remove após a conversão (ou descarta em caso de erro).
                    if grib_path is not None and grib_path.exists() and not opts.keep_grib:
                        _safe_unlink(grib_path)
                    for meta in metadata_paths:
                        _safe_unlink(meta)
    finally:
        session.close()

    # Concatenação do período (sem append).
    if not opts.append and len(opts.dates) > 1 and daily_files:
        try:
            combine(daily_files, output, _base_attrs(opts))
            if not opts.keep_daily:
                for daily in daily_files:
                    _safe_unlink(daily)
            result.output = output
        except Exception as exc:
            result.failed.append(
                {
                    "date": "intervalo",
                    "kind": "error",
                    "message": f"Falha ao concatenar: {exc}",
                }
            )
            LOGGER.error("Falha ao concatenar os NetCDFs: %s", exc)
            LOGGER.warning(
                "Os arquivos diários foram mantidos em %s", output_dir
            )

    # Publica a base reconstruída apenas se a execução foi íntegra.
    if opts.append and staging is not None and staging.exists():
        can_publish = not result.hard_failures and (
            not result.missing_failures or opts.ignore_missing
        )
        if can_publish and added_to_append > 0:
            os.replace(staging, base_target)
            result.output = base_target
            LOGGER.info("Base reconstruída publicada: %s", base_target)
        else:
            _safe_unlink(staging)
            LOGGER.warning(
                "Base anterior preservada; a reconstrução não foi publicada "
                "porque houve falhas ou nenhum dia foi adicionado."
            )

    if opts.append and result.output is not None and result.output.exists():
        try:
            LOGGER.info("Base final: %s", describe_file(result.output))
        except Exception:
            pass

    # Resumo final.
    LOGGER.info(
        "Resumo: %d sucesso(s), %d ignorado(s), %d falha(s).",
        result.success,
        result.skipped,
        len(result.failed),
    )
    for failure in result.failed:
        LOGGER.warning(
            "  - %s [%s]: %s",
            failure["date"],
            failure["kind"],
            failure["message"],
        )

    return result


def exit_code_for(result: RunResult, ignore_missing: bool) -> int:
    """0 = sucesso; 1 = falha; 130 = interrompido (tratado na CLI)."""
    if result.dry_run:
        return 0
    if result.hard_failures:
        return 1
    if result.missing_failures and not ignore_missing:
        return 1
    if result.success == 0 and result.skipped == 0:
        # Só chega aqui se houve alguma falha (por exemplo, todos os dias
        # estavam ausentes com --ignore-missing).
        return 0 if (ignore_missing and result.missing_failures) else 1
    return 0
