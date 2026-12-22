import time
from datetime import datetime, timedelta, timezone

DAY, MONTH = "day", "month"


def period_id(period, now):
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d" if period == DAY else "%Y-%m")


def seconds_left(period, now):
    t = datetime.fromtimestamp(now, timezone.utc)
    start = t.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == DAY:
        end = start + timedelta(days=1)
    else:
        end = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
    return int((end - t).total_seconds()) + 1


class Ledger:
    # modal.Dict has no increment, only put(skip_if_exists=True). Each spend is therefore its own numbered
    # entry holding the running total: two containers cannot both write entry n, so no spend is lost.
    # "last" is only a hint of where to start looking for the newest entry; it may lag behind.

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock

    def _newest(self, line):
        n, total = self.store.get(f"{line}|last") or (0, 0)
        while (later := self.store.get(f"{line}|{n + 1}")) is not None:
            n, total = n + 1, later
        return n, total

    def _line(self, name, period):
        return f"{name}|{period_id(period, self.clock())}"

    def spent(self, name, period):
        return self._newest(self._line(name, period))[1]

    def used_up(self, name, limits):
        """The first period whose limit is reached, or None."""
        return next((p for p, limit in limits.items() if self.spent(name, p) >= limit), None)

    def _add(self, name, period, amount, limit):
        line = self._line(name, period)
        n, total = self._newest(line)
        while limit is None or total + amount <= limit:
            if self.store.put(f"{line}|{n + 1}", total + amount, skip_if_exists=True):
                self.store.put(f"{line}|last", (n + 1, total + amount))
                return True
            n, total = self._newest(line)
        return False

    def take(self, name, amount, limits):
        """Spend `amount` before it is used -> None, or the period that has no room for it."""
        return next((p for p, limit in limits.items() if not self._add(name, p, amount, limit)), None)

    def record(self, name, amount, periods):
        """Note what is already used; a limit does not stop it."""
        for period in periods:
            self._add(name, period, amount, None)

    def forget_old(self):
        now = self.clock()
        current = {period_id(DAY, now), period_id(MONTH, now)}
        old = [key for key in self.store.keys() if key.split("|")[1] not in current]
        for key in old:
            self.store.pop(key, None)
        # Modal drops a Dict entry nobody has read or written for 7 days, which would restart the month at 0.
        for key in self.store.keys():
            if key.endswith("|last"):
                self.store.get(key)
        return len(old)
