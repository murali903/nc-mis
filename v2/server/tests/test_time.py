"""Times are stored in UTC and shown in India time; date rules use the date in India (D17)."""
import datetime as dt

from app import core, pdfdocs


def test_now_is_stored_in_utc():
    utc = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    got = dt.datetime.strptime(core.now(), "%Y-%m-%d %H:%M:%S")
    assert abs(got - utc) < dt.timedelta(seconds=5)


def test_today_is_the_date_in_india():
    assert core.today() == (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()


def test_printed_times_are_india_time():
    assert pdfdocs.fdatetime("2026-12-07 06:33:00") == "7 Dec 2026, 12:03 PM"
    assert pdfdocs.fdate("2026-12-07 20:00:00") == "8 Dec 2026"        # late evening UTC is the next day in India
    assert pdfdocs.fdate("2026-12-20") == "20 Dec 2026"                  # a plain date is not shifted
