"""
Virtual try-on allowance: each user gets TRYON_DAILY_LIMIT try-ons per 24 hours.

- The 24 hours start with the user's first successful try-on. When they are over, the
  allowance is full again (worked out on every check, so nothing has to run on a timer).
- Only successful try-ons are counted. A try-on that fails gives the attempt back.
- The count lives in the database (TryOnQuota), so refreshing, logging out or sending the
  request again cannot reset it.
- Every change is a single conditional UPDATE, which the database applies atomically, and only
  one try-on per user can run at a time, so parallel requests can never go over the limit.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import DateTimeField, F, Q, Value
from django.db.models.functions import Coalesce, Least
from django.utils import timezone

from .models import TryOnQuota

PERIOD = timedelta(hours=24)
# a try-on still marked as running after this long was cut off (e.g. the server stopped), so it is ignored
STALE_AFTER = timedelta(minutes=2)

LIMIT_MESSAGE = ("Today's limit is over! You've used all your virtual try-on attempts for today. 💖 "
                 "Take a little break and come back after 24 hours to try more outfits. Thank you for using Glamora! ✨")


def daily_limit():
    return getattr(settings, 'TRYON_DAILY_LIMIT', 5)


class LimitReached(Exception):
    pass


class TryOnRunning(Exception):
    pass


@dataclass
class Allowance:
    limit: int
    used: int
    resets_at: datetime | None   # when the current 24 hours end; None until the first try-on
    running: bool

    @property
    def remaining(self):
        return max(0, self.limit - self.used)

    @property
    def exhausted(self):
        return self.remaining == 0

    @property
    def dots(self):
        """One flag per attempt for the counter on the page: True = still available."""
        return [i < self.remaining for i in range(self.limit)]

    def wait_text(self, now=None):
        """'12 hours and 30 minutes' until the allowance is full again."""
        if not self.resets_at:
            return ''
        return format_wait(self.resets_at - (now or timezone.now()))


def format_wait(delta):
    minutes = max(0, int(delta.total_seconds() + 59) // 60)
    hours, minutes = divmod(minutes, 60)
    if hours == 0 and minutes <= 1:
        return 'less than a minute' if minutes == 0 else '1 minute'
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return ' and '.join(parts)


def _row(user):
    return TryOnQuota.objects.get_or_create(user=user)[0]


def _roll_over(user, now):
    """Start a fresh allowance once the user's 24 hours are over."""
    TryOnQuota.objects.filter(user=user, period_start__lte=now - PERIOD).update(used=0, period_start=None)


def allowance(user):
    row = _row(user)
    now = timezone.now()
    used, resets_at = row.used, None
    if row.period_start:
        if row.period_start <= now - PERIOD:
            used = 0
        else:
            resets_at = row.period_start + PERIOD
    running = bool(row.running_since and row.running_since > now - STALE_AFTER)
    return Allowance(limit=daily_limit(), used=min(used, daily_limit()), resets_at=resets_at, running=running)


def start(user):
    """Reserve one attempt before generating. Raises LimitReached or TryOnRunning."""
    _row(user)
    now = timezone.now()
    _roll_over(user, now)
    idle = Q(running_since__isnull=True) | Q(running_since__lt=now - STALE_AFTER)
    if TryOnQuota.objects.filter(idle, user=user, used__lt=daily_limit()).update(running_since=now):
        return
    if TryOnQuota.objects.filter(user=user, used__gte=daily_limit()).exists():
        raise LimitReached()
    raise TryOnRunning()


def succeeded(user):
    """Count the attempt. The first success of a new allowance starts its 24 hours."""
    now = timezone.now()
    _roll_over(user, now)
    TryOnQuota.objects.filter(user=user).update(
        used=Least(F('used') + 1, Value(daily_limit())),
        period_start=Coalesce(F('period_start'), Value(now, output_field=DateTimeField())),
        running_since=None,
    )


def failed(user):
    """Give the attempt back."""
    TryOnQuota.objects.filter(user=user).update(running_since=None)
