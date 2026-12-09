"""使用次数限制（ratelimit.py）：用假时钟，不用真的等一分钟
Rate limits (ratelimit.py): a fake clock, so no real minute of waiting
"""

from datetime import datetime

from booking import rules
from ratelimit import RateLimiter

START = datetime(2026, 11, 10, 9, 0, tzinfo=rules.TIMEZONE).timestamp()


def make(per_minute=8, per_day=60, global_per_day=300):
    clock = [START]
    return RateLimiter(per_minute, per_day, global_per_day, clock=lambda: clock[0]), clock


def test_ninth_message_in_a_minute_is_blocked():
    limiter, _ = make()
    assert all(limiter.check("A") is None for _ in range(8))
    assert "请等 60 秒" in limiter.check("A")


def test_other_ip_is_not_affected():
    limiter, _ = make()
    for _ in range(8):
        limiter.check("A")
    assert limiter.check("B") is None


def test_allowed_again_after_a_minute():
    limiter, clock = make()
    for _ in range(8):
        limiter.check("A")
    clock[0] += 59.5
    # 无条件进位，不会说"等 0 秒"
    # Always rounded up, never "wait 0 seconds"
    assert "请等 1 秒" in limiter.check("A")
    clock[0] += 1
    assert limiter.check("A") is None


def test_daily_limit_per_ip_and_reset_next_day():
    limiter, clock = make(per_minute=1000, per_day=3)
    for _ in range(3):
        assert limiter.check("A") is None
    assert "每人每日上限" in limiter.check("A")
    # 过了午夜
    # Past midnight
    clock[0] += 24 * 3600
    assert limiter.check("A") is None


def test_global_daily_limit_counts_everyone():
    limiter, _ = make(per_minute=1000, per_day=1000, global_per_day=5)
    for i in range(5):
        assert limiter.check(f"ip-{i}") is None
    assert "体验人数已经满了" in limiter.check("new-ip")


def test_blocked_message_is_not_counted():
    limiter, clock = make(per_minute=1, per_day=2)
    limiter.check("A")
    # 被每分钟限制挡下，不算进"今天"
    # Blocked by the per-minute limit, so not counted for today
    limiter.check("A")
    clock[0] += 61
    # 今天才第 2 则
    # Only the 2nd message today
    assert limiter.check("A") is None
