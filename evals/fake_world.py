"""Agent 情境评估用的"假世界"
The "fake world" used by the agent scenario evaluation

情境评估要测的是"AI 的判断"，所以只有 AI 模型和知识库检索是真的，其他全部换成假的：
Scenario evaluation tests the AI's judgement, so only the AI model and knowledge base search are real; everything else is fake:
    数据库（预约、工单）→ FakeSupabase：放在记忆体里，每个情境开始都是空的
    Database (bookings, tickets) → FakeSupabase: kept in memory, empty at the start of each scenario
    Google 日历        → 只记下"建了／改了／删了哪个活动"
    Google Calendar    → only records which events were created / updated / deleted
    寄信（确认信、验证码）→ 只记下"寄了什么"；验证码存起来，情境里用 {otp} 代入
    Email (confirmations, codes) → only records what was sent; codes are kept and filled in via {otp}
    现在时间            → 固定 2026-11-10 星期二 09:00（"明天"永远是 11-11，标准答案才能写死）
    Current time       → fixed at Tuesday 2026-11-10 09:00 ("tomorrow" is always 11-11, so expected answers can be fixed)

为什么一定要假的：
Why it must be fake:
    - 真的数据库：跑一次评估就多出几十笔假预约，还会占掉真的时段
    - A real database: each run would add dozens of fake bookings and take up real time slots
    - 真的 Gmail：会真的寄信到 chen@example.com 这种地址
    - Real Gmail: it would really send mail to addresses like chen@example.com
    - 真的时间：今天跑和明天跑，"明天"是不同的日期，标准答案没办法事先写好
    - Real time: "tomorrow" differs between runs on different days, so expected answers could not be written in advance

假数据库只做到我们用得到的查询（select / insert / update / eq / neq / lt / gt / gte / order），
The fake database supports only the queries we use (select / insert / update / eq / neq / lt / gt / gte / order),
写法和 tests/conftest.py 一样。
written the same way as tests/conftest.py.
"""

import itertools
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

from postgrest.exceptions import APIError

from booking import bookings, notifications, otp, rules
from booking.services import SERVICES
from handoff import handoffs
from integrations import gmail, google_calendar, telegram

# 星期二 09:00
# Tuesday 09:00
NOW = datetime(2026, 11, 10, 9, 0, tzinfo=rules.TIMEZONE)


# ---------- 假的数据库 / fake database ----------
def _value(v):
    """ISO 时间字串转成 datetime 才能正确比大小。
    ISO time strings are turned into datetime so they compare correctly.
    """
    if isinstance(v, str) and "T" in v:
        try:
            return datetime.fromisoformat(v)
        except ValueError:
            return v
    return v


class FakeQuery:
    """模仿 supabase.table("...").select().eq()...execute() 这一串写法。
    Imitates the supabase.table("...").select().eq()...execute() call chain.
    """

    def __init__(self, table):
        self.table, self.op, self.payload, self.filters, self.sort = table, "select", None, [], None

    def select(self, *_):
        self.op = "select"
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows
        return self

    def update(self, changes):
        self.op, self.payload = "update", changes
        return self

    def _compare(self, key, test):
        self.filters.append(lambda r: r.get(key) is not None and test(_value(r.get(key))))
        return self

    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v)
        return self

    def neq(self, k, v):
        self.filters.append(lambda r: r.get(k) != v)
        return self

    def lt(self, k, v):
        return self._compare(k, lambda x: x < _value(v))

    def gt(self, k, v):
        return self._compare(k, lambda x: x > _value(v))

    def gte(self, k, v):
        return self._compare(k, lambda x: x >= _value(v))

    def order(self, k, desc=False):
        self.sort = (k, desc)
        return self

    def execute(self):
        matched = [r for r in self.table.rows if all(f(r) for f in self.filters)]
        if self.op == "insert":
            rows = self.payload if isinstance(self.payload, list) else [self.payload]
            for r in rows:
                self.table.check(r)
            return SimpleNamespace(data=[dict(self.table.add(r)) for r in rows])
        if self.op == "update":
            for r in matched:
                self.table.check({**r, **self.payload}, exclude=r)
                r.update(self.payload)
            return SimpleNamespace(data=[dict(r) for r in matched])
        if self.sort:
            key, desc = self.sort
            matched = sorted(matched, key=lambda r: _value(r[key]), reverse=desc)
        return SimpleNamespace(data=[dict(r) for r in matched])


class FakeTable:
    def __init__(self, defaults, no_double_booking=False):
        self.rows, self.defaults, self.ids = [], defaults, itertools.count(1)
        self.no_double_booking = no_double_booking

    def check(self, row, exclude=None):
        """模仿真的数据库规则：同一位美容师、时间重叠、都是有效预约 → 拒绝（错误 23P01）。
        Imitates the real database rule: same beautician, overlapping times, both active → rejected (error 23P01).
        """
        if not self.no_double_booking or not row.get("beautician") or row.get("status", "confirmed") != "confirmed":
            return
        for other in self.rows:
            if (other is not exclude and other.get("status") == "confirmed"
                    and other.get("beautician") == row["beautician"]
                    and _value(other["start_at"]) < _value(row["end_at"])
                    and _value(row["start_at"]) < _value(other["end_at"])):
                raise APIError({"code": "23P01", "message": "conflicting key value violates exclusion constraint"})

    def add(self, row):
        full = {"id": next(self.ids), "created_at": NOW.isoformat(), **self.defaults, **row}
        self.rows.append(full)
        return full


class FakeSupabase:
    def __init__(self):
        self.tables = {
            "bookings": FakeTable({"status": "confirmed", "google_event_id": None, "late_changes": 0,
                                   "updated_at": NOW.isoformat()}, no_double_booking=True),
            "handoffs": FakeTable({"status": "processing", "conversation": [], "assigned_to": None,
                                   "staff_note": None, "accepted_at": None, "resolved_at": None}),
        }

    def table(self, name):
        return FakeQuery(self.tables[name])


# ---------- 固定时间 / fixed time ----------
class FixedDatetime(datetime):
    """deepseek.py 用 datetime.now() 写"现在时间"给 AI 看，这里换成永远回传 NOW。
    deepseek.py shows the AI the current time via datetime.now(); this replacement always returns NOW.
    """

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def freeze_time(agent_class):
    """把"现在"固定住：预约规则（rules.now）和 AI 看到的时间（agent 文件里的 datetime）两边都要改。
    Freeze "now": both the booking rules (rules.now) and the time the AI sees (datetime in the agent file) are replaced.
    """
    rules.now = lambda: NOW
    sys.modules[agent_class.__module__].datetime = FixedDatetime


def _never_send(*_args, **_kwargs):
    raise RuntimeError("评估中不应该真的寄信")


# ---------- 一个情境一个世界 / one world per scenario ----------
class FakeWorld:
    def __init__(self, setup=None):
        self.db = FakeSupabase()
        # ("create"／"update"／"delete", 编号或活动 ID)
        # ("create" / "update" / "delete", booking code or event ID)
        self.calendar = []
        # 寄了哪种通知信：booking／cancel／reschedule
        # Which notification emails were sent: booking / cancel / reschedule
        self.emails = []
        # 寄出的验证码
        # Verification codes sent
        self.otp_codes = []
        # 本来要传给员工的 Telegram 通知
        # Telegram notices that would have gone to staff
        self.telegram = []
        # 情境需要的话，先放几笔预约进去（例如"取消"要先有一笔可以取消）
        # If the scenario needs it, add some bookings first (e.g. cancelling needs a booking to cancel)
        for b in setup or []:
            start = rules.parse_datetime(b["date"], b["time"])
            self.db.tables["bookings"].add({
                "booking_code": b["booking_code"], "customer_name": "陈小明", "phone": "0128886666",
                "email": "chen@example.com", "service": b["service"], "beautician": None, "notes": None,
                "start_at": start.isoformat(), "end_at": (start + timedelta(minutes=SERVICES[b["service"]])).isoformat(),
                "google_event_id": "event-setup",
            })

    def install(self):
        """把真的数据库、日历、寄信，全部换成这个世界的假货。
        Replace the real database, calendar and email with this world's fakes.
        """
        bookings.supabase = self.db
        handoffs.supabase = self.db
        google_calendar.create_event = lambda row: self.calendar.append(("create", row["booking_code"])) or "event-new"
        google_calendar.update_event_time = lambda event_id, start, end: self.calendar.append(("update", event_id))
        google_calendar.delete_event = lambda event_id: self.calendar.append(("delete", event_id))
        notifications.send_for = lambda kind, result: (self.emails.append(kind) or (True, None))
        otp._send = lambda address, code: self.otp_codes.append(code)
        # 不真的传 Telegram
        # Nothing is really sent to Telegram
        telegram.send = lambda text: self.telegram.append(text) or True
        # 最后一道保险：就算哪里漏换了，也绝对寄不出去
        # Last safety net: even if something was missed, no email can ever be sent
        gmail.send_email = _never_send
        # "每个电邮每天 5 封"的计数，每个情境重新算
        # The "5 emails per address per day" count restarts for each scenario
        notifications._sent_today.clear()

    def confirmed_bookings(self):
        return [r for r in self.db.tables["bookings"].rows if r["status"] == "confirmed"]

    def handoff_rows(self):
        return self.db.tables["handoffs"].rows
