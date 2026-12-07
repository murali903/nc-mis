"""Times are stamped in Indian time even though the servers run on UTC."""
import datetime as dt

from app import core


def test_now_is_indian_time():
    utc = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    got = dt.datetime.strptime(core.now(), "%Y-%m-%d %H:%M:%S")
    assert abs((got - utc) - dt.timedelta(hours=5, minutes=30)) < dt.timedelta(seconds=5)
