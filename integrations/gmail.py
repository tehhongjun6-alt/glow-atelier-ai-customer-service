"""第 7 课：Gmail：寄信 ＋ 第 12 课：读信

用公司专用的 Gmail 帐号（glowatelier.demo@gmail.com），和 Google Calendar 是同一个帐号、同一张通行证。
所以这里跟 google_calendar.py 一样：跟 google_auth.py 拿通行证，再去 Gmail 办事。

第 7 课：寄信（send_email）
第 12 课第 1 批：读信（search、get_message）—— 只读，不会标已读、不会加标签、不会删信
第 12 课第 3 批：回信（同一串对话）、加标签、标已读
"""

import base64
import html
import os
import re
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from pathlib import Path

from dotenv import load_dotenv
from googleapiclient.discovery import build

from integrations.google_auth import get_credentials

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

COMPANY_NAME = "Glow Atelier 光研美学"
# 我们寄出的每一封信都加这个标头。之后做 Email 自动回复时，看到它就知道是自己寄的，不会自己回自己
AI_HEADER = "X-Glow-AI"

_service = None


def get_service():
    """建立 Gmail 的连线（第一次用到才建，之后重复用同一个）。"""
    global _service
    if _service is None:
        _service = build("gmail", "v1", credentials=get_credentials(), cache_discovery=False)
    return _service


def company_address():
    """公司收信地址（.env 的 GMAIL_COMPANY_ADDRESS）。顾客按"回复"，信会寄到这里。"""
    value = os.getenv("GMAIL_COMPANY_ADDRESS", "").strip()
    if "@" not in value:
        raise RuntimeError("请在 .env 设定 GMAIL_COMPANY_ADDRESS（公司专用 Gmail）")
    return value


def send_email(to, subject, body, kind="notice", thread_id=None, in_reply_to=None, references=None):
    """寄一封纯文字信，返回 Gmail 的信件 ID。

    一封信 = 信封（寄件人、收件人、主旨……）+ 内文。
    Gmail API 要的是"整封信转成文字后，再用 base64 编码"的格式。

    第 12 课：回信时要带上 thread_id、In-Reply-To、References，
    Gmail（和顾客的信件 App）才会把回信放在同一串对话里，而不是变成一封新信。
    """
    msg = EmailMessage()
    msg["To"] = to
    # 寄件人显示成"Glow Atelier 光研美学 <公司信箱>"
    msg["From"] = formataddr((COMPANY_NAME, get_service().users().getProfile(userId="me").execute()["emailAddress"]))
    msg["Reply-To"] = company_address()
    msg["Subject"] = subject
    msg[AI_HEADER] = kind
    if in_reply_to:   # 回信：说明"我是在回哪一封"
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = f"{references} {in_reply_to}".strip() if references else in_reply_to
    msg.set_content(body)

    payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        payload["threadId"] = thread_id
    sent = get_service().users().messages().send(userId="me", body=payload).execute()
    return sent["id"]


# ---------- 第 12 课：读信（只读） ----------
def search(query, max_results=10):
    """用 Gmail 的搜索语法找信（和 Gmail 网页上方的搜索框一样），返回信件 ID 清单。

    只拿到 ID，还没打开信。Gmail API 预设不搜垃圾邮件和垃圾桶。
    """
    result = get_service().users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    return [m["id"] for m in result.get("messages", [])]


def _decode(data):
    """Gmail 把内文用 base64 编码（变成一串英文字母数字），这里解回中文字。"""
    return base64.urlsafe_b64decode(data.encode()).decode("utf-8", errors="replace")


def _find_body(part, mime):
    """一封信可能分好几层（纯文字版、HTML 版、附件……），一层一层往下找指定格式的内文。"""
    if part.get("mimeType") == mime and part.get("body", {}).get("data"):
        return _decode(part["body"]["data"])
    for sub in part.get("parts", []) or []:
        found = _find_body(sub, mime)
        if found:
            return found
    return None


def _strip_quoted(text):
    """去掉回信里引用的旧内容（"> ……"、"On … wrote:"、"在 … 写道："之后的部分）。

    顾客回信时，信件 App 会把之前的整串对话附在下面。不去掉的话，AI 会把旧信当成新的问题。
    """
    # 引用开头那一行，常常是"名字 <地址> 于 2026年11月15日 写道："，开头是名字，所以看"结尾"
    quote_start = re.compile(r"(wrote:|写道[:：])\s*$|^\s*On .+wrote:|-----Original Message-----")
    lines = []
    for line in text.splitlines():
        if quote_start.search(line):
            break
        if line.strip().startswith(">"):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def get_message(message_id):
    """打开一封信，整理成 dict：寄件人、主旨、内文（去掉引用）、标头。

    用 messages().get 读信，不会把信标成已读（Gmail 网页上还是粗体）。
    """
    msg = get_service().users().messages().get(userId="me", id=message_id, format="full").execute()
    # 标头（header）= 信封上的资料：寄件人、收件人、主旨、日期……名字统一变小写，比较好找
    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}

    body = _find_body(msg["payload"], "text/plain")
    if body is None:   # 只有 HTML 版的信：拿掉 <标签>，只留文字
        html_body = _find_body(msg["payload"], "text/html") or ""
        body = html.unescape(re.sub(r"<[^>]+>", " ", html_body))

    name, address = parseaddr(headers.get("from", ""))   # "陈小明 <chen@example.com>" → 名字、地址
    return {
        "id": message_id,
        "thread_id": msg["threadId"],          # 同一串来回的信，thread_id 一样（之后回信要用）
        "from_name": name,
        "from_address": address.lower(),
        "to": headers.get("to", ""),
        "delivered_to": headers.get("delivered-to", ""),
        "subject": headers.get("subject", ""),
        "date": headers.get("date", ""),
        "message_id": headers.get("message-id"),   # 这封信的"身分证号码"，回信时放进 In-Reply-To
        "references": headers.get("references"),   # 这串对话之前每一封的号码
        "headers": headers,
        "body": _strip_quoted(body)[:4000],   # 太长的信只取前 4000 字
        "label_ids": msg.get("labelIds", []),
    }


# ---------- 第 12 课第 3 批：标签（记住哪些信处理过） ----------
def label_id(name):
    """找出标签的 ID，没有就建一个（第一次用时会在 Gmail 左边多一个标签）。"""
    service = get_service()
    for label in service.users().labels().list(userId="me").execute().get("labels", []):
        if label["name"] == name:
            return label["id"]
    return service.users().labels().create(userId="me", body={"name": name}).execute()["id"]


def add_label(message_id, label, mark_read=False):
    """替一封信加标签；mark_read=True 顺便标成已读（拿掉 UNREAD）。"""
    body = {"addLabelIds": [label_id(label)]}
    if mark_read:
        body["removeLabelIds"] = ["UNREAD"]
    get_service().users().messages().modify(userId="me", id=message_id, body=body).execute()
