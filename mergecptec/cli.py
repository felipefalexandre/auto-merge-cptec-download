"""Interface de linha de comando do auto-merge-cptec-download."""

from __future__ import annotations

import argparse
import logging
import os
import shlex
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .dates import DateInputError, format_date_list, resolve_dates
from .download import DEFAULT_BASE_URL
from .geo import ClipError, load_clip
from .pipeline import (
    RunOptions,
    exit_code_for,
    resolve_output_path,
    run,
    sanitize_suffix,
)
from .store import StoreError

LOGGER = logging.getLogger("mergecptec")


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser da CLI."""
    parser = argparse.ArgumentParser(
        prog="merge-cptec",
        description=(
            "Baixa a chuva diária MERGE/CPTEC (GRIB2), recorta por caixa "
            "lon/lat ou polígono (all_touched) e converte para NetCDF."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemplos:\n"
            "  # dia anterior (ideal para cron)\n"
            "  merge-cptec --output-dir /dados/merge --append\n\n"
            "  # uma data específica\n"
            "  merge-cptec --date 2026-12-01 --output-dir ./dados/merge\n\n"
            "  # intervalo, recortado por caixa\n"
            "  merge-cptec --start 2026-11-01 --end 2026-11-30 \\\n"
            "      --lonlatbox -60 -45 -20 -5 --output-dir ./dados/merge\n\n"
            "  # intervalo com polígono GeoJSON\n"
            "  merge-cptec --start 2026-11-01 --end 2026-11-30 \\\n"
            "      --polygon examples/polygon.geojson --append\n\n"
            "  # apenas simular (não baixa)\n"
            "  merge-cptec --start 2026-11-01 --end 2026-11-05 --dry-run\n\n"
            "Documentação completa: docs/MANUAL.md\n"
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    group = parser.add_argument_group("Datas")
    group.add_argument(
        "--date",
        "--data",
        dest="date",
        metavar="DATA",
        help=(
            "Data única no formato YYYY-MM-DD (aceita 'hoje'/'ontem'). "
            "Padrão: dia anterior à execução."
        ),
    )
    group.add_argument(
        "--start",
        "--data-inicial",
        dest="start",
        metavar="DATA",
        help="Data inicial inclusive (YYYY-MM-DD).",
    )
    group.add_argument(
        "--end",
        "--data-final",
        dest="end",
        metavar="DATA",
        help="Data final inclusive (YYYY-MM-DD).",
    )

    clip_group = parser.add_argument_group("Recorte (opcional)")
    clip_group.add_argument(
        "--lonlatbox",
        "--caixa",
        dest="lonlatbox",
        nargs="+",
        metavar="VALOR",
        help=(
            "Caixa oeste leste sul norte, em graus (EPSG:4326). "
            "Ex.: --lonlatbox -74 -34 -34 6. Também aceita vírgulas."
        ),
    )
    clip_group.add_argument(
        "--polygon",
        "--poligono",
        dest="polygon",
        metavar="ARQUIVO_OU_WKT",
        help=(
            "Polígono GeoJSON, Shapefile (.shp) ou WKT. "
            "O recorte usa all_touched=True."
        ),
    )

    out_group = parser.add_argument_group("Saída")
    out_group.add_argument(
        "--output-dir",
        "--diretorio-saida",
        dest="output_dir",
        type=Path,
        default=Path(os.environ.get("MERGE_OUTPUT_DIR", "dados/merge")),
        metavar="DIR",
        help="Diretório de saída (padrão: ./dados/merge).",
    )
    out_group.add_argument(
        "--output",
        "--saida",
        dest="output",
        type=Path,
        metavar="ARQUIVO",
        help=(
            "Arquivo NetCDF de saída. Em --append, é o caminho da base. "
            "Se omitido, o nome é gerado automaticamente."
        ),
    )
    out_group.add_argument(
        "--suffix",
        metavar="TEXTO",
        default="",
        help="Sufixo extra nos nomes automáticos (ex.: cerrado).",
    )
    out_group.add_argument(
        "--append",
        "--juntar",
        dest="append",
        action="store_true",
        help=(
            "Acrescenta os dias à base MERGE_CPTEC_BASE*.nc sem duplicar datas. "
            "Recomendado para cron."
        ),
    )
    out_group.add_argument(
        "--overwrite",
        "--sobrescrever",
        dest="overwrite",
        action="store_true",
        help=(
            "Com --append, reconstrói a base em arquivo temporário e só a "
            "substitui ao final. Sem --append, permite sobrescrever."
        ),
    )
    out_group.add_argument(
        "--skip-existing",
        dest="skip_existing",
        action="store_true",
        help="Não processa se o arquivo final (sem --append) já existir.",
    )
    out_group.add_argument(
        "--keep-daily",
        dest="keep_daily",
        action="store_true",
        help="Em intervalos, mantém os NetCDFs diários após concatenar.",
    )

    proc_group = parser.add_argument_group("Processamento")
    proc_group.add_argument(
        "--keep-grib",
        dest="keep_grib",
        action="store_true",
        help="Mantém o GRIB2 original em <output-dir>/grib/ (padrão: remover).",
    )
    proc_group.add_argument(
        "--metadata",
        action="store_true",
        help=(
            "Também baixa .ctl e .idx e os mantém em <output-dir>/metadata/. "
            "Eles não são necessários para a conversão."
        ),
    )
    proc_group.add_argument(
        "--ignore-missing",
        dest="ignore_missing",
        action="store_true",
        help="Não retorna código de erro quando um dia não existe no servidor.",
    )
    proc_group.add_argument(
        "--dry-run",
        "--simular",
        dest="dry_run",
        action="store_true",
        help="Mostra o plano, as URLs e o destino sem baixar nada.",
    )
    proc_group.add_argument(
        "--base-url",
        dest="base_url",
        default=os.environ.get("MERGE_BASE_URL", DEFAULT_BASE_URL),
        metavar="URL",
        help=(
            "URL base do MERGE (padrão: %(default)s). "
            "Também configurável por MERGE_BASE_URL."
        ),
    )
    proc_group.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        metavar="SEG",
        help="Timeout HTTP em segundos (padrão: 120).",
    )
    proc_group.add_argument(
        "--retries",
        type=int,
        default=3,
        metavar="N",
        help="Tentativas em falhas transitórias de rede (padrão: 3).",
    )
    proc_group.add_argument(
        "--log-file",
        type=Path,
        metavar="ARQUIVO",
        help="Também grava o log neste arquivo.",
    )
    proc_group.add_argument(
        "--verbose",
        action="store_true",
        help="Log detalhado (DEBUG).",
    )
    return parser


def _parse_lonlatbox(values: Sequence[str] | None) -> list[float] | None:
    """Aceita ``W E S N`` separados por espaço ou uma string com vírgulas."""
    if not values:
        return None
    items: list[str] = []
    for value in values:
        items.extend(part for part in value.split(",") if part.strip())
    if len(items) != 4:
        raise ValueError(
            "--lonlatbox exige 4 valores: oeste leste sul norte "
            f"(recebido: {' '.join(items)})."
        )
    try:
        return [float(item) for item in items]
    except ValueError as exc:
        raise ValueError(
            "--lonlatbox contém um valor não numérico: "
            f"{' '.join(items)}"
        ) from exc


def _expand_comma_args(argv: Sequence[str]) -> list[str]:
    """Permite ``--lonlatbox -60,-45,-20,-5`` sem o argparse confundir.

    O argparse trata um token iniciado por ``-`` e sem padrão de número
    negativo como uma opção. Expandimos a lista com vírgulas antes do parse.
    """
    expanded: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in {"--lonlatbox", "--caixa"} and index + 1 < len(argv):
            value = argv[index + 1]
            if "," in value and not value.startswith("--"):
                expanded.append(token)
                expanded.extend(
                    part.strip() for part in value.split(",") if part.strip()
                )
                index += 2
                continue
        expanded.append(token)
        index += 1
    return expanded


def _setup_logging(verbose: bool, log_file: Path | None) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(stream=sys.stderr)]
    if log_file:
        log_file = Path(log_file).expanduser()
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
        force=True,
    )
    # Reduz ruído de bibliotecas HTTP.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada. Devolve o código de saída do processo."""
    parser = build_parser()
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    args = parser.parse_args(_expand_comma_args(raw_argv))

    _setup_logging(args.verbose, args.log_file)

    try:
        days, date_description = resolve_dates(args.date, args.start, args.end)
    except DateInputError as exc:
        parser.error(str(exc))
        return 2  # pragma: no cover

    try:
        lonlatbox = _parse_lonlatbox(args.lonlatbox)
        clip = load_clip(args.polygon, lonlatbox)
    except (ValueError, ClipError) as exc:
        parser.error(str(exc))
        return 2  # pragma: no cover

    suffix = sanitize_suffix(args.suffix)
    if args.keep_daily and len(days) <= 1:
        LOGGER.warning("--keep-daily só tem efeito em intervalos com 2+ dias.")
    if args.append and args.skip_existing:
        LOGGER.warning("--skip-existing é ignorado com --append (a base é idempotente).")

    command = " ".join(
        shlex.quote(part)
        for part in ["merge-cptec", *raw_argv]
    )

    opts = RunOptions(
        dates=days,
        output_dir=Path(args.output_dir),
        output=Path(args.output) if args.output else None,
        clip=clip,
        append=args.append,
        overwrite=args.overwrite,
        skip_existing=args.skip_existing,
        keep_grib=args.keep_grib,
        keep_daily=args.keep_daily,
        metadata=args.metadata,
        ignore_missing=args.ignore_missing,
        dry_run=args.dry_run,
        suffix=suffix,
        base_url=args.base_url,
        timeout=args.timeout,
        retries=args.retries,
        command=command,
    )

    LOGGER.info("auto-merge-cptec-download %s", __version__)
    LOGGER.info("Datas: %s (%s)", format_date_list(days, limit=10), date_description)
    LOGGER.info("Destino: %s", resolve_output_path(opts))

    try:
        result = run(opts)
    except KeyboardInterrupt:
        LOGGER.warning("Execução interrompida pelo usuário.")
        return 130
    except (StoreError, ClipError, OSError, ValueError) as exc:
        LOGGER.error("Erro fatal: %s", exc)
        return 1

    code = exit_code_for(result, args.ignore_missing)
    if code == 0:
        LOGGER.info("Concluído com sucesso.")
    else:
        LOGGER.error("Concluído com falhas (código %d).", code)
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
