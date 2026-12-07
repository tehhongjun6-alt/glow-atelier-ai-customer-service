"""第 9 课：AI 回答的最后检查（护栏）

AI 写好回答之后、交给顾客之前，用代码再检查一次。

第 5 部分：说谎检测——AI 说"已转人工"，就一定要真的有工单（check_handoff_claim）
    原本项目实测发生过：AI 说「我已为您安排转接」「已经为您建立了一份工单」，
    却根本没有调用 request_human_handoff，后台什么都没有。顾客以为有人会联络他，结果没人知道。
    prompt 规则 19 已经写了"工具成功前不准说"，但 prompt 只是"拜托"，这里用代码保证。

    检查到"说了但没开"时：
    - 顾客在对话里给过电话或电邮 → 代码补开一张工单，把真的工单编号写进回答
    - 顾客没给过联系方式 → 开不了工单（同事找不到顾客），在回答后面更正，请顾客提供联系方式

原本项目只在电邮渠道有这个检查（email_worker.py），网页聊天没有。
学习版放在 Agent 循环的最后，所有渠道都会经过。

第 6 部分：工单编号检查（check_ticket_codes）——回答里的 HO-XXXXXX 一定要是真的开出来的

Agent 只要调用 check()，两个检查会依序跑。
"""

import logging
import re

from handoff import handoffs
from tools import PHONE_IN_TEXT

log = logging.getLogger("glow.guards")

# "已经…转接／工单／转交／转给／安排…同事"：AI 说自己已经转人工的各种说法
# [^。！？\n]{0,10} = 中间可以夹最多 10 个字，但不能跨过句号（避免把两句话凑在一起）
CLAIMS_HANDOFF = re.compile(r"已(经)?[^。！？\n]{0,10}(工单|转接|转交|转给|安排[^。！？\n]{0,6}同事)")
EMAIL_IN_TEXT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def handoff_succeeded(trace):
    """这一轮有没有成功开工单：trace 里有 request_human_handoff，而且结果是 🙋 工单。"""
    return any(step["tool"] == "request_human_handoff" and step["results"] and step["results"][0].startswith("🙋")
               for step in trace)


def _contact_from(transcript):
    """从顾客说过的话里找联系方式（先找电话，再找电邮）。找不到返回 None。"""
    customer_text = " ".join(line["text"] for line in transcript if line["role"] == "customer")
    phones = PHONE_IN_TEXT.findall(customer_text)
    if phones:
        return phones[-1].strip()            # 用最新说的那个
    emails = EMAIL_IN_TEXT.findall(customer_text)
    return emails[-1] if emails else None


def check_handoff_claim(agent, answer, trace):
    """说谎检测。返回要交给顾客的回答（没问题就原样返回）。"""
    if handoff_succeeded(trace) or not CLAIMS_HANDOFF.search(answer):
        return answer                        # 有真的开工单，或根本没说转人工 → 没问题

    log.warning("AI 说已转人工，但这一轮没有成功开工单。回答：%s", answer[:100])
    transcript = agent.transcript()
    contact = _contact_from(transcript)

    if not contact:
        # 没有联系方式 → 开不了工单。老实更正，不让顾客白等
        trace.append({"tool": "guard", "args": {}, "results": ["⚠️ AI 说已转人工但没开工单，也没有联系方式 → 已更正"]})
        return (answer + "\n\n（更正：刚才还没有真正转给同事。如果需要同事联络您，"
                         "请提供您的电话或电邮，我马上帮您转。）")

    # 有联系方式 → 代码补开工单
    result = handoffs.create_handoff(
        reason="other",
        summary="AI 告诉顾客已转人工，但没有真的开工单，由系统自动补开。请看对话内容判断顾客需要什么。",
        contact=contact,
        conversation=transcript,
        channel=getattr(agent, "channel", "chat"),
        email_thread_id=getattr(agent, "email_thread_id", None),
    )
    if not result.get("success"):
        trace.append({"tool": "guard", "args": {}, "results": [f"⚠️ 系统补开工单失败：{result.get('error')}"]})
        return answer + "\n\n（更正：系统暂时没办法建立工单，请直接联系我们的门市同事。）"

    code = result["handoff"]["ticket_code"]
    trace.append({"tool": "guard", "args": {}, "results": [f"🛡️ AI 说已转人工但没开工单 → 系统补开 {code}"]})
    return answer + f"\n\n（工单编号：{code}，同事会尽快通过 {contact} 联络您。）"


# ---------- 第 6 部分：工单编号检查 ----------
# AI 回答里出现的工单编号，一定要是"真的"：这段对话里真的开出来的，或顾客自己提到的。
# AI 可能编一个假编号、或抄错一个字，顾客拿着错的编号去问，同事会查不到。
TICKET_CODE = re.compile(r"HO-[A-Z0-9]{4,8}", re.IGNORECASE)


def _codes_in_trace(trace):
    """这一轮工具结果里真的出现过的工单编号（🙋 开工单成功、🛡️ 系统补开）。"""
    return {code.upper() for step in trace for line in step["results"] for code in TICKET_CODE.findall(line)}


def check_ticket_codes(agent, answer, trace):
    """工单编号检查。返回要交给顾客的回答（没问题就原样返回）。"""
    agent.ticket_codes |= _codes_in_trace(trace)                 # 记住这段对话开过的工单
    customer_text = " ".join(line["text"] for line in agent.transcript() if line["role"] == "customer")
    allowed = agent.ticket_codes | {c.upper() for c in TICKET_CODE.findall(customer_text)}   # 顾客自己提到的也算

    fake = [c for c in TICKET_CODE.findall(answer) if c.upper() not in allowed]
    if not fake:
        return answer

    log.warning("AI 回答里有不是真的工单编号：%s（真的：%s）", fake, sorted(agent.ticket_codes))
    new_this_turn = sorted(_codes_in_trace(trace))
    if len(new_this_turn) == 1:
        # 这一轮刚好开了一张 → AI 应该是抄错了，直接换成真的
        real = new_this_turn[0]
        for code in fake:
            answer = answer.replace(code, real)
        trace.append({"tool": "guard", "args": {}, "results": [f"🛡️ 工单编号写错 {fake} → 改成真的 {real}"]})
        return answer

    # 不知道哪一张才对（或根本没开工单）→ 拿掉假编号，老实更正
    for code in fake:
        answer = answer.replace(code, "（编号见下方）")
    trace.append({"tool": "guard", "args": {}, "results": [f"⚠️ AI 编了工单编号 {fake} → 已拿掉"]})
    if agent.ticket_codes:
        return answer + f"\n\n（更正：您的工单编号是 {'、'.join(sorted(agent.ticket_codes))}。）"
    return answer + "\n\n（更正：刚才提到的工单编号不正确，目前还没有建立工单。如果需要同事联络您，请提供电话或电邮。）"


def check(agent, answer, trace):
    """所有检查，依序跑一遍。先说谎检测（可能会补开工单），再检查编号（补开的编号也算真的）。"""
    answer = check_handoff_claim(agent, answer, trace)
    answer = check_ticket_codes(agent, answer, trace)
    return answer
