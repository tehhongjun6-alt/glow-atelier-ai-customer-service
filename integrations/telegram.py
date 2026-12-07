"""第 13 课第 1 批：工单通知机器人——开了新的转人工工单，马上传 Telegram 给员工

为什么用 Telegram？免费、手机马上响、不用另外架服务器。

设定（在 .env，自己填，不要上传）：
    TELEGRAM_BOT_TOKEN=...   在 Telegram 找 @BotFather 建机器人拿到
    TELEGRAM_CHAT_ID=...     要收通知的人（员工）的 chat id
没设定的话：什么都不送，程序照常运行（测试、别人的电脑都不受影响）。

注意：这个机器人只"送"通知给员工，不收讯息。顾客聊天用的是另一个机器人（第 2 批）。

安全和稳定：
- 在背景线程送出：Telegram 慢或连不上，也不会拖慢顾客的聊天
- 电话、电邮先遮蔽再送（Telegram 是外部服务，不送完整个资）
- 送失败只写一行 log，不会因为通知失败让开工单失败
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

MAX_LENGTH = 1000   # Telegram 一则讯息上限 4096 字，太长的只送前面
EMAIL = re.compile(r"([\w.+-]{1,2})[\w.+-]*@([\w-]+\.[\w.-]+)")
PHONE = re.compile(r"(?<!\d)(\+?6?0\d{2})[\d -]{3,8}(\d{4})(?!\d)")

_outbox = queue.Queue()   # 排队等着送的通知
_worker = None            # 负责送的背景线程（第一次要送时才开）
_worker_lock = threading.Lock()


def configured():
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def mask(text):
    """遮蔽电邮和马来西亚手机号码：chen.demo@example.com → ch***@example.com，012-888 6666 → 012-***6666"""
    text = EMAIL.sub(r"\1***@\2", text)
    return PHONE.sub(r"\1-***\2", text)


def _post(text):
    """真的送出去（Telegram Bot API 的 sendMessage）。"""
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
        except Exception as error:   # 只记错误种类，不记网址（网址里有 token）
            log.warning("Telegram 通知送不出去：%s", type(error).__name__)
        finally:
            _outbox.task_done()


def flush(timeout=10):
    """等排队中的通知送完（最多 timeout 秒）。
    像 email_worker.py --once 这种跑完就结束的程序，背景线程会被直接停掉，通知可能还没送出去 → 结束前先等。"""
    deadline = time.monotonic() + timeout
    while _outbox.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.1)


def send(text):
    """排进背景送出，马上返回。没有设定 Telegram 就什么都不做。返回 True = 已排进去。"""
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
