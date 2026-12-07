"""第 6 课：两段式确认（Human-in-the-loop）＋ 第 8 课：验证码（OTP）

不可逆的动作（预约、取消、改期），要顾客亲手输入「确认」才执行。
取消和改期还要多一关：寄到预约登记电邮的 6 位数验证码。

新预约的流程：
    顾客："我叫陈小明，电话……"
    AI → request_booking(...)    只检查、暂存，什么都不写，返回摘要
    AI："帮您预约 12/8（星期二）15:00 的半永久雾眉……请输入「确认」两个字完成预约。"
    ─────────────── 等顾客回覆（新的一轮）───────────────
    顾客："确认"
    AI → confirm_action()        代码检查通过，这时才真正写进 Supabase

取消、改期的流程（做法 B：先「确认」，再验证码）：
    顾客："我要取消 GA-XXXXXX，电话 012……"
    AI → request_cancel(...)     核对编号和电话、暂存，请顾客输入「确认」
    顾客："确认"
    AI → confirm_action()        检查通过 → 这时才寄验证码（还没取消）
    顾客："482913"
    AI → confirm_action(otp_code="482913")   核对验证码 → 对了才真的取消

confirm() 用代码检查，任何一项不通过就拒绝，AI 怎么说都没用：
    1. 是不是新的一轮：同一轮暂存又确认 = 顾客根本还没看到摘要（AI 偷跑）
    2. 顾客最新一句是不是「确认」两个字（标点、空格不算）
       → "好""OK""可以"都不行。"顾客有没有同意"由代码判断，不交给 AI 猜
    3. 暂存有没有超过 10 分钟：太久了时段可能已经被订走，作废，要重新申请
    取消再加：
    4. 验证码要是顾客自己在最新一句打的（AI 不能自己编一个号码）
    5. 验证码对不对、过期没有、错了几次（booking/otp.py）

成功之后（第 7–8 课）：寄通知信给顾客。
    寄信失败不影响结果（资料已经存好了），只是告诉 AI confirmation_email_sent=False，
    AI 就不会跟顾客说"确认信已寄出"。

为什么不只靠 prompt 写"先问顾客确认"？
    原本项目测试时，AI 真的在同一轮里 request 完马上 confirm（等于没问顾客就订了）。
    prompt 只是"拜托"AI，代码才是"规定"。
"""

import logging
import re
import time

from booking import bookings, notifications, otp

CONFIRM_WORD = "确认"     # 顾客要输入的暗号
PENDING_MINUTES = 10      # 暂存多久后作废

# 动作种类 → 顾客确认后要执行的函数（加新动作，只要在这里多加一行，confirm() 不用改）
COMMITS = {
    "booking": bookings.commit_booking,
    "cancel": bookings.commit_cancel,           # 第 8 课
    "reschedule": bookings.commit_reschedule,   # 第 8 课
}
ACTION_NAMES = {"booking": "预约", "cancel": "取消", "reschedule": "改期"}

log = logging.getLogger("glow.actions")


def _only_words(text):
    """去掉标点符号和空格：'确认。' '确认！' ' 确认 ' → '确认'。
    \\W 是"不是文字也不是数字的字元"，中文、英文、数字会留下来，。！?, 和空格会被拿掉。"""
    return re.sub(r"[\W_]+", "", text or "")


class ActionGate:
    """每位顾客（每个 Agent）一个：记录现在是第几轮、顾客最新一句话，以及等待确认的动作。"""

    def __init__(self):
        self.turn = 0
        self.last_message = ""   # 顾客最新一句话（confirm 要比对「确认」和验证码）
        # 等待确认的动作：{"kind", "payload", "summary", "turn", "staged_at",
        #                  "otp_email"（要验证码才填）, "otp"（寄出后的记录）, "otp_turn"（第几轮寄出的）}
        self.pending = None

    def new_turn(self, message):
        """顾客发了一则新讯息。"""
        self.turn += 1
        self.last_message = message

    def stage(self, kind, payload, summary, otp_email=None):
        """暂存一个动作。新的会取代旧的（例如顾客说"改成 4 点"，AI 重新 request 一次）。

        otp_email：要验证码的动作（取消、改期）填预约登记的电邮；顾客输入「确认」后，验证码会寄到这里。
        """
        self.pending = {"kind": kind, "payload": payload, "summary": summary,
                        "turn": self.turn, "staged_at": time.time(), "otp_email": otp_email, "otp": None}
        name = ACTION_NAMES[kind]
        next_step = (f"把 summary 整理给顾客看，请顾客输入「{CONFIRM_WORD}」两个字完成{name}"
                     f"（{PENDING_MINUTES} 分钟内有效）。顾客输入「{CONFIRM_WORD}」之后，才调用 confirm_action。")
        if otp_email:
            next_step += "顾客输入「确认」后，系统会寄 6 位数验证码到预约登记的电邮，还要顾客提供验证码才会真的执行。"
        # 直接在工具结果里告诉 AI 下一步该做什么（比只写在 prompt 里更不容易忘）
        return {"success": True, "status": "waiting_for_customer_confirmation", "summary": summary, "next_step": next_step}

    def confirm(self, otp_code=None):
        """AI 说顾客同意了：用代码再检查一次，全部通过才执行暂存的动作。"""
        if not self.pending:
            return {"success": False, "error": "没有等待确认的动作，请先用 request_booking／request_cancel／request_reschedule"}
        if self.pending["otp"] is None:
            return self._check_confirm_word()
        return self._check_otp(otp_code)

    # ---------- 第一关：顾客输入「确认」 ----------
    def _check_confirm_word(self):
        # 检查 3：超过 10 分钟 → 作废
        if time.time() - self.pending["staged_at"] > PENDING_MINUTES * 60:
            self.pending = None
            return {"success": False,
                    "error": f"暂存已超过 {PENDING_MINUTES} 分钟，已经作废（时段可能被别人订走了）。"
                             "请告诉顾客，并重新申请一次（预约要先用 check_availability 查空档）。"}

        # 检查 1：同一轮 → 顾客还没看到摘要
        if self.pending["turn"] == self.turn:
            return {"success": False,
                    "error": f"顾客还没有回覆。先把摘要给顾客看，请他输入「{CONFIRM_WORD}」，等他下一则讯息再调用 confirm_action。"}

        # 检查 2：顾客最新一句一定要是「确认」两个字
        if _only_words(self.last_message) != CONFIRM_WORD:
            # 暂存不删掉：顾客重新输入「确认」还是可以（10 分钟内）
            return {"success": False,
                    "error": f"顾客最新一则讯息不是「{CONFIRM_WORD}」，所以还不能执行。"
                             f"如果顾客是想同意（例如打了「好」「OK」或打错字），请他只输入「{CONFIRM_WORD}」两个字；"
                             "如果顾客说不要或想修改，就照顾客的意思处理，不要调用 confirm_action。"}

        # 不用验证码的（新预约）→ 直接执行
        if not self.pending["otp_email"]:
            return self._commit()

        # 要验证码的（取消、改期）→ 这时才寄验证码
        record, error = otp.issue(self.pending["otp_email"])
        if error:
            log.error("验证码寄送失败：%s", error)
            self.pending = None
            return {"success": False, "needs_staff": True,
                    "error": "验证码暂时寄不出去，没办法在线上完成。请建议顾客联系门市同事。"}
        self.pending["otp"] = record
        self.pending["otp_turn"] = self.turn
        sent_to = bookings._mask_email(self.pending["otp_email"])
        return {"success": True, "status": "waiting_for_otp", "otp_sent_to": sent_to,
                "next_step": f"验证码已寄到 {sent_to}（{otp.VALID_MINUTES} 分钟内有效）。请顾客输入信里的 6 位数验证码，"
                             "顾客给了验证码，才调用 confirm_action(otp_code=验证码)。验证码只能由顾客提供，绝对不能自己编。"}

    # ---------- 第二关：顾客输入验证码 ----------
    def _check_otp(self, otp_code):
        if self.pending["otp_turn"] == self.turn:
            return {"success": False, "error": "验证码刚寄出，顾客还没回覆。请等顾客输入验证码。"}
        if not otp_code:
            return {"success": False, "error": "还需要顾客信里的 6 位数验证码，请顾客提供后再调用 confirm_action(otp_code=...)。"}

        # 检查 4：验证码一定要是顾客自己在最新一句打的（原本项目测试时，AI 真的自己编过数字）
        if otp.normalize(otp_code) != otp.normalize(self.last_message):
            return {"success": False,
                    "error": "这个验证码不是顾客在最新一则讯息里打的。验证码只能由顾客提供，请顾客直接输入信里的 6 位数验证码。"}

        # 检查 5：验证码对不对
        problem = otp.check(self.pending["otp"], otp_code)
        if problem == "wrong_code":
            # 把"还剩几次"直接告诉 AI：AI 看不到代码，不给数字它只能自己猜
            left = otp.MAX_ATTEMPTS - self.pending["otp"]["attempts"]
            return {"success": False, "attempts_left": left,
                    "error": f"验证码不对，还可以再试 {left} 次。请顾客再看一次信里的 6 位数验证码。"}
        if problem:   # 过期或错太多次：作废，要重新申请
            self.pending = None
            why = "验证码已经过期" if problem == "expired" else "验证码错太多次"
            return {"success": False, "error": f"{why}，这次的申请已作废。要继续的话，请重新申请一次（会再寄新的验证码）。"}
        return self._commit()

    # ---------- 全部通过：真的执行 ----------
    def _commit(self):
        pending, self.pending = self.pending, None   # 先清掉，同一个动作不会被执行两次
        result = COMMITS[pending["kind"]](pending["payload"])
        result["action"] = pending["kind"]

        # 第 7–8 课：成功 → 寄通知信（预约成功／已取消／已改期）
        result["confirmation_email_sent"] = False
        if result.get("success"):
            sent, error = notifications.send_for(pending["kind"], result)
            result["confirmation_email_sent"] = sent
            if error:
                # 没寄出的原因只写进日志；AI 只需要知道"没寄出"
                log.warning("通知信没寄出：%s", error)
        return result
