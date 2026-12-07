"""给 AI 看的日期表（deepseek.date_table）：日期由代码算，不让 AI 自己算"""

from datetime import datetime

from booking import rules
from deepseek import date_table

NOW = datetime(2026, 11, 10, 9, 0, tzinfo=rules.TIMEZONE)   # 星期二


def test_first_days_are_labelled():
    lines = date_table(NOW).splitlines()
    assert len(lines) == 14
    assert lines[0].startswith("2026-11-10 星期二 今天")
    assert lines[1].startswith("2026-11-11 星期三 明天")


def test_next_monday_is_the_16th_and_closed():
    # 删掉 Gemini 后，AI 把"下星期一"算成 11-17（B2 那一题），所以加了这张表
    assert "2026-11-16 星期一 休息" in date_table(NOW)
