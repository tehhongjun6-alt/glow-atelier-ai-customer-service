"""Google Calendar：把预约放进门市的日历
Google Calendar: put bookings into the store's calendar

用一个专用的日历"Glow Atelier 预约"（公司帐号 glowatelier.demo@gmail.com），
Uses a dedicated calendar, "Glow Atelier 预约" (company account glowatelier.demo@gmail.com),
日历 ID 写在 .env 的 GOOGLE_CALENDAR_ID。
whose ID is set as GOOGLE_CALENDAR_ID in .env.

为什么要日历？
Why a calendar?
    数据库是给"程序"看的；门市同事要看的是日历：今天几点有谁、做什么、哪位美容师。
    The database is for the program; store staff look at the calendar: who is coming today, when, for what, with which beautician.

功能：新增活动（预约）、删除活动（取消）、修改时间（改期）。
Features: create events (booking), delete events (cancel), change times (reschedule).
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from googleapiclient.discovery import build

from integrations.google_auth import get_credentials

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

TIMEZONE = "Asia/Kuala_Lumpur"

_service = None


def get_service():
    """建立 Google Calendar 的连线（第一次用到才建，之后重复用同一个）。
    Create the Google Calendar connection (built on first use, then reused).
    """
    global _service
    if _service is None:
        _service = build("calendar", "v3", credentials=get_credentials(), cache_discovery=False)
    return _service


def calendar_id():
    value = os.getenv("GOOGLE_CALENDAR_ID")
    if not value:
        raise RuntimeError("还没有设定 GOOGLE_CALENDAR_ID（.env）")
    return value


def _event_body(booking):
    """把一笔预约（数据库的一行）变成 Google Calendar 活动的格式。
    Turn a booking (one database row) into a Google Calendar event.
    """
    lines = [
        f"预约编号：{booking['booking_code']}",
        f"顾客：{booking['customer_name']}",
        f"电话：{booking['phone']}",
        f"电邮：{booking['email']}",
        f"服务：{booking['service']}",
    ]
    if booking.get("beautician"):
        lines.append(f"美容师：{booking['beautician']}")
    if booking.get("notes"):
        lines.append(f"备注：{booking['notes']}")

    return {
        # 日历上看到的标题
        # The title shown in the calendar
        "summary": f"{booking['service']}｜{booking['customer_name']}",
        # 点开活动看到的详细资料
        # The details shown when the event is opened
        "description": "\n".join(lines),
        "start": {"dateTime": booking["start_at"], "timeZone": TIMEZONE},
        "end": {"dateTime": booking["end_at"], "timeZone": TIMEZONE},
    }


def create_event(booking):
    """新增活动，返回活动 ID（之后改期、取消要用这个 ID 找到它）。
    Create an event and return its ID (used later to find it for rescheduling or cancelling).

    sendUpdates="none"：不寄 Google 的邀请信给任何人（确认信由 Gmail 自己寄）。
    sendUpdates="none": Google sends no invitations to anyone (confirmations are sent through Gmail).
    """
    event = get_service().events().insert(
        calendarId=calendar_id(), body=_event_body(booking), sendUpdates="none"
    ).execute()
    return event["id"]


def delete_event(event_id):
    """取消：从日历删除活动。数据库里的记录会保留，只是状态改成 cancelled。
    Cancel: delete the event from the calendar. The database record stays, with its status set to cancelled.

    用的是预约时存回数据库的 google_event_id。
    Uses the google_event_id saved to the database at booking time.
    """
    get_service().events().delete(calendarId=calendar_id(), eventId=event_id, sendUpdates="none").execute()


def update_event_time(event_id, start_at, end_at):
    """改期：只改开始和结束时间，其他内容不动。
    Reschedule: change only the start and end times, nothing else.
    """
    get_service().events().patch(
        calendarId=calendar_id(),
        eventId=event_id,
        body={
            "start": {"dateTime": start_at, "timeZone": TIMEZONE},
            "end": {"dateTime": end_at, "timeZone": TIMEZONE},
        },
        sendUpdates="none",
    ).execute()
