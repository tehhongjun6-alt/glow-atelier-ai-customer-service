"""转人工工单
Human handoff tickets

AI 处理不了的情况（投诉、过敏、退款、顾客要求真人……），开一张工单交给门市同事。
When the AI cannot handle something (complaints, allergies, refunds, asking for a person...), it opens a ticket for store staff.

工单的一生：
A ticket's life:
    AI 判断要转人工 → create_handoff()            状态 processing（待处理）
    The AI decides to hand off → create_handoff()   status processing (waiting)
    同事在后台按"接受" → accept(工单, 同事名字)    状态 accepted（处理中）
    Staff click "accept" → accept(ticket, name)      status accepted (in progress)
    同事处理好按"处理完毕" → resolve(工单, 记录)   状态 resolved（处理完毕）
    Staff click "resolved" → resolve(ticket, note)   status resolved (done)

状态只能照顺序往前走，不能跳步，也不能倒退（用代码检查，不靠同事小心）。
Status only moves forward in order, never skipping or going back (checked in code, not left to staff).

存在 Supabase 的 handoffs 表（sql/004_handoffs.sql）。
Stored in the Supabase handoffs table (sql/004_handoffs.sql).
数据库本身也规定了：原因只能是那 6 种、状态只能是那 3 种（check constraint），乱填会被挡下。
The database also enforces 6 reasons and 3 statuses (check constraints), so invalid values are rejected.

开了新工单 → 马上传 Telegram 通知员工（notify_staff，用 integrations/telegram.py）。
A new ticket → staff are notified on Telegram right away (notify_staff, via integrations/telegram.py).

电邮渠道的工单会记下 email_thread_id（是哪一串 Gmail 对话）。
Email tickets record email_thread_id (which Gmail thread they came from).
    这串对话有还没处理完的工单 → AI 不再自动回信，留给同事（open_ticket_for_thread）。
    If the thread has an unresolved ticket → the AI stops auto-replying and leaves it to staff (open_ticket_for_thread).
    同一串对话已经有工单，就不再开第二张。
    If the thread already has a ticket, no second one is opened.
"""

import random
import string
from datetime import datetime

from booking import rules
from integrations import telegram
from supabase_db import supabase

TABLE = "handoffs"

# 原因：固定 6 种（AI 只能从这里选，不能自由发挥 → 同事一眼看懂，也方便统计）
# Reasons: a fixed set of 6 (the AI must pick one → staff understand at a glance, and stats are easy)
REASONS = {
    "complaint": "投诉／不满意",
    "medical": "过敏／身体不适",
    "refund": "退款／配套纠纷",
    "request_human": "顾客要求真人",
    "cannot_answer": "AI 答不了",
    "other": "其他",
}
STATUS_NAMES = {"processing": "待处理", "accepted": "处理中", "resolved": "处理完毕"}

# 每个状态的"下一步"只能是哪个状态（None = 已经是最后一步）
# The only allowed next status for each status (None = already the last step)
NEXT_STATUS = {"processing": "accepted", "accepted": "resolved", "resolved": None}


def _new_code():
    """工单编号，例如 HO-7K3M9Q（和预约编号一样去掉容易看错的 0/O、1/I），重复了就再抽一次。
    A ticket code like HO-7K3M9Q (like booking codes, without 0/O and 1/I); draw again if it already exists.
    """
    letters = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1I")
    while True:
        code = "HO-" + "".join(random.choices(letters, k=6))
        if not supabase.table(TABLE).select("id").eq("ticket_code", code).execute().data:
            return code


def _local(iso_text):
    """数据库存 UTC，显示用吉隆坡时间。
    The database stores UTC; display uses Kuala Lumpur time.
    """
    return datetime.fromisoformat(iso_text).astimezone(rules.TIMEZONE).strftime("%Y-%m-%d %H:%M")


def _error(message):
    return {"success": False, "error": message}


def describe(row):
    """给 AI／后台看的工单资料。
    Ticket details for the AI and the staff pages.
    """
    return {
        "ticket_code": row["ticket_code"],
        "status": row["status"],
        "status_name": STATUS_NAMES[row["status"]],
        "reason": row["reason"],
        "reason_name": REASONS[row["reason"]],
        "channel": row["channel"],
        "customer_name": row.get("customer_name"),
        "contact": row["contact"],
        "summary": row["summary"],
        "booking_code": row.get("booking_code"),
        "assigned_to": row.get("assigned_to"),
        "staff_note": row.get("staff_note"),
        # 后台用来排序（最新的在上面）
        # Used by the staff page to sort (newest first)
        "created_at": row["created_at"],
        "created_at_local": _local(row["created_at"]),
    }


# ---------- 建立（AI 调用） ----------
# ---------- Create (called by the AI) ----------
def create_handoff(reason, summary, contact, customer_name=None, booking_code=None,
                   conversation=None, channel="chat", email_thread_id=None):
    """开一张工单。返回 {"success": True, "handoff": 工单资料} 或失败原因。
    Open a ticket. Returns {"success": True, "handoff": ticket details} or the reason it failed.

    conversation：转人工前的完整对话（AI 写的摘要可能漏掉或写错，同事可以看原文）。
    conversation: the full conversation before the handoff (staff can read the original if the AI's summary is wrong).
    email_thread_id：电邮渠道的 Gmail 对话 ID。
    email_thread_id: the Gmail thread ID for the email channel.
    """
    if email_thread_id:
        existing = open_ticket_for_thread(email_thread_id)
        # 同一串电邮已经有工单还没处理完 → 沿用，不开第二张
        # The thread already has an unresolved ticket → reuse it, do not open a second one
        if existing:
            return {"success": True, "handoff": describe(existing)}
    if reason not in REASONS:
        # AI 乱填原因 → 当成"其他"，不让整张工单开不成
        # An invalid reason from the AI → treat it as "other" so the ticket still opens
        reason = "other"
    if not str(contact or "").strip():
        return _error("需要顾客的联系方式（电话或电邮），同事才能联络顾客")
    if not str(summary or "").strip():
        return _error("需要写摘要，同事才知道发生什么事")

    row = {
        "ticket_code": _new_code(),
        "channel": channel,
        "reason": reason,
        "summary": summary.strip(),
        "contact": str(contact).strip(),
        "customer_name": customer_name or None,
        "booking_code": booking_code or None,
        "conversation": conversation or [],
        "email_thread_id": email_thread_id,
    }
    saved = supabase.table(TABLE).insert(row).execute().data[0]
    handoff = describe(saved)
    notify_staff(handoff)
    return {"success": True, "handoff": handoff}


CHANNEL_NAMES = {"chat": "网页聊天", "email": "电邮", "telegram": "Telegram"}


def notify_staff(h):
    """新工单 → 马上通知员工的 Telegram（电话、电邮会遮蔽；没设定 Telegram 就不送）。
    New ticket → notify staff on Telegram right away (phone and email are masked; nothing is sent if Telegram is not set up).
    只有"新开"的工单才通知；同一串电邮沿用旧工单时（上面已经 return）不会再通知一次。
    Only newly opened tickets notify; when an email thread reuses its ticket (returned above), no second notice is sent.
    """
    who = f"{h['customer_name']}（{h['contact']}）" if h.get("customer_name") else h["contact"]
    lines = [
        f"🙋 新的转人工工单 {h['ticket_code']}",
        f"原因：{h['reason_name']}｜渠道：{CHANNEL_NAMES.get(h['channel'], h['channel'])}",
        f"顾客：{who}",
    ]
    if h.get("booking_code"):
        lines.append(f"预约编号：{h['booking_code']}")
    lines += [f"摘要：{h['summary'][:200]}", "请到「转人工后台」按「接受」处理"]
    telegram.send("\n".join(lines))


# ---------- 查询（后台用） ----------
# ---------- Queries (for the staff pages) ----------
def list_handoffs(status=None):
    query = supabase.table(TABLE).select("*").order("created_at")
    if status:
        query = query.eq("status", status)
    return [describe(r) for r in query.execute().data]


def get_handoff(ticket_code):
    rows = supabase.table(TABLE).select("*").eq("ticket_code", ticket_code.strip().upper()).execute().data
    return rows[0] if rows else None


def open_ticket_for_thread(thread_id):
    """这串电邮对话有没有还没处理完（不是 resolved）的工单。有的话 AI 不再自动回。
    Does this email thread have an unresolved ticket. If so, the AI stops auto-replying.
    """
    rows = (
        supabase.table(TABLE).select("*")
        .eq("email_thread_id", thread_id)
        .neq("status", "resolved")
        .execute().data
    )
    return rows[0] if rows else None


# ---------- 改状态（后台同事操作） ----------
# ---------- Status changes (done by staff) ----------
def _move(ticket_code, to_status, changes):
    """把工单移到下一个状态。不是"下一步"就拒绝（不能跳步、不能倒退）。
    Move a ticket to its next status. Anything other than the next step is refused (no skipping, no going back).
    """
    row = get_handoff(ticket_code)
    if not row:
        return _error(f"找不到工单 {ticket_code}")
    expected = NEXT_STATUS[row["status"]]
    if expected != to_status:
        now_name = STATUS_NAMES[row["status"]]
        if expected is None:
            return _error(f"工单已经{now_name}，不能再改")
        return _error(f"工单现在是「{now_name}」，下一步只能是「{STATUS_NAMES[expected]}」")

    updated = (
        supabase.table(TABLE)
        .update({"status": to_status, **changes})
        # 多加一个条件"状态还是原本的"：两位同事同时按"接受"，只有第一个会成功
        # Also require "status unchanged": if two staff click accept at once, only the first succeeds
        .eq("id", row["id"]).eq("status", row["status"])
        .execute().data
    )
    if not updated:
        return _error("工单状态刚刚被别人改了，请重新整理")
    return {"success": True, "handoff": describe(updated[0])}


def accept(ticket_code, staff_name):
    """同事按"接受"：processing → accepted
    Staff click "accept": processing → accepted
    """
    if not staff_name.strip():
        return _error("请填写接手同事的名字")
    return _move(ticket_code, "accepted", {"assigned_to": staff_name.strip(), "accepted_at": rules.now().isoformat()})


def resolve(ticket_code, note=""):
    """同事按"处理完毕"：accepted → resolved
    Staff click "resolved": accepted → resolved
    """
    return _move(ticket_code, "resolved", {"staff_note": note.strip() or None, "resolved_at": rules.now().isoformat()})
