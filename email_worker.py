"""邮箱渠道（Email 自动回复）
Email channel (automatic email replies)

同一个客服 Agent，多一个"电邮"入口：顾客寄信到公司信箱 → AI 读信 → 回信。
The same customer service agent with an extra email entry point: a customer emails the company inbox → the AI reads it → replies.
网页聊天是顾客"推"讯息进来；电邮没有人推，要我们自己定时去信箱"拉"新信（polling）。
Web chat pushes messages to us; email does not, so we regularly pull new mail from the inbox (polling).

四种模式：
Four modes:
    --preview：收信 + 过滤，只印出来看
    --preview: fetch and filter mail, print only
    --draft：每封信交给 Agent，印出"它打算怎么回"，不寄
    --draft: give each email to the agent and print how it would reply, without sending
    --once／不加参数：真的回信、加标签（网页「邮箱」分页的开关也是用这个）
    --once / no flag: really reply and add labels (the web "Email" tab switch uses this too)
    电邮情境也包含在 Agent 评估里（evals/）
    Email scenarios are also part of the agent evaluation (evals/)

⚠️ 安全规则（自动回信寄出去就收不回来，每一封信都要通过全部检查才会回）：
⚠️ Safety rules (a sent auto-reply cannot be taken back, so every email must pass all checks before a reply):
    1. 只看寄到公司信箱（GMAIL_COMPANY_ADDRESS）的信：Gmail 搜索一次、代码再检查一次
    1. Only mail sent to the company inbox (GMAIL_COMPANY_ADDRESS): checked once by the Gmail search and again in code
    2. 只看第一次启动之后才收到的信（时间存在 secrets/gmail_state.json）→ 旧信一律不碰
    2. Only mail received after the first start (time stored in secrets/gmail_state.json) → old mail is never touched
    3. 处理过的信加标签（GlowAI-Replied／GlowAI-Skipped／GlowAI-Handoff）→ 同一封信不会回第二次
    3. Handled mail gets a label (GlowAI-Replied / GlowAI-Skipped / GlowAI-Handoff) → no email is answered twice
    4. 不回我们自己寄的信（有 X-Glow-AI 标头）→ 不然会自己回自己，无限循环
    4. Never reply to our own mail (it has the X-Glow-AI header) → otherwise we would reply to ourselves forever
    5. 不回机器寄的信：no-reply、退信、自动回复 → 不然两个机器人会互相回信
    5. Never reply to machine mail: no-reply, bounces, auto-replies → otherwise two bots would keep answering each other
    6. 不回电子报／群发信（广告、订阅信）
    6. Never reply to newsletters or bulk mail (ads, subscriptions)
    7. 这串对话已经转人工、工单还没处理完 → AI 不回，留给同事（否则 AI 会说"已记在个案里"，其实没有）
    7. The thread was handed to staff and the ticket is still open → the AI stays silent (otherwise it may claim "noted in your case" when it is not)
    8. AI 出错 → 这封信先不回、不加标签，下一轮再试
    8. AI error → do not reply or label this email; try again next round
    9. 每一轮最多处理 MAX_PER_ROUND 封（避免一次花太多 AI 额度）
    9. At most MAX_PER_ROUND emails per round (to avoid spending too much AI budget at once)
    10. 垃圾邮件：Gmail API 预设就不会搜到，AI 根本看不到
    10. Spam: the Gmail API does not return it by default, so the AI never sees it

用法（在项目文件夹里）：
Usage (in the project folder):
    python email_worker.py --preview            只看最近有哪些信（加 --days 30 看 30 天）
    python email_worker.py --preview            Just list recent mail (add --days 30 for 30 days)
    python email_worker.py --draft              AI 试写回信，不寄（工单写进假数据库）
    python email_worker.py --draft              The AI drafts replies without sending (tickets go to a fake database)
    python email_worker.py --once --dry-run     照真的规则找新信，只显示会怎么处理，不寄、不加标签
    python email_worker.py --once --dry-run     Find new mail with the real rules and show what would happen, no sending or labels
    python email_worker.py --once               真的处理一轮（会寄信！）
    python email_worker.py --once               Really process one round (sends email!)
    python email_worker.py                      每 60 秒处理一轮，一直跑（Ctrl + C 停止）
    python email_worker.py                      Process a round every 60 seconds, forever (Ctrl + C to stop)
（python = .venv/Scripts/python.exe -X utf8）
(python = .venv/Scripts/python.exe -X utf8)
平常用网页「邮箱」分页的开关就好（email_poller.py），不要同时在终端也跑，两边会抢着回同一封信。
Normally just use the switch on the web "Email" tab (email_poller.py); do not also run it in a terminal, or both may answer the same email.
"""

import argparse
import json
import re
import time
from pathlib import Path

from langfuse import get_client, propagate_attributes

from deepseek import FALLBACK_ANSWER, CustomerServiceAgent
from handoff import handoffs
from integrations import gmail

# secrets/ 不会被 commit
# secrets/ is never committed
STATE_FILE = Path(__file__).resolve().parent / "secrets" / "gmail_state.json"
REPLIED_LABEL = "GlowAI-Replied"     # AI 回过了 / the AI replied
SKIPPED_LABEL = "GlowAI-Skipped"     # 不该回，跳过 / should not reply, skipped
HANDOFF_LABEL = "GlowAI-Handoff"     # 已经转人工 / handed to staff
POLL_SECONDS = 60
MAX_PER_ROUND = 5
SIGNATURE = "Glow Atelier 光研美学 客服团队"

# 机器寄件地址：no-reply、退信（mailer-daemon）、系统通知……
# Machine sender addresses: no-reply, bounces (mailer-daemon), system notifications...
AUTOMATED_SENDERS = re.compile(r"(no-?reply|mailer-daemon|postmaster|bounce|notification)", re.I)

# 每串电邮对话（thread）一个 Agent，记住来回的内容和等待确认的动作。
# One agent per email thread, remembering the conversation and any action waiting for confirmation.
# 注意：存在记忆体里，程序重启就会忘记（之后可以改存数据库）。
# Note: this lives in memory and is lost when the program restarts (it could be moved to the database later).
agents_by_thread = {}


def say(text):
    # flush：在后端的背景线程里也马上印出来
    # flush: print immediately, even from the backend's background thread
    print(text, flush=True)


# ---------- ① 去信箱找信 / find mail in the inbox ----------
def start_epoch():
    """第一次启动的时间（Unix 秒数）。只处理这个时间之后收到的信，旧信一律不碰。
    The time of the first start (Unix seconds). Only mail received after it is handled; old mail is never touched.
    """
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))["start_epoch"]
    epoch = int(time.time())
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps({"start_epoch": epoch}), encoding="utf-8")
    say(f"第一次启动：只会处理 {time.strftime('%Y-%m-%d %H:%M', time.localtime(epoch))} 之后收到的信")
    return epoch


def search_query(company, since):
    """真的处理时用的 Gmail 搜索。
    The Gmail search used for real processing.

    {A B}         = A 或 B
    {A B}         = A or B
    to:           收件人写的是公司信箱
    to:           the recipient is the company inbox
    deliveredto:  真的送到公司信箱（别人寄来的信看这个；自己寄给自己的信没有，所以两个都要）
    deliveredto:  actually delivered to the company inbox (set on mail from others but not on mail to yourself, so both are needed)
    in:inbox      只看收件箱（不看寄件备份、垃圾邮件）
    in:inbox      inbox only (no sent mail, no spam)
    after:        第一次启动之后才收到的（Unix 秒数）
    after:        received after the first start (Unix seconds)
    -label:       还没有处理过的（处理过就会加上这三个标签之一）
    -label:       not handled yet (handled mail gets one of these three labels)
    """
    return (f"{{to:{company} deliveredto:{company}}} in:inbox after:{since} "
            f"-label:{REPLIED_LABEL} -label:{SKIPPED_LABEL} -label:{HANDOFF_LABEL}")


def recent_query(company, days):
    """--preview／--draft 看信用的：最近几天、不管有没有处理过。
    Used by --preview / --draft: the last few days, handled or not.
    """
    return f"{{to:{company} deliveredto:{company}}} in:inbox newer_than:{days}d"


# ---------- ② 过滤：哪些信不应该自动回 / filter: which mail must not get an auto-reply ----------
def skip_reason(msg, company):
    """不应该自动回的信，返回原因；可以交给 AI 的，返回 None。
    Returns the reason if the email must not get an auto-reply; None if it can go to the AI.

    一项一项检查，任何一项不过就跳过。宁可多跳过（交给同事），也不要乱回。
    Checks one by one and skips on any failure. Better to skip too much (leave it to staff) than to reply wrongly.
    """
    h = msg["headers"]
    if company.lower() not in (msg["delivered_to"] + " " + msg["to"]).lower():
        return "不是寄到公司信箱"
    if gmail.AI_HEADER.lower() in h:
        return "是我们自己寄出的信（确认信、验证码、AI 回信……）"
    if AUTOMATED_SENDERS.search(msg["from_address"]):
        return "机器寄件地址（no-reply／退信）"
    # Auto-Submitted：自动回复（例如"我在休假"）会带这个标头
    # Auto-Submitted: auto-replies (e.g. "I am on leave") carry this header
    if h.get("auto-submitted", "no").lower() != "no":
        return "自动回复的信"
    # Precedence: bulk、List-Unsubscribe（取消订阅连结）：电子报、广告群发信
    # Precedence: bulk, List-Unsubscribe (unsubscribe link): newsletters and bulk ads
    if h.get("precedence", "").lower() in {"bulk", "list", "junk"} or "list-unsubscribe" in h:
        return "电子报／群发信"
    if not msg["body"].strip():
        return "没有内文"
    return None


def email_to_text(msg):
    """把一封信变成交给 AI 的一则讯息：寄件人、主旨、内文。
    Turn an email into one message for the AI: sender, subject, body.
    """
    sender = msg["from_name"] or msg["from_address"]
    return f"寄件人：{sender} <{msg['from_address']}>\n主旨：{msg['subject']}\n\n{msg['body']}"


def with_signature(answer):
    """AI 有时会忘了署名 → 用代码补上，不靠 AI 记得。
    The AI sometimes forgets the signature → code adds it instead of relying on the AI.
    """
    return answer if SIGNATURE in answer else f"{answer.rstrip()}\n\n{SIGNATURE}"


# ---------- ③ 真的处理一封信 / really handle one email ----------
def reply(msg, dry_run):
    """交给 Agent 写回信，再寄出去。AI 出错就返回 False（这封信先不回，下一轮再试）。
    Have the agent write a reply and send it. Returns False on AI error (skip this email, try next round).
    """
    agent = agents_by_thread.setdefault(msg["thread_id"], CustomerServiceAgent(
        channel="email", customer_email=msg["from_address"], email_thread_id=msg["thread_id"]))
    result = agent.chat(email_to_text(msg))
    if result["answer"] == FALLBACK_ANSWER or any(step["tool"] == "error" for step in result["trace"]):
        say("    ⚠️ AI 出错或没有答案：这封信先不回、不加标签，下一轮再试")
        return False

    for step in result["trace"]:
        say(f"    🔧 {step['tool']} → {'；'.join(map(str, step['results'][:1]))}")
    answer = with_signature(result["answer"])
    say("    ---- 回信 ----")
    for line in answer.splitlines():
        say(f"    │ {line}")
    if dry_run:
        return True

    # 没有主旨的信 / email without a subject
    original = msg["subject"].strip() or "您的询问"
    subject = original if original.lower().startswith("re:") else f"Re: {original}"
    gmail.send_email(msg["from_address"], subject, answer, kind="auto-reply", thread_id=msg["thread_id"],
                     in_reply_to=msg["message_id"], references=msg["references"])
    gmail.add_label(msg["id"], REPLIED_LABEL, mark_read=True)
    return True


def process_message(msg, company, dry_run):
    """一封信走完全部检查，返回处理结果（一句话）。
    Run one email through every check and return the outcome (one sentence).
    """
    # 规则 7：这串对话已经转人工 → AI 不回，留给同事
    # Rule 7: the thread was handed to staff → the AI does not reply
    ticket = handoffs.open_ticket_for_thread(msg["thread_id"])
    if ticket:
        if not dry_run:
            gmail.add_label(msg["id"], HANDOFF_LABEL)
        return f"🙋 已转人工（工单 {ticket['ticket_code']}），AI 不回，留给同事"

    reason = skip_reason(msg, company)
    if reason:
        if not dry_run:
            gmail.add_label(msg["id"], SKIPPED_LABEL)
        return f"⏭️ 跳过：{reason}"

    if reply(msg, dry_run):
        return "📝 dry-run：回信写好了，没有寄出" if dry_run else "✅ 已回信"
    return "⚠️ AI 出错，下一轮再试"


def run_once(dry_run=False):
    """检查一轮：找新信 → 一封一封处理（旧的先处理）。
    One round: find new mail → handle each email (oldest first).
    """
    if dry_run:
        # 不寄信还不够：AI 用工具时会开工单、暂存预约 → 换上假世界，真的 Supabase 不会被写入
        # Not sending is not enough: the AI's tools open tickets and hold bookings → use the fake world so real Supabase is not written
        from evals.fake_world import FakeWorld
        FakeWorld().install()
    company = gmail.company_address()
    since = start_epoch()
    ids = gmail.search(search_query(company, since), max_results=MAX_PER_ROUND)
    say(f"[{time.strftime('%H:%M:%S')}] 找到 {len(ids)} 封新信" + ("（dry-run：不寄信、不加标签）" if dry_run else ""))

    # Gmail 是新的排前面 → 倒过来，旧的先回
    # Gmail lists newest first → reverse it so the oldest is answered first
    for message_id in reversed(ids):
        msg = gmail.get_message(message_id)
        say(f"  📩 {msg['from_address']}｜{msg['subject'] or '（没有主旨）'}")
        # Langfuse：同一串电邮 = 同一个 session，贴上 email 标签，和网页聊天分开
        # Langfuse: one email thread = one session, tagged "email" to keep it apart from web chat
        with propagate_attributes(session_id=f"email-{msg['thread_id']}", tags=["email"]):
            say(f"    {process_message(msg, company, dry_run)}")
    get_client().flush()


# ---------- ④ --preview：只看有哪些信 / --preview: just list the mail ----------
def preview(days):
    company = gmail.company_address()
    ids = gmail.search(recent_query(company, days), max_results=10)
    say(f"公司信箱：{company}（只读：不寄信、不标已读、不加标签）\n")
    if not ids:
        say(f"最近 {days} 天没有寄到公司信箱的信。")
        return
    will_handle = 0
    for i, message_id in enumerate(ids, 1):
        msg = gmail.get_message(message_id)
        reason = skip_reason(msg, company)
        will_handle += reason is None
        body = msg["body"].replace("\n", " ")
        say(f"[{i}] {f'⏭️ 跳过：{reason}' if reason else '✅ 会交给 AI'}")
        say(f"    寄件人：{msg['from_name']} <{msg['from_address']}>｜主旨：{msg['subject']}｜{msg['date']}")
        say(f"    内文：{body[:120]}{'……' if len(body) > 120 else ''}\n")
    say(f"共 {len(ids)} 封：{will_handle} 封会交给 AI，{len(ids) - will_handle} 封跳过。")


# ---------- ⑤ --draft：AI 试写回信（不寄，用假世界） / --draft: AI drafts replies (no sending, fake world) ----------
def draft(days):
    """每封信交给 Agent，印出"它打算怎么回"。
    Give each email to the agent and print how it would reply.

    ⚠️ 试写时 AI 还是会用工具：投诉、过敏会开工单，想预约会暂存……
    ⚠️ While drafting the AI still uses tools: complaints and allergies open tickets, booking requests get held...
       所以换上评估用的"假世界"：知识库检索是真的；工单、预约、日历、寄信全部是假的。
       so the evaluation "fake world" is used: knowledge base search is real; tickets, bookings, calendar and email are all fake.
    """
    # 只有试写才用到，放在这里 import（真的跑时不会载入假世界）
    # Only drafting needs it, so it is imported here (real runs never load the fake world)
    from evals.fake_world import FakeWorld
    world = FakeWorld()
    world.install()

    company = gmail.company_address()
    messages = [gmail.get_message(i) for i in reversed(gmail.search(recent_query(company, days), max_results=10))]
    say(f"公司信箱：{company}（试写：不寄信、不改信箱；工单和预约写进假数据库）\n")
    agents = {}
    for i, msg in enumerate(messages, 1):
        say("=" * 70)
        say(f"[{i}] 寄件人：{msg['from_address']}｜主旨：{msg['subject'] or '（没有主旨）'}")
        say(f"    内文：{msg['body'][:200]}")
        reason = skip_reason(msg, company)
        if reason:
            say(f"    ⏭️ 跳过：{reason}\n")
            continue
        agent = agents.setdefault(msg["thread_id"],
                                  CustomerServiceAgent(channel="email", customer_email=msg["from_address"]))
        with propagate_attributes(session_id=f"email-{msg['thread_id']}", tags=["email", "draft"]):
            result = agent.chat(email_to_text(msg))
        for step in result["trace"]:
            say(f"    🔧 {step['tool']} → {'；'.join(map(str, step['results'][:1]))}")
        say("    ---- AI 打算这样回 ----")
        for line in with_signature(result["answer"]).splitlines():
            say(f"    │ {line}")
        say("")
    tickets = world.handoff_rows()
    say("=" * 70)
    say(f"假数据库：开了 {len(tickets)} 张工单，{len(world.confirmed_bookings())} 笔预约。真的 Supabase 没有任何改变。")
    get_client().flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true", help="只看最近有哪些信")
    parser.add_argument("--draft", action="store_true", help="AI 试写回信，不寄")
    parser.add_argument("--days", type=int, default=7, help="--preview／--draft 看最近几天（预设 7 天）")
    parser.add_argument("--once", action="store_true", help="只处理一轮")
    parser.add_argument("--dry-run", action="store_true", help="只显示会怎么处理，不寄信、不加标签")
    args = parser.parse_args()

    if args.preview:
        return preview(args.days)
    if args.draft:
        return draft(args.days)
    if args.once:
        return run_once(args.dry_run)
    say(f"开始监听 {gmail.company_address()}，每 {POLL_SECONDS} 秒检查一次（Ctrl + C 停止）")
    while True:
        try:
            run_once(args.dry_run)
        # 网络断了之类的：等下一轮再试，不要整个停掉
        # Network down or similar: try again next round instead of stopping completely
        except Exception as error:
            say(f"⚠️ 这一轮出错，等下一轮再试：{type(error).__name__}: {error}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
