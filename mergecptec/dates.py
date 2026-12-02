"""Funções de data e de eixo temporal CF.

O MERGE diário usa o instante 12Z (12:00 UTC) como referência do arquivo
(conforme o ``tdef`` do arquivo .ctl). O eixo ``time`` do NetCDF é gravado
em dias desde 1970-01-01 00:00:00, sempre às 12:00 UTC.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Sequence

DATE_FORMAT = "%Y-%m-%d"
CF_TIME_UNITS = "days since 1970-01-01 00:00:00"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_NOON_HOUR = 12


class DateInputError(ValueError):
    """Data fornecida pelo usuário é inválida."""


def today_local() -> date:
    """Data de hoje no fuso local da máquina de execução."""
    return date.today()


def previous_day(today: date | None = None) -> date:
    """Dia anterior à data de execução (padrão do script)."""
    return (today or today_local()) - timedelta(days=1)


def parse_date(value: str | date, *, today: date | None = None) -> date:
    """Converte ``YYYY-MM-DD``, ``YYYYMMDD``, ``hoje`` ou ``ontem`` em date.

    ``today`` existe para testes determinísticos.
    """
    if isinstance(value, date):
        return value
    if value is None:
        return previous_day(today)

    raw = str(value).strip()
    lowered = raw.lower()
    ref = today or today_local()

    if lowered in {"hoje", "today"}:
        return ref
    if lowered in {"ontem", "yesterday"}:
        return ref - timedelta(days=1)

    normalized = raw.replace("/", "-")
    if re.fullmatch(r"\d{8}", normalized):
        try:
            return datetime.strptime(normalized, "%Y%m%d").date()
        except ValueError as exc:
            raise DateInputError(f"Data inválida: {value!r}") from exc

    try:
        return datetime.strptime(normalized, DATE_FORMAT).date()
    except ValueError as exc:
        raise DateInputError(
            f"Data inválida: {value!r}. Use o formato YYYY-MM-DD, YYYYMMDD, "
            "'hoje' ou 'ontem'."
        ) from exc


def date_range(start: date, end: date) -> list[date]:
    """Lista inclusiva de datas, em ordem crescente."""
    if start > end:
        raise DateInputError(
            f"A data inicial ({start.isoformat()}) é posterior à data final "
            f"({end.isoformat()})."
        )
    span = (end - start).days
    return [start + timedelta(days=offset) for offset in range(span + 1)]


def resolve_dates(
    date_arg: str | None = None,
    start_arg: str | None = None,
    end_arg: str | None = None,
    *,
    today: date | None = None,
) -> tuple[list[date], str]:
    """Resolve os argumentos de data da CLI.

    Regras:

    * ``--date`` é exclusivo com ``--start``/``--end``.
    * Sem nenhum argumento, processa o dia anterior à execução.
    * ``--start`` sozinho processa apenas aquela data; ``--end`` sozinho
      processa apenas aquela data.
    * ``--start`` e ``--end`` formam um intervalo inclusivo (atravessa anos).
    """
    if date_arg and (start_arg or end_arg):
        raise DateInputError(
            "Use --date OU --start/--end, não os dois ao mesmo tempo."
        )

    ref = today or today_local()

    if date_arg:
        day = parse_date(date_arg, today=ref)
        return [day], "data única"

    if start_arg or end_arg:
        start = parse_date(start_arg or end_arg, today=ref)
        end = parse_date(end_arg or start_arg, today=ref)
        days = date_range(start, end)
        return days, f"intervalo de {start.isoformat()} a {end.isoformat()}"

    day = previous_day(ref)
    return [day], "dia anterior à execução (padrão)"


def date_to_cf_time(day: date) -> float:
    """Data -> valor CF (dias desde 1970-01-01 00:00 UTC), às 12:00 UTC."""
    instant = datetime(
        day.year, day.month, day.day, _NOON_HOUR, tzinfo=timezone.utc
    )
    return (instant - _EPOCH).total_seconds() / 86400.0


def cf_time_to_date(value: float) -> date:
    """Valor CF -> date (arredondando para o dia mais próximo)."""
    instant = _EPOCH + timedelta(days=float(value))
    return instant.date()


def date_to_compact(day: date) -> str:
    """``date`` -> ``YYYYMMDD`` (usado nos nomes dos arquivos do INPE)."""
    return day.strftime("%Y%m%d")


def date_to_iso(day: date) -> str:
    return day.isoformat()


def group_by_year(days: Iterable[date]) -> dict[int, list[date]]:
    """Agrupa datas por ano (útil para relatórios e URLs)."""
    grouped: dict[int, list[date]] = {}
    for day in days:
        grouped.setdefault(day.year, []).append(day)
    return grouped


def format_date_list(days: Sequence[date], limit: int = 5) -> str:
    """Resumo curto de uma lista de datas para logs."""
    if not days:
        return "(nenhuma)"
    shown = [d.isoformat() for d in days[:limit]]
    suffix = "" if len(days) <= limit else f" ... (+{len(days) - limit})"
    return ", ".join(shown) + suffix
