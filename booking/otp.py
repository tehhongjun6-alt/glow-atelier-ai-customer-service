"""改期、取消前的验证码（OTP，One-Time Password，一次性密码）
Verification code before rescheduling or cancelling (OTP, one-time password)

为什么要有？
Why is it needed?
    只要"预约编号 + 手机号码"就能取消的话，知道这两样的人（例如看过对方确认信的家人、同事）
    If "booking code + phone number" were enough, anyone who knows both (e.g. family or coworkers who saw the confirmation email)
    就能取消别人的预约。验证码寄到"预约时登记的电邮"，只有那个信箱的主人收得到。
    could cancel someone else's booking. The code goes to the booking's email, which only its owner can read.

流程（先「确认」，再验证码）：
Flow (「确认」 first, then the code):
    第 1 句  顾客："我要取消 GA-XXXXXX，电话 012……"  → AI 暂存，请顾客输入「确认」
    Message 1  customer: "cancel GA-XXXXXX, phone 012..."  → the AI stages it and asks for 「确认」
    第 2 句  顾客："确认"                              → 这时才产生验证码、寄出去
    Message 2  customer: "确认"                          → only now is a code created and sent
    第 3 句  顾客："482913"                            → 核对验证码，对了才真的取消
    Message 3  customer: "482913"                        → the code is checked; cancel only if correct
    顾客真的要取消才寄验证码：随便问问的不会浪费"每天 5 封"的额度。
    Codes are only sent when the customer really wants to cancel, so casual questions do not use up the "5 emails a day" limit.

规则：
Rules:
- 6 位数字，10 分钟内有效
- 6 digits, valid for 10 minutes
- 最多输错 5 次，超过就作废，要重新申请
- At most 5 wrong tries; after that it is void and must be requested again
- 只存验证码的"哈希值"（hash），不存原本的数字：就算记录被看到，也看不出验证码
- Only the code's hash is stored, never the digits: even if the record is seen, the code cannot be read
- 和通知信共用"每个电邮每天最多 5 封"的上限（防止被拿来轰炸别人的信箱）
- Shares the "5 emails per address per day" limit with notifications (so it cannot be used to flood someone's inbox)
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
    Turn what the customer typed into a standard 6-digit code, so a correct code is not rejected:
    - 全角数字（中文输入法）：４８２９１３ → 482913
    - Full-width digits (Chinese keyboards): ４８２９１３ → 482913
    - 中间的空格、横线：482 913、482-913 → 482913
    - Spaces or dashes in between: 482 913, 482-913 → 482913
    - 开头的 0 被吃掉（AI 当成数字传进来）：12345 → 012345
    - A lost leading 0 (the AI passed it as a number): 12345 → 012345
    整理后还是要和原本的 6 位数完全一样才算对，所以不会降低安全性。
    It must still match the original 6 digits exactly, so security is not weakened.
    """
    # \D = 不是数字的字元 / \D = any non-digit character
    digits = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(code or "")))
    return digits.zfill(6) if 0 < len(digits) <= 6 else digits


def _hash(code):
    """哈希 = 绞肉机：482913 → 一串 64 个字的乱码。乱码变不回 482913。
    A hash is a meat grinder: 482913 → a 64-character scramble that cannot be turned back into 482913.
    """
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
    Create a code and send it. Returns (record, None) on success, (None, reason) on failure.

    记录里只有哈希值、过期时间、错了几次；验证码本身寄出去就忘掉，程序里不留。
    The record only holds the hash, the expiry time and the wrong-try count; the code itself is forgotten once sent.
    """
    if not notifications._allow(address):
        return None, "这个电邮今天收到的系统信太多了，暂时不能再寄验证码"
    # secrets 是专门给密码、验证码用的随机数（random 的数字猜得出规律，不能用）
    # secrets gives random numbers meant for passwords and codes (random is predictable and must not be used)
    # 000000–999999，不够 6 位前面补 0 / 000000–999999, padded with leading zeros
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        _send(address, code)
    except Exception as error:
        return None, f"验证码寄送失败：{error}"
    return {"hash": _hash(code), "expires_at": rules.now() + timedelta(minutes=VALID_MINUTES), "attempts": 0}, None


def check(record, code):
    """核对验证码。正确返回 None；不对返回原因："expired"／"too_many_attempts"／"wrong_code"。
    Check a code. Returns None if correct, otherwise "expired", "too_many_attempts" or "wrong_code".
    """
    if rules.now() > record["expires_at"]:
        return "expired"
    if record["attempts"] >= MAX_ATTEMPTS:
        return "too_many_attempts"
    # 先算次数，再比对 / count the try first, then compare
    record["attempts"] += 1
    # 把顾客给的号码也"绞"一次，和存起来的比对。
    # Hash the customer's code the same way and compare it with the stored hash.
    # compare_digest：不管前几位对不对，比较花的时间都一样，避免被人量时间一位一位猜出来
    # compare_digest takes the same time however many digits match, so timing cannot reveal the code digit by digit
    if not hmac.compare_digest(_hash(normalize(code)), record["hash"]):
        return "too_many_attempts" if record["attempts"] >= MAX_ATTEMPTS else "wrong_code"
    return None
