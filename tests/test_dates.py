from datetime import date

import pytest

from mergecptec.dates import (
    DateInputError,
    cf_time_to_date,
    date_range,
    date_to_cf_time,
    parse_date,
    previous_day,
    resolve_dates,
)


def test_parse_date_formats_and_keywords():
    today = date(2026, 12, 2)
    assert parse_date("2026-12-01", today=today) == date(2026, 12, 1)
    assert parse_date("20261201", today=today) == date(2026, 12, 1)
    assert parse_date("2026/12/01", today=today) == date(2026, 12, 1)
    assert parse_date("ontem", today=today) == date(2026, 12, 1)
    assert parse_date("hoje", today=today) == today
    assert previous_day(today) == date(2026, 12, 1)


def test_parse_date_invalid():
    with pytest.raises(DateInputError):
        parse_date("31/02/2026")
    with pytest.raises(DateInputError):
        parse_date("2026-13-01")


def test_date_range_inclusive_across_years():
    days = date_range(date(2025, 12, 30), date(2026, 1, 2))
    assert [d.isoformat() for d in days] == [
        "2025-12-30",
        "2025-12-31",
        "2026-01-01",
        "2026-01-02",
    ]
    assert len(date_range(date(2024, 2, 28), date(2024, 3, 1))) == 3


def test_resolve_dates_default_is_yesterday():
    days, description = resolve_dates(today=date(2026, 12, 2))
    assert days == [date(2026, 12, 1)]
    assert "dia anterior" in description


def test_resolve_dates_single_and_range():
    today = date(2026, 12, 2)
    days, _ = resolve_dates("2026-11-30", today=today)
    assert days == [date(2026, 11, 30)]

    days, _ = resolve_dates(start_arg="2026-11-29", end_arg="2026-12-01", today=today)
    assert [d.isoformat() for d in days] == [
        "2026-11-29",
        "2026-11-30",
        "2026-12-01",
    ]

    days, _ = resolve_dates(start_arg="2026-11-29", today=today)
    assert days == [date(2026, 11, 29)]

    days, _ = resolve_dates(end_arg="2026-11-29", today=today)
    assert days == [date(2026, 11, 29)]


def test_resolve_dates_conflicts_and_inversion():
    with pytest.raises(DateInputError):
        resolve_dates("2026-12-01", "2026-11-01", "2026-11-02")
    with pytest.raises(DateInputError):
        resolve_dates(start_arg="2026-12-02", end_arg="2026-12-01")


def test_cf_time_roundtrip():
    for day in (date(1970, 1, 1), date(2018, 1, 15), date(2026, 12, 1)):
        assert cf_time_to_date(date_to_cf_time(day)) == day
    assert date_to_cf_time(date(1970, 1, 1)) == 0.5
