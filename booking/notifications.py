"""预约通知信（预约成功、已取消、已改期）
Booking notification emails (booked, cancelled, rescheduled)

由 actions.py 在 confirm 成功（预约真的写进数据库）之后调用。
Called by actions.py after a successful confirm (once the booking is really saved).

信的内容用"固定模板"，不是 AI 写的：
The emails use fixed templates, not AI-written text:
    确认信要准确、格式一致，不需要创意。让 AI 写，可能写错时间、漏掉编号，或每封长得不一样。
    Confirmations must be accurate and consistent, not creative. An AI might get the time wrong, miss the code, or vary every time.

防邮件轰炸：
Email-bombing protection:
    预约时电邮不用验证，坏人可以填"别人的电邮"一直订，用我们的 Gmail 一直寄信去骚扰对方。
    Emails are not verified at booking time, so an attacker could keep booking with someone else's email to flood them via our Gmail.
    所以每个电邮每天最多收 5 封系统信；超过就不寄（预约照样成立）。
    So each address gets at most 5 system emails a day; beyond that nothing is sent (the booking still stands).
    计数存在内存里，程序重启会归零。
    The counts live in memory and reset when the program restarts.
"""

import threading
from collections import defaultdict

from booking import rules
from integrations import gmail

MAX_EMAILS_PER_ADDRESS_PER_DAY = 5
# (日期, 电邮) → 今天寄了几封
# (date, email) → how many were sent today
_sent_today = defaultdict(int)
# 网页版会有很多顾客同时用，加锁避免两个人同时改计数
# Many customers use the site at once; the lock stops two requests changing a count at the same time
_sent_lock = threading.Lock()


def _allow(address):
    """这个电邮今天还能不能收信。能的话顺便 +1。
    Can this address still receive email today. If yes, also add 1 to its count.
    """
    key = (rules.now().strftime("%Y-%m-%d"), address.strip().lower())
    with _sent_lock:
        if _sent_today[key] >= MAX_EMAILS_PER_ADDRESS_PER_DAY:
            return False
        _sent_today[key] += 1
        return True


ADDRESS = "No. 23-1, Jalan SS 2/64, SS2, 47300 Petaling Jaya, Selangor"
FOOTER = (
    "\n\n——\nGlow Atelier 光研美学\n"
    f"{ADDRESS}\n"
    "营业时间：星期二至星期日 10:00–20:00（星期一休息）\n"
    "如需改期或取消，请联系我们并提供预约编号和手机号码。\n"
    "（这是系统自动寄出的通知信）"
)


def _details(b):
    lines = [
        f"预约编号：{b['booking_code']}",
        f"服务项目：{b['service']}",
        f"日期：{b['date']}（{b['weekday']}）",
        f"时间：{b['time']} – {b['end_time']}",
    ]
    if b.get("beautician"):
        lines.append(f"美容师：{b['beautician']}")
    if b.get("notes"):
        lines.append(f"备注：{b['notes']}")
    return "\n".join(lines)


def booking_confirmed(b):
    """预约成功的信：返回 (主旨, 内文)。b = bookings.describe() 整理好的预约资料。
    The "booking confirmed" email: returns (subject, body). b = booking data from bookings.describe().
    """
    subject = f"【Glow Atelier】预约确认 {b['booking_code']}｜{b['date']} {b['time']}"
    body = (
        f"{b['customer_name']} 您好，\n\n"
        "谢谢您的预约！以下是您的预约资料：\n\n"
        f"{_details(b)}\n\n"
        "温馨提醒：\n"
        "- 请提早 10 分钟到，第一次来需要填写简单的健康表格\n"
        "- 预约时间 24 小时前改期或取消不收费\n"
        "- 迟到超过 30 分钟会当作缺席处理"
        f"{FOOTER}"
    )
    return subject, body


def booking_cancelled(b):
    """取消成功的信。
    The "booking cancelled" email.
    """
    subject = f"【Glow Atelier】取消确认 {b['booking_code']}"
    body = (
        f"{b['customer_name']} 您好，\n\n"
        "您的以下预约已经取消：\n\n"
        f"{_details(b)}\n\n"
        "期待下次为您服务，欢迎随时再预约。"
        f"{FOOTER}"
    )
    return subject, body


def booking_rescheduled(old, b):
    """改期成功的信：写出原本和新的时间。
    The "booking rescheduled" email: shows both the old and the new time.
    """
    subject = f"【Glow Atelier】改期确认 {b['booking_code']}｜{b['date']} {b['time']}"
    body = (
        f"{b['customer_name']} 您好，\n\n"
        "您的预约已经改期：\n\n"
        f"原本：{old['date']}（{old['weekday']}）{old['time']}\n"
        f"改为：{b['date']}（{b['weekday']}）{b['time']} – {b['end_time']}\n\n"
        f"{_details(b)}"
        f"{FOOTER}"
    )
    return subject, body


# 动作种类 → 用哪个模板（和 actions.py 的 COMMITS 一样，加新动作只要多一行）
# Action kind → which template (like COMMITS in actions.py, a new action needs just one line)
# 每个模板收到的是整个结果（改期要用到 result["old"] 原本的时间）
# Each template gets the whole result (rescheduling needs the old time in result["old"])
TEMPLATES = {
    "booking": lambda result: booking_confirmed(result["booking"]),
    "cancel": lambda result: booking_cancelled(result["booking"]),
    "reschedule": lambda result: booking_rescheduled(result["old"], result["booking"]),
}


def send_for(kind, result):
    """寄通知信。kind = "booking"／"cancel"／"reschedule"；result = 执行成功后的结果。
    Send a notification email. kind = "booking" / "cancel" / "reschedule"; result = the successful result.
    成功返回 (True, None)；没寄出返回 (False, 原因)。
    Returns (True, None) if sent, (False, reason) if not.

    寄信失败不影响预约本身：资料已经存好了，信只是"通知"。
    A failed email does not affect the booking: the data is saved, the email is only a notice.
    """
    address = result["booking"]["email"]
    if not _allow(address):
        return False, f"{address} 今天已经收到 {MAX_EMAILS_PER_ADDRESS_PER_DAY} 封系统信，不再寄送（防止邮件轰炸）"
    try:
        subject, body = TEMPLATES[kind](result)
        gmail.send_email(address, subject, body, kind=f"booking-{kind}")
        return True, None
    except Exception as error:
        return False, str(error)
