"""工具（Tool）
Tools

AI 自己不会查数据库，它只会"说话"。
The AI cannot query a database by itself; it can only "talk".
工具 = 我们写好的 Python 函数，AI 可以"要求"我们帮它执行。
A tool = a Python function we wrote, which the AI can ask us to run.

每个工具要有两样东西：
Every tool has two parts:
1. 声明（工具说明书）：告诉 AI"有这个工具、它做什么、要传什么参数"
1. Declaration (tool definition): tells the AI "this tool exists, what it does, which arguments it takes"
   → AI 只看得到这份说明，看不到下面的 Python 代码
   → The AI only sees this definition, never the Python code below
2. 实作（Python 函数）：AI 决定要用时，真正执行的代码
2. Implementation (Python function): the code that actually runs when the AI uses it
   → 返回 (给 AI 看的结果, 给我们自己看的简短记录)
   → Returns (result for the AI, short log line for us)

8 个工具：
The 8 tools:
- search_knowledge_base（查知识库）
- search_knowledge_base (search the knowledge base)
- check_availability（查空档）
- check_availability (find free time slots)
- request_booking（只检查、暂存）+ confirm_action（顾客同意后才真的写入）
- request_booking (check and stage only) + confirm_action (write only after the customer agrees)
- find_bookings（顾客忘了编号时，用电话 + 电邮查预约）、request_cancel（取消）、request_reschedule（改期）
- find_bookings (look up bookings by phone + email when the code is forgotten), request_cancel, request_reschedule
  取消和改期：输入「确认」后，还要寄到电邮的验证码
  Cancelling and rescheduling: after 「确认」, an emailed verification code is also needed
- request_human_handoff（转人工：开工单交给门市同事；不用两段式确认）
- request_human_handoff (open a ticket for store staff; no two-step confirmation needed)
"""

import re

from booking import bookings, rules
from handoff import handoffs
from booking.services import BEAUTICIANS, SERVICES
from rag.search import hybrid_search

# 交给 AI 几块资料（检索评估：前 5 块里一定找得到答案）
# How many chunks go to the AI (retrieval eval: the answer is always in the top 5)
TOP_K = 5

# 好几个工具都会用到的参数说明，写一次就好
# Argument descriptions shared by several tools, written once
DATE = {"type": "string", "description": "日期，格式 YYYY-MM-DD（吉隆坡时间）"}
TIME = {"type": "string", "description": "开始时间，24 小时制 HH:MM，例如 15:00"}
SERVICE = {"type": "string", "description": "服务名称，必须是这些之一：" + "、".join(SERVICES)}
CONFIRM_NOTE = "这个工具只检查和暂存，不会真的执行；要把摘要给顾客看，请顾客输入「确认」两个字，顾客输入后再调用 confirm_action。暂存 10 分钟后作废。"


# ---------- 1. 声明：AI 看到的工具说明 ----------
# ---------- 1. Declarations: the tool definitions the AI sees ----------
def declare(name, description, parameters):
    """一个工具的说明书，用 OpenAI 的格式（DeepSeek 照抄 OpenAI 的格式，Qwen、Kimi 等也是）。
    One tool definition in the OpenAI format (DeepSeek copies it, so do Qwen, Kimi and others).

    parameters 是 JSON Schema：参数叫什么、是什么类型、哪些一定要填。
    parameters is a JSON Schema: argument names, types, and which ones are required.
    """
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


TOOLS = [
    declare(
        name="search_knowledge_base",
        # description 很重要：AI 就是看这段话，决定"什么时候该用这个工具"
        # The description matters: the AI reads it to decide when to use the tool
        description=(
            "搜索 Glow Atelier 光研美学的知识库，包括服务项目、价格、配套与优惠、"
            "预约规则、营业时间、地址、付款方式、常见问题等。"
            "回答任何和 Glow Atelier 有关的问题之前，都要先用这个工具查资料。"
        ),
        # 参数的格式（JSON Schema）：AI 要传一个叫 query 的文字进来
        # Argument format (JSON Schema): the AI passes a string called query
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索句。可以把顾客的口语改写得更清楚，例如'雾眉 价格'、'星期一 营业时间'。",
                },
            },
            "required": ["query"],
        },
    ),
    # ---- 查空档、预约 / availability and booking ----
    declare(
        name="check_availability",
        description="查某一天某项服务还有哪些时间可以预约（会考虑美容师有没有上班、有没有空）。顾客想预约时，先用这个查空档。",
        parameters={
            "type": "object",
            "properties": {
                "service": SERVICE,
                "date": DATE,
                "beautician": {"type": "string", "description": "顾客指定的美容师（没指定就不要填）"},
            },
            "required": ["service", "date"],
        },
    ),
    declare(
        name="request_booking",
        description="准备一笔新预约（检查规则和名额）。" + CONFIRM_NOTE,
        parameters={
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "顾客全名"},
                "phone": {"type": "string", "description": "顾客的手机号码"},
                "email": {"type": "string", "description": "顾客电邮"},
                "service": SERVICE,
                "date": DATE,
                "time": TIME,
                "beautician": {"type": "string", "description": "指定的美容师（顾客没指定就不要填）：" + "、".join(BEAUTICIANS)},
                "notes": {"type": "string", "description": "备注，例如过敏、第一次来（没有就不要填）"},
                "pregnancy_weeks": {"type": "integer", "description": "顾客怀孕几周。顾客提到怀孕就一定要问清楚并填上；没怀孕就不要填"},
            },
            "required": ["customer_name", "phone", "email", "service", "date", "time"],
        },
    ),
    # ---- 查预约、取消、改期 / find, cancel, reschedule ----
    declare(
        name="find_bookings",
        description="顾客想取消或改期、但不记得预约编号时，查他接下来的预约。电话和电邮都要和预约时登记的一样才查得到。",
        parameters={
            "type": "object",
            "properties": {
                "phone": {"type": "string", "description": "顾客的手机号码"},
                "email": {"type": "string", "description": "顾客预约时登记的电邮"},
            },
            "required": ["phone", "email"],
        },
    ),
    declare(
        name="request_cancel",
        description="准备取消一笔预约（核对预约编号和手机号码）。" + CONFIRM_NOTE + "取消还要验证码：顾客输入「确认」后，系统才寄验证码到预约登记的电邮。",
        parameters={
            "type": "object",
            "properties": {
                "booking_code": {"type": "string", "description": "预约编号，例如 GA-7K3M9Q"},
                "phone": {"type": "string", "description": "顾客预约时登记的手机号码"},
            },
            "required": ["booking_code", "phone"],
        },
    ),
    declare(
        name="request_reschedule",
        description=("准备把预约改到新的日期和时间（核对编号和电话、检查新时段有没有空）。" + CONFIRM_NOTE
                     + "改期也要验证码：顾客输入「确认」后，系统才寄验证码到预约登记的电邮。"),
        parameters={
            "type": "object",
            "properties": {
                "booking_code": {"type": "string", "description": "预约编号，例如 GA-7K3M9Q"},
                "phone": {"type": "string", "description": "顾客预约时登记的手机号码"},
                "new_date": DATE,
                "new_time": TIME,
            },
            "required": ["booking_code", "phone", "new_date", "new_time"],
        },
    ),
    # ---- 转人工 / human handoff ----
    declare(
        name="request_human_handoff",
        description=("把顾客转给门市同事（开一张工单）。用在：投诉、过敏或身体不适、退款纠纷、顾客要求真人、"
                     "查不到答案而顾客需要确切答案、工具做不到的要求。需要顾客的电话或电邮，没有就先问。"),
        parameters={
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    # enum：只能从这 6 个选一个，AI 不能自己写"眼睛问题"之类的
                    # enum: must be one of these 6; the AI cannot invent something like "eye problem"
                    "enum": list(handoffs.REASONS),
                    "description": "complaint=投诉不满意；medical=过敏或身体不适；refund=退款配套纠纷；"
                                   "request_human=顾客要求真人；cannot_answer=资料里没有；other=其他",
                },
                "summary": {"type": "string",
                            "description": "给同事看的摘要：只写顾客说过的事实（发生什么事、顾客想要什么），不要加推测，不要承诺赔偿或退款"},
                # 联系方式故意"不是必填"：设成必填的话，AI 可能为了凑参数而编一个。没填就由代码叫它先去问
                # Contact is deliberately optional: if required, the AI might invent one. When missing, code tells it to ask
                "contact": {"type": "string", "description": "顾客亲口提供的电话或电邮（顾客还没给就不要填，先问顾客）"},
                "customer_name": {"type": "string", "description": "顾客名字（有的话）"},
                "booking_code": {"type": "string", "description": "相关的预约编号（有的话）"},
            },
            "required": ["reason", "summary"],
        },
    ),
    # ---- 两段式确认 / two-step confirmation ----
    declare(
        name="confirm_action",
        description=("顾客在最新一则讯息输入「确认」之后调用：预约会直接执行；取消、改期会先寄验证码。"
                     "顾客输入验证码之后，再调用一次并填 otp_code。代码会检查顾客是不是真的输入了「确认」和验证码。"),
        # 要执行什么，ActionGate 已经记住了；只有取消、改期的第二步要填验证码
        # ActionGate already knows what to run; only the second step of cancel / reschedule needs the code
        parameters={"type": "object", "properties": {
            "otp_code": {"type": "string", "description": "取消、改期时：顾客从电邮收到、在最新一则讯息打的 6 位数验证码（其他时候不用填）"},
        }},
    ),
]


# ---------- 2. 实作：真正执行的代码 ----------
# ---------- 2. Implementations: the code that actually runs ----------
def search_knowledge_base(agent, query):
    """用混合检索找前 5 块，整理成有编号的资料给 AI 读。
    Find the top 5 chunks with hybrid search and number them for the AI to read.

    agent：是哪一位顾客的对话。这个工具用不到，但每个工具都会收到。
    agent: whose conversation this is. Not needed here, but every tool receives it.
    """
    rows = hybrid_search(query, top_k=TOP_K)
    if not rows:
        return {"found": False, "documents": "知识库里没有找到相关资料。"}, []

    # 每块资料加上编号和标题，AI 回答时才能写"（参考：营业时间）"
    # Number and title each chunk so the AI can cite it, e.g. "（参考：营业时间）"
    blocks = []
    for i, r in enumerate(rows, 1):
        blocks.append(f"[资料{i}] 标题：{r['title']}（分类：{r['category']}）\n{r['content']}")

    titles = [r["title"] for r in rows]
    return {"found": True, "documents": "\n\n".join(blocks)}, titles


# ---- 工具函数只是"转交"，真正的检查都在 booking/bookings.py ----
# ---- Tool functions only pass things on; the real checks are in booking/bookings.py ----
def check_availability(agent, service, date, beautician=None):
    result = bookings.check_availability(service, date, beautician)
    return result, _short(result)


# ---- 查预约（只读，不用两段式确认） ----
# ---- Find bookings (read-only, no two-step confirmation) ----
def find_bookings(agent, phone, email):
    result = bookings.find_bookings(phone, email)
    return result, _short(result)


def request_cancel(agent, booking_code, phone):
    """取消也要两段式确认：先核对资料、暂存，顾客输入「确认」才真的取消。
    Cancelling also uses two steps: check and stage first, cancel only after the customer types 「确认」.
    """
    row, error = bookings.prepare_cancel(booking_code, phone)
    if error:
        return error, _short(error)
    # 摘要多一项 within_24_hours：24 小时内取消有罚则，AI 要先跟顾客讲清楚
    # The summary adds within_24_hours: late cancellations have a penalty the AI must explain first
    start = bookings._to_local(row["start_at"])
    summary = {**bookings.describe(row), "within_24_hours": bookings.rules.hours_until(start) < 24}
    # 验证码寄到预约登记的电邮
    # The code goes to the email on the booking
    result = agent.gate.stage("cancel", row, summary, otp_email=row["email"])
    return result, _short(result)


def request_reschedule(agent, booking_code, phone, new_date, new_time):
    """改期：核对资料、检查新时段 → 暂存，摘要给顾客看"原本 → 改为"。
    Reschedule: check details and the new slot → stage it; the summary shows "before → after".
    """
    plan, error = bookings.prepare_reschedule(booking_code, phone, new_date, new_time)
    if error:
        return error, _short(error)
    row = plan["row"]
    new = bookings.describe({**row, "start_at": plan["start_at"], "end_at": plan["end_at"], "beautician": plan["beautician"]})
    summary = {"old": bookings.describe(row), "new": new, "within_24_hours": plan["late"]}
    result = agent.gate.stage("reschedule", plan, summary, otp_email=row["email"])
    return result, _short(result)


# ---- 转人工 ----
# ---- Human handoff ----
# 顾客讯息里"看起来像电话"的一串：可以有 +、空格、横线，例如 +60 12-345 6789、012 3456789
# Anything in a message that looks like a phone number: may contain +, spaces, dashes, e.g. +60 12-345 6789, 012 3456789
PHONE_IN_TEXT = re.compile(r"\+?\d[\d\s-]{7,}\d")


def _contact_problem(contact, customer_text):
    """检查联系方式：没问题返回 None，有问题返回要告诉 AI 的话。
    Check the contact details: None if fine, otherwise a message for the AI.

    代码只看得到 AI 填了什么，看不出是不是真的。所以要比对"顾客自己说过的话"：
    Code only sees what the AI filled in, not whether it is real, so it compares with what the customer said:
    AI 编出来的电话或电邮，不会出现在顾客的讯息里。
    a phone or email the AI made up will not appear in the customer's messages.
    """
    contact = (contact or "").strip()
    if not contact:
        return "还没有顾客的联系方式。先问顾客的电话或电邮，顾客给了再转人工。"

    # 电邮：不分大小写，有没有出现在顾客的话里
    # Email: does it appear in the customer's messages (case-insensitive)
    if "@" in contact:
        if contact.lower() not in customer_text.lower():
            return "这个电邮不是顾客在对话里提供的。联系方式只能由顾客提供，请直接问顾客。"
        return None

    # 电话：统一成 0 开头、只留数字
    # Phone: normalise to digits starting with 0
    phone = rules.normalize_phone(contact)
    if len(phone) < 9:
        return "这个电话号码好像不完整，请再跟顾客确认一次。"
    said = {rules.normalize_phone(m) for m in PHONE_IN_TEXT.findall(customer_text)}
    if phone not in said:
        return "这个电话不是顾客在对话里提供的。联系方式只能由顾客提供，请直接问顾客。"
    return None


def request_human_handoff(agent, reason, summary, contact=None, customer_name=None, booking_code=None):
    """开工单交给门市同事。不用两段式确认：不会改动顾客的资料，顾客想找人就马上帮他开。
    Open a ticket for store staff. No two-step confirmation: nothing of the customer's changes, so open it right away.
    """
    # 电邮渠道：寄件人地址就是联系方式
    # Email channel: the sender's address is the contact
    contact = contact or getattr(agent, "customer_email", None)
    transcript = agent.transcript()
    customer_text = " ".join(line["text"] for line in transcript if line["role"] == "customer")
    problem = _contact_problem(contact, customer_text)
    if problem:
        result = {"success": False, "error": problem}
        return result, _short(result)

    result = handoffs.create_handoff(
        reason=reason, summary=summary, contact=contact.strip(),
        customer_name=customer_name, booking_code=booking_code,
        # 完整对话：AI 的摘要漏掉或写错时，同事可以看原文
        # Full conversation: staff can read the original if the AI's summary misses or gets something wrong
        conversation=transcript,
        # 工单记下是从哪个渠道来的（网页、电邮、Telegram）
        # Which channel the ticket came from (web, email, Telegram)
        channel=getattr(agent, "channel", "chat"),
        # 电邮：哪一串对话（之后 AI 不再回这串）
        # Email: which thread (the AI stops replying to it)
        email_thread_id=getattr(agent, "email_thread_id", None),
    )
    return result, _short(result)


# ---- 两段式确认 ----
# ---- Two-step confirmation ----
def request_booking(agent, **kwargs):
    """只检查、不写入。通过了就交给 agent.gate（ActionGate）暂存，等顾客确认。
    Check only, write nothing. If it passes, agent.gate (ActionGate) stages it until the customer confirms.
    """
    if not kwargs.get("email") and getattr(agent, "customer_email", None):
        # 电邮渠道不用再问电邮，寄件人地址就是
        # Email channel: no need to ask for an email, use the sender's address
        kwargs["email"] = agent.customer_email
    row, error = bookings.prepare_booking(**kwargs)
    result = error or agent.gate.stage("booking", row, bookings.describe(row))
    return result, _short(result)


def confirm_action(agent, otp_code=None):
    """顾客同意了 → 让 ActionGate 检查并执行暂存的动作（偷跑、没输入「确认」、验证码不对都会拒绝）。
    The customer agreed → ActionGate checks and runs the pending action (refused if rushed, no 「确认」, or a wrong code).
    """
    result = agent.gate.confirm(otp_code)
    return result, _short(result)


def _short(result):
    """给我们自己看的一行记录（chat.py 的 🔍 那一行）。
    A one-line log entry for us (the 🔍 line in chat.py).
    """
    if not result.get("success"):
        return [f"❌ {result.get('error')}"]
    if "handoff" in result:
        h = result["handoff"]
        return [f"🙋 工单 {h['ticket_code']}（{h['reason_name']}，{h['status_name']}）"]
    if result.get("status") == "waiting_for_otp":
        return [f"🔐 验证码已寄到 {result['otp_sent_to']}，等顾客输入"]
    if result.get("status") == "waiting_for_customer_confirmation":
        s = result["summary"]
        # 改期的摘要：原本 → 改为
        # Reschedule summary: before → after
        if "new" in s:
            return [f"⏸️ 已暂存，等顾客确认：{s['old']['booking_code']} {s['old']['date']} {s['old']['time']} → {s['new']['date']} {s['new']['time']}"]
        return [f"⏸️ 已暂存，等顾客确认：{s.get('booking_code') or ''} {s['service']} {s['date']} {s['time']}".replace("  ", " ")]
    if "booking" in result:
        b = result["booking"]
        extra = ("｜📅 日历" + ("✅" if result.get("calendar_synced") else "❌")
                 + "｜📧 确认信" + ("✅" if result.get("confirmation_email_sent") else "❌"))
        done = {"cancel": "已取消", "reschedule": "已改期"}.get(result.get("action"), "已预约")
        return [f"✅ {done} {b['booking_code']} {b['service']} {b['date']} {b['time']} 美容师：{b['beautician']}{extra}"]
    if "bookings" in result:
        return [f"✅ 找到 {len(result['bookings'])} 笔预约"]
    return [f"✅ {result['date']} 有 {len(result['available_times'])} 个时段"]


# 工具名称 → Python 函数
# Tool name → Python function
# AI 说"我要用 search_knowledge_base"，我们就从这里找出要执行哪个函数
# When the AI says "use search_knowledge_base", this is where we find which function to run
TOOL_FUNCTIONS = {
    "search_knowledge_base": search_knowledge_base,
    "check_availability": check_availability,
    "request_booking": request_booking,
    "find_bookings": find_bookings,
    "request_cancel": request_cancel,
    "request_reschedule": request_reschedule,
    "confirm_action": confirm_action,
    "request_human_handoff": request_human_handoff,
}


# ---------- 自己试试看：python tools.py ----------
# ---------- Try it: python tools.py ----------
# 不经过 AI，直接执行工具，看看 AI 会收到什么
# Run a tool directly without the AI, to see what the AI would receive
if __name__ == "__main__":
    result, titles = search_knowledge_base(agent=None, query="星期一 营业时间")
    print("给我们看的记录：", titles)
    print("\n给 AI 看的资料（前 500 字）：\n")
    print(result["documents"][:500])
