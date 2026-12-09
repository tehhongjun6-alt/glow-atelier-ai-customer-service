"""给 AI 看的日期表（deepseek.date_table）：日期由代码算，不让 AI 自己算
The date table shown to the AI (deepseek.date_table): dates are calculated by code, not by the AI
"""

from datetime import datetime

from booking import rules
from deepseek import date_table

# 星期二
# Tuesday
NOW = datetime(2026, 11, 10, 9, 0, tzinfo=rules.TIMEZONE)


def test_first_days_are_labelled():
    lines = date_table(NOW).splitlines()
    assert len(lines) == 14
    assert lines[0].startswith("2026-11-10 星期二 今天")
    assert lines[1].startswith("2026-11-11 星期三 明天")


def test_next_monday_is_the_16th_and_closed():
    # AI 自己算日期时，曾把"下星期一"算成 11-17（评估 B2 那一题），所以加了这张表
    # When the AI worked out dates itself it once got "next Monday" as 11-17 (eval scenario B2), so this table was added
    assert "2026-11-16 星期一 休息" in date_table(NOW)
