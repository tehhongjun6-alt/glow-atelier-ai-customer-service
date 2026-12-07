"""第 7 课：Google Calendar：把预约放进门市的日历

用一个专用的日历"Glow Atelier 预约"（公司帐号 glowatelier.demo@gmail.com），
日历 ID 写在 .env 的 GOOGLE_CALENDAR_ID。这个日历已经在原本的项目建立好了，这里直接用。

为什么要日历？
    数据库是给"程序"看的；门市同事要看的是日历：今天几点有谁、做什么、哪位美容师。

第 7 课：新增活动。第 8 课：删除活动（取消）、修改时间（改期）。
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
    """建立 Google Calendar 的连线（第一次用到才建，之后重复用同一个）。"""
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
    """把一笔预约（数据库的一行）变成 Google Calendar 活动的格式。"""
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
        "summary": f"{booking['service']}｜{booking['customer_name']}",   # 日历上看到的标题
        "description": "\n".join(lines),                                  # 点开活动看到的详细资料
        "start": {"dateTime": booking["start_at"], "timeZone": TIMEZONE},
        "end": {"dateTime": booking["end_at"], "timeZone": TIMEZONE},
    }


def create_event(booking):
    """新增活动，返回活动 ID（之后改期、取消要用这个 ID 找到它）。

    sendUpdates="none"：不寄 Google 的邀请信给任何人（确认信之后用 Gmail 自己寄）。
    """
    event = get_service().events().insert(
        calendarId=calendar_id(), body=_event_body(booking), sendUpdates="none"
    ).execute()
    return event["id"]


def delete_event(event_id):
    """取消（第 8 课）：从日历删除活动。数据库里的记录会保留，只是状态改成 cancelled。

    用的就是第 7 课存回数据库的 google_event_id。
    """
    get_service().events().delete(calendarId=calendar_id(), eventId=event_id, sendUpdates="none").execute()


def update_event_time(event_id, start_at, end_at):
    """改期（第 8 课）：只改开始和结束时间，其他内容不动。"""
    get_service().events().patch(
        calendarId=calendar_id(),
        eventId=event_id,
        body={
            "start": {"dateTime": start_at, "timeZone": TIMEZONE},
            "end": {"dateTime": end_at, "timeZone": TIMEZONE},
        },
        sendUpdates="none",
    ).execute()
