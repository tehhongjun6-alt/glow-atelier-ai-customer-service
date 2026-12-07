"""第 8 课：改期、取消前的验证码（OTP，One-Time Password，一次性密码）

为什么要有？
    只要"预约编号 + 手机号码"就能取消的话，知道这两样的人（例如看过对方确认信的家人、同事）
    就能取消别人的预约。验证码寄到"预约时登记的电邮"，只有那个信箱的主人收得到。

学习版的流程（做法 B：先「确认」，再验证码）：
    第 1 句  顾客："我要取消 GA-XXXXXX，电话 012……"  → AI 暂存，请顾客输入「确认」
    第 2 句  顾客："确认"                              → 这时才产生验证码、寄出去
    第 3 句  顾客："482913"                            → 核对验证码，对了才真的取消
    顾客真的要取消才寄验证码：随便问问的不会浪费"每天 5 封"的额度。

规则：
- 6 位数字，10 分钟内有效
- 最多输错 5 次，超过就作废，要重新申请
- 只存验证码的"哈希值"（hash），不存原本的数字：就算记录被看到，也看不出验证码
- 和通知信共用"每个电邮每天最多 5 封"的上限（防止被拿来轰炸别人的信箱）
"""

import hashlib
import hmac
import re
import secrets
import unicodedata
from datetime import timedelta

from booking import notifications, rules
from integrations import gmail

VALID_MINUTES = 10
MAX_ATTEMPTS = 5


def normalize(code):
    """把顾客打的验证码整理成标准的 6 位数，避免"明明对却被判错"：
    - 全角数字（中文输入法）：４８２９１３ → 482913
    - 中间的空格、横线：482 913、482-913 → 482913
    - 开头的 0 被吃掉（AI 当成数字传进来）：12345 → 012345
    整理后还是要和原本的 6 位数完全一样才算对，所以不会降低安全性。
    """
    digits = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(code or "")))   # \D = 不是数字的字元
    return digits.zfill(6) if 0 < len(digits) <= 6 else digits


def _hash(code):
    """哈希 = 绞肉机：482913 → 一串 64 个字的乱码。乱码变不回 482913。"""
    return hashlib.sha256(code.encode()).hexdigest()


def _send(address, code):
    subject = f"【Glow Atelier】验证码 {code}"
    body = (
        f"您好，\n\n您正在申请改期或取消预约，验证码是：\n\n    {code}\n\n"
        f"请在 {VALID_MINUTES} 分钟内把验证码告诉客服。\n"
        "如果这不是您本人操作，请忽略这封信，您的预约不会被改动。"
        + notifications.FOOTER
    )
    gmail.send_email(address, subject, body, kind="otp")


def issue(address):
    """产生验证码并寄出。成功返回 (记录, None)；失败返回 (None, 原因)。

    记录里只有哈希值、过期时间、错了几次；验证码本身寄出去就忘掉，程序里不留。
    """
    if not notifications._allow(address):
        return None, "这个电邮今天收到的系统信太多了，暂时不能再寄验证码"
    # secrets 是专门给密码、验证码用的随机数（random 的数字猜得出规律，不能用）
    code = f"{secrets.randbelow(1_000_000):06d}"     # 000000–999999，不够 6 位前面补 0
    try:
        _send(address, code)
    except Exception as error:
        return None, f"验证码寄送失败：{error}"
    return {"hash": _hash(code), "expires_at": rules.now() + timedelta(minutes=VALID_MINUTES), "attempts": 0}, None


def check(record, code):
    """核对验证码。正确返回 None；不对返回原因："expired"／"too_many_attempts"／"wrong_code"。"""
    if rules.now() > record["expires_at"]:
        return "expired"
    if record["attempts"] >= MAX_ATTEMPTS:
        return "too_many_attempts"
    record["attempts"] += 1                       # 先算次数，再比对
    # 把顾客给的号码也"绞"一次，和存起来的比对。
    # compare_digest：不管前几位对不对，比较花的时间都一样，避免被人量时间一位一位猜出来
    if not hmac.compare_digest(_hash(normalize(code)), record["hash"]):
        return "too_many_attempts" if record["attempts"] >= MAX_ATTEMPTS else "wrong_code"
    return None
