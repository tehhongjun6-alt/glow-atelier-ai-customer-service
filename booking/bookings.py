"""预约功能（查空档、新增预约、写进门市日历、查顾客的预约、取消、改期）
Booking features (availability, new bookings, store calendar, finding bookings, cancelling, rescheduling)

rules.py 和 services.py 是"规则"，这个文件是"真正做事"：
rules.py and services.py hold the "rules"; this file does the actual work:
- 查空档：用规则算出这天有哪些时间，再扣掉已经被订走的
- Availability: work out the day's times from the rules, then remove the ones already taken
- 新增预约（拆成两半）：
- New booking (split in two):
    prepare_booking：检查规则 → 分配一位有空的美容师 → 整理好资料，但不写入
    prepare_booking: check the rules → assign a free beautician → prepare the data, but do not write it
    commit_booking：顾客确认后，才真的写进 Supabase 的 bookings 表，再写进 Google Calendar
    commit_booking: only after the customer confirms, write to the Supabase bookings table, then to Google Calendar

每个检查都用代码做，不靠 AI 判断：AI 可能算错日期或忘记规则，代码不会。
Every check is done in code, not by the AI: the AI may get dates wrong or forget rules, code does not.

为什么拆两半？如果"一步完成"，AI 一调用就真的订下去，顾客没机会检查。
Why two halves? With a single step, one AI call books it for real and the customer never gets to check.
拆开以后，中间由 actions.py 的 ActionGate 把关：顾客在下一则讯息说确认，才会调用 commit。
Split up, ActionGate in actions.py guards the middle: commit only runs after the customer confirms in the next message.
这个文件不知道 AI 的存在，只提供"检查"和"写入"两个功能。
This file knows nothing about the AI; it only offers "check" and "write".

数据库 vs 日历：
Database vs calendar:
    数据库是"真正的资料"，日历只是"给门市同事看的副本"。
    The database is the real data; the calendar is only a copy for store staff.
    所以先写数据库、再写日历；日历写失败，预约照样算成功，只是记下来"日历还没跟上"。
    So the database is written first, then the calendar; if the calendar fails the booking still succeeds, noted as "calendar not synced".

其他功能：查顾客的预约（find_bookings，只读）、取消（prepare_cancel + commit_cancel）、
Other features: find bookings (find_bookings, read-only), cancel (prepare_cancel + commit_cancel),
        改期（prepare_reschedule + commit_reschedule）。
        reschedule (prepare_reschedule + commit_reschedule).

目前没有：日历失败后自动补做、"刚好有人同时订走"时自动重新排班。
Not included yet: automatic calendar retry after a failure, and automatic reassignment when someone books the same slot at the same moment.
"""

import logging
import random
import string
from datetime import datetime, timedelta

from postgrest.exceptions import APIError

from booking import rules
from integrations import google_calendar
from booking.services import (BEAUTICIANS, SERVICE_STAFF, SERVICES, SHOWER_ROOMS, SHOWER_SERVICES,
                              beautician_works_on, find_beautician, find_service, pregnancy_problem)
# 整个项目共用的数据库连线
# The database connection shared by the whole project
from supabase_db import supabase

TABLE = "bookings"
# 同一个电话或电邮最多几笔未来的预约（防止有人把时段订满）
# Max future bookings per phone or email (stops one person from filling every slot)
MAX_ACTIVE_BOOKINGS = 10
# 数据库挡下"同一位美容师同一时间订两次"时的错误代码
# The database error code when the same beautician is double-booked
DOUBLE_BOOKING = "23P01"
log = logging.getLogger("glow.bookings")


# ---------- 小工具 ----------
# ---------- Small helpers ----------
def _error(message):
    return {"success": False, "error": message}


def _to_local(iso_text):
    return datetime.fromisoformat(iso_text).astimezone(rules.TIMEZONE)


def describe(row):
    """把数据库的一笔预约，整理成 AI 看得懂的样子（时间换成吉隆坡时间）。
    Turn a booking row into a form the AI understands (times in Kuala Lumpur time).
    """
    start = _to_local(row["start_at"])
    return {
        "booking_code": row.get("booking_code"),
        "customer_name": row["customer_name"],
        "phone": row["phone"],
        "email": row["email"],
        "service": row["service"],
        "date": start.strftime("%Y-%m-%d"),
        "weekday": rules.WEEKDAY_NAMES[start.weekday()],
        "time": start.strftime("%H:%M"),
        "end_time": _to_local(row["end_at"]).strftime("%H:%M"),
        "beautician": row.get("beautician"),
        "notes": row.get("notes"),
        # 后台日历要分得出"已取消"
        # The staff calendar needs to tell cancelled bookings apart
        "status": row.get("status", "confirmed"),
    }


def _new_code():
    """预约编号，例如 GA-7K3M9Q（去掉容易看错的 0/O、1/I），重复了就再抽一次。
    A booking code like GA-7K3M9Q (without easily confused 0/O, 1/I); draw again if it already exists.
    """
    letters = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1I")
    while True:
        code = "GA-" + "".join(random.choices(letters, k=6))
        if not supabase.table(TABLE).select("id").eq("booking_code", code).execute().data:
            return code


def _overlapping(start, end, exclude_id=None):
    """这段时间里所有有效的预约（时间有重叠就算）。
    All active bookings in this time range (any overlap counts).

    exclude_id（改期用）：不算这一笔自己。不然改到"和原本时间重叠"的时段，会被自己挡住。
    exclude_id (for rescheduling): skip this booking itself, or moving to an overlapping time would be blocked by itself.
    """
    query = (
        supabase.table(TABLE).select("*")
        .eq("status", "confirmed")
        # 别人的开始 < 我的结束
        # Their start < my end
        .lt("start_at", end.isoformat())
        # 别人的结束 > 我的开始  → 两段时间有重叠
        # Their end > my start → the two ranges overlap
        .gt("end_at", start.isoformat())
    )
    if exclude_id:
        query = query.neq("id", exclude_id)
    return query.execute().data


# ---------- 排班：照美容师来排，不是只看房间 ----------
# ---------- Scheduling: by beautician, not just by room ----------
def _pick_beautician(service, start, end, preferred=None, exclude_id=None):
    """找一位会做这项服务、当天有上班、这个时段没在接客的美容师。
    Find a beautician who does this service, works that day, and is free in this slot.

    preferred：顾客指定的美容师（一定要是她）。
    preferred: the beautician the customer asked for (must be her).
    返回 (美容师名字, None)；排不进去就返回 (None, 原因)。
    Returns (beautician name, None), or (None, reason) if nobody fits.
    """
    rows = _overlapping(start, end, exclude_id)
    if len(rows) >= rules.CAPACITY:
        return None, "这个时段已经满了，请换一个时间"
    if service in SHOWER_SERVICES and sum(r["service"] in SHOWER_SERVICES for r in rows) >= SHOWER_ROOMS:
        return None, f"有淋浴间的房间只有 {SHOWER_ROOMS} 间，这个时段已经满了，请换一个时间"

    # 这段时间已经在接客的美容师
    # Beauticians already busy in this slot
    busy = {r["beautician"] for r in rows if r.get("beautician")}
    # 会做这项服务的美容师
    # Beauticians who do this service
    staff = SERVICE_STAFF.get(service, list(BEAUTICIANS))
    weekday = start.weekday()

    if preferred:
        if preferred not in staff:
            return None, f"{preferred} 不负责「{service}」，可以做的美容师是：{'、'.join(staff)}"
        if not beautician_works_on(preferred, weekday):
            days = "、".join(rules.WEEKDAY_NAMES[d] for d in sorted(BEAUTICIANS[preferred][1]))
            return None, f"{preferred} 只在{days}接预约"
        if preferred in busy:
            return None, f"{preferred} 这个时段已经有预约了，请换时间或换一位美容师"
        return preferred, None

    for name in staff:
        if beautician_works_on(name, weekday) and name not in busy:
            return name, None
    return None, f"这个时段会做「{service}」的美容师都没空，请换一个时间"


# ---------- 1. 查空档（只读，不改任何东西） ----------
# ---------- 1. Availability (read-only, changes nothing) ----------
def check_availability(service, date, beautician=None):
    name = find_service(service)
    if not name:
        return {**_error(f"找不到服务「{service}」"), "available_services": list(SERVICES)}
    try:
        day = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        return _error("日期格式要是 YYYY-MM-DD")
    preferred = None
    if beautician:
        preferred = find_beautician(beautician)
        if not preferred:
            return {**_error(f"没有这位美容师「{beautician}」"), "beauticians": list(BEAUTICIANS)}

    duration = SERVICES[name]
    weekday = rules.WEEKDAY_NAMES[day.weekday()]
    closed = rules.closed_reason(day)
    if closed:
        return {"success": True, "service": name, "date": date, "weekday": weekday,
                "available_times": [], "reason": closed}

    # 规则允许的每个时间，都试着排一位美容师；排得进去才算有空
    # For every time the rules allow, try to assign a beautician; only times that fit count as free
    available = []
    for start in rules.slots_for_day(day, duration):
        end = start + timedelta(minutes=duration)
        assigned, _ = _pick_beautician(name, start, end, preferred)
        if assigned:
            available.append(start.strftime("%H:%M"))

    return {"success": True, "service": name, "duration_minutes": duration,
            "date": date, "weekday": weekday, "available_times": available}


# ---------- 2. 新增预约：拆成两半（两段式确认） ----------
# ---------- 2. New booking: split in two (two-step confirmation) ----------
# prepare_booking：只检查，不写任何东西 → 返回"要写入的资料"，交给 ActionGate 暂存
# prepare_booking: check only, write nothing → returns the data to write, staged by ActionGate
# commit_booking：顾客确认后才调用 → 真的写进数据库
# commit_booking: called only after the customer confirms → writes to the database
def prepare_booking(customer_name, phone, email, service, date, time, beautician=None, notes=None,
                    pregnancy_weeks=None):
    """检查所有规则。返回 (要写入的资料, None)；不合规就返回 (None, 失败原因)。
    Check every rule. Returns (data to write, None), or (None, reason) if something fails.
    """
    # ① 服务名称
    # ① Service name
    name = find_service(service)
    if not name:
        return None, {**_error(f"找不到服务「{service}」"), "available_services": list(SERVICES)}

    # ② 姓名（会出现在后台和日历上，不能空白、不能太长）
    # ② Name (shown in the staff pages and calendar; not empty, not too long)
    customer_name = (customer_name or "").strip()
    if not customer_name or len(customer_name) > 30:
        return None, _error("姓名要是 1–30 个字")

    # ③ 怀孕：有健康风险，由代码检查哪些项目不能做
    # ③ Pregnancy: a health risk, so code checks which services are not allowed
    weeks = int(pregnancy_weeks) if pregnancy_weeks else 0
    problem = pregnancy_problem(name, weeks)
    if problem:
        return None, _error(problem)

    # ④ 指定美容师
    # ④ Requested beautician
    preferred = None
    if beautician:
        preferred = find_beautician(beautician)
        if not preferred:
            return None, {**_error(f"没有这位美容师「{beautician}」"), "beauticians": list(BEAUTICIANS)}

    # ⑤ 电话、电邮
    # ⑤ Phone and email
    phone = rules.normalize_phone(phone)
    if len(phone) < 9:
        return None, _error("手机号码好像不完整")
    email = (email or "").strip()
    if "@" not in email or "." not in email.split("@")[-1]:
        return None, _error("电邮地址格式不对")
    future = rules.now().isoformat()
    active = {r["id"] for column, value in (("phone", phone), ("email", email))
              for r in supabase.table(TABLE).select("id").eq("status", "confirmed")
              .eq(column, value).gte("start_at", future).execute().data}
    if len(active) >= MAX_ACTIVE_BOOKINGS:
        return None, _error(f"同一个电话或电邮最多只能有 {MAX_ACTIVE_BOOKINGS} 笔未来的预约")

    # ⑥ 时间合不合规则（营业时间、公共假期、几小时前……）
    # ⑥ Does the time follow the rules (opening hours, public holidays, minimum notice...)
    start = rules.parse_datetime(date, time)
    if not start:
        return None, _error("日期要是 YYYY-MM-DD，时间要是 HH:MM")
    duration = SERVICES[name]
    reason = rules.check_start_time(start, duration)
    if reason:
        return None, _error(reason)

    # ⑦ 排一位有空的美容师
    # ⑦ Assign a free beautician
    end = start + timedelta(minutes=duration)
    assigned, problem = _pick_beautician(name, start, end, preferred)
    if problem:
        return None, _error(problem)

    # ⑧ 全部通过 → 整理好"要写入的资料"，但还不写（预约编号等真的写入时才产生）
    # ⑧ All passed → prepare the data, but do not write yet (the booking code is created when writing)
    if weeks:
        notes = f"怀孕 {weeks} 周" + (f"；{notes}" if notes else "")
    row = {
        "customer_name": customer_name,
        "phone": phone,
        "email": email,
        "service": name,
        "beautician": assigned,
        "notes": notes or None,
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        # 内部用：顾客有没有指定美容师（写入前会拿掉）
        # Internal: whether the customer asked for a beautician (removed before writing)
        "_preferred": preferred,
    }
    return row, None


def commit_booking(row):
    """顾客确认后，真的写进数据库。
    After the customer confirms, write it to the database.

    写入前再排一次班：从暂存到顾客说"确认"，中间可能隔了几分钟，别人可能刚好订走了这位美容师。
    Assign again before writing: minutes may pass before 「确认」, and someone may have just booked that beautician.
    """
    row = dict(row)
    preferred = row.pop("_preferred", None)
    start, end = _to_local(row["start_at"]), _to_local(row["end_at"])
    assigned, problem = _pick_beautician(row["service"], start, end, preferred)
    if problem:
        return _error(f"刚刚有人订走了：{problem}")
    row["beautician"] = assigned
    row["booking_code"] = _new_code()
    try:
        saved = supabase.table(TABLE).insert(row).execute().data[0]
    except APIError as error:
        # 检查完到写入之间，刚好有人订走同一位美容师 → 数据库会挡下
        # Someone booked the same beautician between the check and the write → the database blocks it
        if error.code == DOUBLE_BOOKING:
            return _error("刚刚有人订走了这个时段，请换一个时间")
        raise

    # 写进门市的 Google Calendar
    # Add it to the store's Google Calendar
    try:
        event_id = google_calendar.create_event(saved)
    except Exception as error:
        # 日历失败（Google 连不上、授权过期……）：数据库已经存好，预约就算成功，
        # Calendar failed (Google unreachable, expired auth...): the database is saved, so the booking counts as done;
        # 不要因为"给同事看的副本"失败，就让顾客订不到。真正的原因只写进日志。
        # a failed staff copy must not stop the customer from booking. The real reason goes to the log only.
        log.warning("预约 %s 已存进数据库，但写 Google Calendar 失败：%s", saved["booking_code"], error)
        return {"success": True, "booking": describe(saved), "calendar_synced": False}

    # 把日历活动 ID 存回数据库：之后改期、取消，才找得到日历上是哪一个活动
    # Save the calendar event ID back to the database so rescheduling and cancelling can find the event
    saved = supabase.table(TABLE).update({"google_event_id": event_id}).eq("id", saved["id"]).execute().data[0]
    return {"success": True, "booking": describe(saved), "calendar_synced": True}


# ---------- 3. 查顾客的预约（只读） ----------
# ---------- 3. Find a customer's bookings (read-only) ----------
def _mask_email(email):
    """chen.demo@example.com → ch***@example.com"""
    name, _, domain = email.partition("@")
    return f"{name[:2]}***@{domain}" if domain else "***"


def _mask_phone(phone):
    """0128886666 → 012-***6666"""
    return f"{phone[:3]}-***{phone[-4:]}" if len(phone) >= 7 else "***"


def find_bookings(phone, email):
    """顾客忘了预约编号时用：电话和电邮都要和预约时登记的一样，才查得到。
    For customers who forgot their booking code: both phone and email must match the booking.

    为什么要两样都对？
    Why must both match?
        只用电话就能查的话，知道别人电话的人（家人、同事）就能拿到预约编号，
        If a phone alone worked, anyone who knows someone's number (family, coworkers) could get the code,
        再用"编号 + 电话"去取消别人的预约。
        and then cancel that person's booking with "code + phone".
    查不到时，不说是"电话不对"还是"电邮不对"：
    When nothing is found, do not say whether the phone or the email was wrong:
        不然坏人可以先试出电话对，再慢慢试电邮。
        otherwise an attacker could confirm the phone first and then guess the email.
    找到的预约，电话和电邮会遮掉一部分：
    In found bookings, phone and email are partly masked:
        AI 的回答会显示在画面上，不要把完整的个人资料印出来。
        the AI's answer is shown on screen, so full personal details must not be printed.
    """
    rows = (
        supabase.table(TABLE).select("*")
        # 电话对得上 / phone matches
        .eq("phone", rules.normalize_phone(phone))
        # 还有效（没取消）/ still active (not cancelled)
        .eq("status", "confirmed")
        # 还没到的预约 / upcoming bookings only
        .gte("start_at", rules.now().isoformat())
        # 按时间排 / sorted by time
        .order("start_at")
        .execute().data
    )
    # 电邮不分大小写比对（Chen@Example.com = chen@example.com）
    # Compare emails case-insensitively (Chen@Example.com = chen@example.com)
    matched = [r for r in rows if r["email"].strip().lower() == str(email).strip().lower()]
    if not matched:
        return {"success": True, "bookings": [],
                "note": "没有找到符合的预约。电话和电邮都要和预约时登记的一样。"}
    found = []
    for r in matched:
        b = describe(r)
        b["phone"], b["email"] = _mask_phone(b["phone"]), _mask_email(b["email"])
        found.append(b)
    return {"success": True, "bookings": found}


# ---------- 4. 取消预约：一样拆成 prepare + commit ----------
# ---------- 4. Cancel a booking: also split into prepare + commit ----------
def _get_verified(booking_code, phone):
    """用预约编号找预约，并核对手机号码。改期、取消都会先过这一关。
    Find a booking by code and check the phone number. Both reschedule and cancel go through this first.
    """
    rows = supabase.table(TABLE).select("*").eq("booking_code", booking_code.strip().upper()).execute().data
    if not rows:
        return None, _error(f"找不到预约编号 {booking_code}")
    row = rows[0]
    if rules.normalize_phone(phone) != row["phone"]:
        # 只知道编号的人，取消不了别人的预约
        # Knowing only the code is not enough to cancel someone else's booking
        return None, _error("手机号码和这笔预约的资料不符")
    if row["status"] != "confirmed":
        return None, _error("这笔预约已经取消了")
    # 预约时间已经过了，就不能再改期或取消（不然缺席之后，可以用"取消"躲掉缺席的处罚）
    # Past bookings cannot be changed or cancelled (otherwise a no-show could "cancel" to avoid the penalty)
    if _to_local(row["start_at"]) <= rules.now():
        return None, {**_error("这个预约的时间已经过了，不能再改期或取消。如有疑问，请联系门市同事。"),
                      "needs_staff": True}
    return row, None


def prepare_cancel(booking_code, phone):
    """只检查：编号、电话对不对，预约还能不能取消。返回 (那笔预约, None) 或 (None, 失败原因)。
    Check only: are the code and phone right, and can the booking still be cancelled. Returns (booking, None) or (None, reason).
    """
    return _get_verified(booking_code, phone)


def commit_cancel(row):
    """顾客确认后，真的取消：数据库改成 cancelled，再删掉日历活动。
    After the customer confirms, really cancel: mark it cancelled in the database, then delete the calendar event.

    为什么不直接从数据库删掉那一行？
    Why not delete the row from the database?
        留着记录（状态改成 cancelled）：之后查得到"谁在什么时候取消了什么"，也方便统计。
        Keeping it (status cancelled) shows who cancelled what and when, and helps with statistics.
    为什么先改数据库、再删日历？
    Why update the database before deleting the calendar event?
        日历删除失败的话，只是日历上多一笔"其实已取消"的活动（同事看了会问）；
        If the calendar delete fails, the calendar just shows a cancelled booking (staff will ask about it);
        反过来先删日历、数据库却没改成功，系统会以为预约还在，那位美容师那段时间就被白白占住。
        the other way round, the system would think the booking still exists and block that beautician for nothing.
    """
    late = rules.hours_until(_to_local(row["start_at"])) < 24
    updated = (
        supabase.table(TABLE)
        .update({"status": "cancelled", "updated_at": rules.now().isoformat()})
        .eq("id", row["id"]).execute().data[0]
    )
    calendar_synced = True
    if row.get("google_event_id"):
        try:
            google_calendar.delete_event(row["google_event_id"])
        except Exception as error:
            calendar_synced = False
            log.warning("预约 %s 已取消，但删除 Google Calendar 活动失败：%s", row["booking_code"], error)
    return {"success": True, "booking": describe(updated), "within_24_hours": late, "calendar_synced": calendar_synced}


# ---------- 5. 改期：一样拆成 prepare + commit ----------
# ---------- 5. Reschedule: also split into prepare + commit ----------
def prepare_reschedule(booking_code, phone, new_date, new_time):
    """只检查：编号、电话、24 小时规定、新时段合不合规则、有没有美容师。返回 (改期计划, None) 或 (None, 原因)。
    Check only: code, phone, the 24-hour rule, the new slot's rules, and a free beautician. Returns (plan, None) or (None, reason).
    """
    row, error = _get_verified(booking_code, phone)
    if error:
        return None, error

    # 知识库规定：24 小时内每个预约可以免费改一次；第二次会被当作取消 → 交给门市同事
    # Store policy: one free change within 24 hours per booking; a second counts as a cancellation → hand to staff
    late = rules.hours_until(_to_local(row["start_at"])) < 24
    if late and (row.get("late_changes") or 0) >= 1:
        return None, {**_error("这个预约在 24 小时内已经免费改过一次，按规定再改会被当作取消处理。请联系门市同事处理。"),
                      "needs_staff": True}

    # 新时间合不合规则（营业时间、公共假期、几小时前……）
    # Does the new time follow the rules (opening hours, public holidays, minimum notice...)
    start = rules.parse_datetime(new_date, new_time)
    if not start:
        return None, _error("日期要是 YYYY-MM-DD，时间要是 HH:MM")
    duration = SERVICES.get(row["service"], 60)
    reason = rules.check_start_time(start, duration)
    if reason:
        return None, _error(reason)
    end = start + timedelta(minutes=duration)

    # 先试原本的美容师（顾客通常想给同一位做）；她没空，就分配另一位会做这项服务的
    # Try the original beautician first (customers usually want the same one); if busy, assign another who does the service
    beautician = None
    if row.get("beautician"):
        beautician, _ = _pick_beautician(row["service"], start, end, preferred=row["beautician"], exclude_id=row["id"])
    if not beautician:
        beautician, problem = _pick_beautician(row["service"], start, end, exclude_id=row["id"])
        if problem:
            return None, _error(problem)

    return {"row": row, "start_at": start.isoformat(), "end_at": end.isoformat(),
            "beautician": beautician, "late": late}, None


def commit_reschedule(plan):
    """顾客确认（并通过验证码）后，真的改时间：数据库 → 日历。
    After the customer confirms (and passes the code check), really change the time: database → calendar.
    """
    row = plan["row"]
    start, end = _to_local(plan["start_at"]), _to_local(plan["end_at"])
    # 写入前再检查一次：从暂存到顾客确认，这位美容师可能刚好被别人订走
    # Check again before writing: the beautician may have been booked between staging and confirmation
    _, problem = _pick_beautician(row["service"], start, end, preferred=plan["beautician"], exclude_id=row["id"])
    if problem:
        return _error(f"刚刚有人订走了：{problem}")

    changes = {"start_at": plan["start_at"], "end_at": plan["end_at"], "beautician": plan["beautician"],
               "updated_at": rules.now().isoformat()}
    if plan["late"]:
        # 记下"24 小时内改过一次"
        # Record "changed once within 24 hours"
        changes["late_changes"] = (row.get("late_changes") or 0) + 1
    old = describe(row)
    try:
        updated = supabase.table(TABLE).update(changes).eq("id", row["id"]).execute().data[0]
    except APIError as error:
        if error.code == DOUBLE_BOOKING:
            return _error("刚刚有人订走了这个时段，请换一个时间")
        raise

    calendar_synced = True
    if row.get("google_event_id"):
        try:
            google_calendar.update_event_time(row["google_event_id"], plan["start_at"], plan["end_at"])
        except Exception as error:
            calendar_synced = False
            log.warning("预约 %s 已改期，但修改 Google Calendar 失败：%s", row["booking_code"], error)
    return {"success": True, "old": old, "booking": describe(updated),
            "within_24_hours": plan["late"], "calendar_synced": calendar_synced}
