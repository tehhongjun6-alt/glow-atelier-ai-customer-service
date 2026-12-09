"""工单通知机器人：开了新的转人工工单，马上传 Telegram 给员工
Ticket notice bot: when a new handoff ticket opens, staff get a Telegram message right away

为什么用 Telegram？免费、手机马上响、不用另外架服务器。
Why Telegram? It is free, phones ring immediately, and no extra server is needed.

设定（在 .env，自己填，不要上传）：
Setup (in .env, filled in yourself, never uploaded):
    TELEGRAM_BOT_TOKEN=...   在 Telegram 找 @BotFather 建机器人拿到
    TELEGRAM_BOT_TOKEN=...   from creating a bot with @BotFather on Telegram
    TELEGRAM_CHAT_ID=...     要收通知的人（员工）的 chat id
    TELEGRAM_CHAT_ID=...     the chat id of the staff member who receives notices
没设定的话：什么都不送，程序照常运行（测试、别人的电脑都不受影响）。
If not set: nothing is sent and the program runs as usual (tests and other computers are unaffected).

注意：这个机器人只"送"通知给员工，不收讯息。顾客聊天用的是另一个机器人（telegram_bot.py）。
Note: this bot only sends notices to staff and never receives messages. Customers chat with a separate bot (telegram_bot.py).

安全和稳定：
Safety and stability:
- 在背景线程送出：Telegram 慢或连不上，也不会拖慢顾客的聊天
- Sent from a background thread: a slow or unreachable Telegram never slows down customer chats
- 电话、电邮先遮蔽再送（Telegram 是外部服务，不送完整个资）
- Phone numbers and emails are masked first (Telegram is an outside service, so full personal data is not sent)
- 送失败只写一行 log，不会因为通知失败让开工单失败
- A failed send only writes one log line; a failed notice never makes the ticket fail
"""

import atexit
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
log = logging.getLogger("glow.telegram")

# Telegram 一则讯息上限 4096 字，太长的只送前面
# Telegram allows 4096 characters per message; longer text is cut to the start
MAX_LENGTH = 1000
EMAIL = re.compile(r"([\w.+-]{1,2})[\w.+-]*@([\w-]+\.[\w.-]+)")
PHONE = re.compile(r"(?<!\d)(\+?6?0\d{2})[\d -]{3,8}(\d{4})(?!\d)")

# 排队等着送的通知
# Notices waiting to be sent
_outbox = queue.Queue()
# 负责送的背景线程（第一次要送时才开）
# The background thread that sends them (started on the first send)
_worker = None
_worker_lock = threading.Lock()


def configured():
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def mask(text):
    """遮蔽电邮和马来西亚手机号码：chen.demo@example.com → ch***@example.com，012-888 6666 → 012-***6666
    Mask emails and Malaysian mobile numbers: chen.demo@example.com → ch***@example.com, 012-888 6666 → 012-***6666
    """
    text = EMAIL.sub(r"\1***@\2", text)
    return PHONE.sub(r"\1-***\2", text)


def _post(text):
    """真的送出去（Telegram Bot API 的 sendMessage）。
    Actually send it (sendMessage in the Telegram Bot API).
    """
    url = f"https://api.telegram.org/bot{os.getenv('TELEGRAM_BOT_TOKEN')}/sendMessage"
    body = json.dumps({"chat_id": os.getenv("TELEGRAM_CHAT_ID"), "text": text,
                       "disable_web_page_preview": True}).encode()
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status == 200


def _run():
    while True:
        text = _outbox.get()
        try:
            _post(text)
        # 只记错误种类，不记网址（网址里有 token）
        # Log only the error type, never the URL (it contains the token)
        except Exception as error:
            log.warning("Telegram 通知送不出去：%s", type(error).__name__)
        finally:
            _outbox.task_done()


def flush(timeout=10):
    """等排队中的通知送完（最多 timeout 秒）。
    Wait for queued notices to be sent (at most timeout seconds).
    像 email_worker.py --once 这种跑完就结束的程序，背景线程会被直接停掉，通知可能还没送出去 → 结束前先等。
    Programs that exit when done, like email_worker.py --once, kill the background thread before notices go out → wait before exiting.
    """
    deadline = time.monotonic() + timeout
    while _outbox.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.1)


def send(text):
    """排进背景送出，马上返回。没有设定 Telegram 就什么都不做。返回 True = 已排进去。
    Queue the notice for background sending and return at once. Does nothing if Telegram is not set up. True = queued.
    """
    global _worker
    if not configured():
        return False
    with _worker_lock:
        if _worker is None:
            _worker = threading.Thread(target=_run, name="telegram", daemon=True)
            _worker.start()
            atexit.register(flush)
    _outbox.put(mask(text)[:MAX_LENGTH])
    return True
