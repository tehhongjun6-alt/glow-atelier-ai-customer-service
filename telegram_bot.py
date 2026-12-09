"""客服机器人：顾客在 Telegram 传讯息，就是在跟 AI 客服聊天
Support bot: customers message it on Telegram to chat with the AI customer service

和"工单通知机器人"（integrations/telegram.py）是两个不同的机器人：
It is a different bot from the ticket notice bot (integrations/telegram.py):
    通知机器人：只传给员工，不收讯息            → TELEGRAM_BOT_TOKEN
    Notice bot: only sends to staff, never receives  → TELEGRAM_BOT_TOKEN
    客服机器人：任何人都能传讯息给它，AI 来回答  → TELEGRAM_SUPPORT_BOT_TOKEN（在 .env，自己填）
    Support bot: anyone can message it, the AI answers → TELEGRAM_SUPPORT_BOT_TOKEN (in .env, filled in yourself)

怎么收到顾客的讯息（long polling，长轮询）：
How customer messages arrive (long polling):
    后端问 Telegram："有没有新讯息？没有的话，我等你最多 25 秒。"
    The backend asks Telegram: "Any new messages? If not, I will wait up to 25 seconds."
    → 有人传讯息，Telegram 马上回答（所以顾客几乎不用等）
    → When someone sends a message, Telegram answers at once (so customers barely wait)
    → 25 秒都没人传，Telegram 回"没有"，后端再问一次
    → If nobody sends anything for 25 seconds, Telegram says "none" and the backend asks again
    一直只有一个请求在等，不像"每秒问一次"那样浪费。
    Only one request is ever waiting, unlike the waste of asking every second.
    另一种做法是 webhook（Telegram 主动打电话给后端），但后端要有公开的 https 网址，本机做不到。
    The alternative is a webhook (Telegram calls the backend), but that needs a public https URL, which a local machine does not have.

    每则讯息有编号（update_id）。下次问的时候带 offset = 最后编号 + 1，
    Each message has a number (update_id). The next request sends offset = last number + 1,
    等于告诉 Telegram"这些我处理过了"，它就不会再给一次。
    which tells Telegram "these are handled", so they are not sent again.

每个 Telegram 帐号（chat_id）有自己的 Agent（自己的对话记忆），和网页的 session_id 一样。
Each Telegram account (chat_id) has its own agent (its own conversation memory), just like a web session_id.
后端重启 → 记忆清空（和网页一样）。
A backend restart → memory is cleared (same as the web).

安全规则：
Safety rules:
    - 只回私人对话；被拉进群组不回（群组里谁都能看到顾客的资料）
    - Only private chats get replies; groups are ignored (anyone in a group could see customer data)
    - 使用次数限制和网页共用（ratelimit.py）：每个 Telegram 帐号每分钟 8 则、每天 60 则；全站每天 300 则一起算
    - Rate limits are shared with the web (ratelimit.py): 8 per minute and 60 per day per Telegram account; the 300-per-day site total counts both
    - 只看得懂文字；贴图、照片、语音会请顾客打字
    - Text only; for stickers, photos or voice the customer is asked to type
    - Telegram 不会告诉我们顾客的电话、电邮 → 预约、转人工时 AI 会问（prompts.CHANNEL_NOTES["telegram"]）
    - Telegram does not give us the customer's phone or email → the AI asks when booking or handing off (prompts.CHANNEL_NOTES["telegram"])

两种开法（不要同时开，Telegram 规定同一个机器人一次只能有一个人在问，另一个会收到 409 Conflict）：
Two ways to run it (never both: Telegram allows one poller per bot, the other gets 409 Conflict):
    1. 网页「Telegram」分页按「开」（api.py → bot.start()），预设是关
    1. Press "on" in the web "Telegram" tab (api.py → bot.start()); off by default
    2. 终端机：python telegram_bot.py   （Ctrl+C 停止，测试用）
    2. Terminal: python telegram_bot.py   (Ctrl+C to stop, for testing)

限制：讯息是一则一则处理的（同时有 3 个人传，第 3 个人要等前两个答完）。顾客多的话要改成同时处理。
Limitation: messages are handled one at a time (with 3 senders, the third waits for the first two). Many customers would need parallel handling.
"""

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langfuse import propagate_attributes

from booking import rules
from deepseek import CustomerServiceAgent
from ratelimit import chat_limiter

load_dotenv(Path(__file__).resolve().parent / ".env")
log = logging.getLogger("glow.telegram_bot")

# 每次问 Telegram 最多等几秒（long polling）
# How long each Telegram request may wait (long polling)
POLL_TIMEOUT = 25
# 出错（网络断了）等几秒再试
# Seconds to wait before retrying after an error (e.g. network down)
RETRY_SECONDS = 5
# Telegram 一则讯息上限 4096 字，太长的答案切成几则
# Telegram allows 4096 characters per message; longer answers are split
MAX_LENGTH = 4000
# 顾客一则讯息最多看前 2000 字（和网页一样）
# Only the first 2000 characters of a customer message are read (same as the web)
MAX_MESSAGE = 2000

WELCOME = (
    "您好！这里是 Glow Atelier 光研美学的 AI 客服 😊\n"
    "可以问我护理项目、价格、营业时间，也可以帮您预约、改期、取消。\n"
    "想重新开始对话，传 /reset 就可以。"
)
RESET_DONE = "好的，已经开始新的对话。请问有什么可以帮您？"
TEXT_ONLY = "不好意思，我目前只看得懂文字讯息，请直接打字告诉我您的问题 🙏"
ERROR_ANSWER = "不好意思，系统暂时没办法回答，请稍后再试，或直接联系我们的门市同事。"


def configured():
    return bool(os.getenv("TELEGRAM_SUPPORT_BOT_TOKEN"))


def call(method, http_timeout=10, **params):
    """调用 Telegram Bot API。成功返回 result，失败丢出 RuntimeError（错误讯息不会带 token）。
    Call the Telegram Bot API. Returns result on success, raises RuntimeError on failure (the message never contains the token).
    http_timeout = 我们最多等几秒（不能叫 timeout：getUpdates 自己也有一个叫 timeout 的参数，会撞名）。
    http_timeout = how long we wait (it cannot be called timeout: getUpdates has its own timeout parameter and the names would clash).
    """
    token = os.getenv("TELEGRAM_SUPPORT_BOT_TOKEN")
    if not token:
        raise RuntimeError("还没设定 TELEGRAM_SUPPORT_BOT_TOKEN（.env）")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=http_timeout) as response:
            body = json.loads(response.read())
    # Telegram 拒绝（token 错 401、同时有两个人在问 409……）
    # Telegram refused (401 for a wrong token, 409 when two pollers run at once...)
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("description", "")
        except Exception:
            detail = ""
        raise RuntimeError(f"Telegram 回 {error.code} {detail}".strip()) from None
    if not body.get("ok"):
        raise RuntimeError(f"Telegram 拒绝：{body.get('description', '')}")
    return body["result"]


def send_message(chat_id, text):
    """传讯息给顾客。纯文字（不用 Markdown 格式，AI 写的星号不会让 Telegram 出错）；太长就切成几则。
    Send a message to the customer. Plain text (no Markdown, so asterisks from the AI cannot break it); long text is split.
    """
    text = text.strip() or ERROR_ANSWER
    for start in range(0, len(text), MAX_LENGTH):
        call("sendMessage", chat_id=chat_id, text=text[start:start + MAX_LENGTH],
             disable_web_page_preview=True)


def get_updates(offset, timeout=POLL_TIMEOUT):
    """long polling：有新讯息马上返回；没有的话最多等 timeout 秒，返回空清单。
    Long polling: returns as soon as there are new messages; otherwise waits up to timeout seconds and returns an empty list.
    """
    params = {"timeout": timeout, "allowed_updates": ["message"]}
    if offset is not None:
        params["offset"] = offset
    # 网络要等得比 Telegram 久一点
    # The network wait must be a little longer than Telegram's
    return call("getUpdates", http_timeout=timeout + 10, **params)


class SupportBot:
    """客服机器人：开关、每个顾客的 Agent、处理每一则讯息。
    The support bot: the on/off switch, one agent per customer, handling each message.
    """

    def __init__(self, agent_factory=None):
        self.agent_factory = agent_factory or (lambda: CustomerServiceAgent(channel="telegram"))
        # chat_id → 这位顾客的 Agent
        # chat_id → this customer's agent
        self.agents = {}
        # 下次要从哪一则开始拿
        # Which message to fetch from next time
        self.offset = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        # 机器人的帐号（@xxx_bot），第一次查过就记住
        # The bot's username (@xxx_bot), remembered after the first lookup
        self.username = None
        # 上次成功问过 Telegram 的时间
        # The time of the last successful Telegram request
        self.last_check = None
        self.last_error = None
        # 这次开着的时候回了几则
        # How many messages were answered while switched on
        self.handled = 0

    # ---------- 处理一则讯息 / handle one message ----------
    def reply_for(self, chat_id, text):
        """顾客传来一句话 → 要回什么（纯逻辑，不碰网络，方便测试）。
        A customer message → what to reply (pure logic, no network, easy to test).
        """
        # 群组里指令会长这样：/start@xxx_bot
        # In groups, commands look like this: /start@xxx_bot
        command = text.strip().split("@")[0].lower()
        if command == "/start":
            self.agents.pop(chat_id, None)
            return WELCOME
        if command == "/reset":
            self.agents.pop(chat_id, None)
            return RESET_DONE

        # 使用次数限制：和网页共用同一个计数器（全站每天 300 则一起算），key 前面加 telegram: 和 IP 分开
        # Rate limit: shares the web's counter (the 300-per-day site total counts both); the key starts with telegram: to keep it apart from IPs
        limited = chat_limiter.check(f"telegram:{chat_id}")
        if limited:
            return limited

        # 第一次传讯息的顾客 → 给他一个新的 Agent
        # A customer's first message → give them a new agent
        if chat_id not in self.agents:
            self.agents[chat_id] = self.agent_factory()
        agent = self.agents[chat_id]
        # Langfuse：同一个 Telegram 帐号的对话排在同一个 session
        # Langfuse: conversations from one Telegram account go into one session
        with propagate_attributes(session_id=f"telegram-{chat_id}", tags=["telegram"]):
            return agent.chat(text[:MAX_MESSAGE])["answer"]

    def handle_update(self, update):
        """处理 Telegram 给的一个 update。返回 (chat_id, 回覆)；不用回的返回 None。
        Handle one update from Telegram. Returns (chat_id, reply), or None when no reply is needed.
        """
        message = update.get("message")
        if not message:
            return None
        chat = message.get("chat", {})
        # 群组、频道 → 不回
        # Groups and channels → no reply
        if chat.get("type") != "private":
            return None
        chat_id = chat["id"]
        text = message.get("text")
        if not text:
            return chat_id, TEXT_ONLY
        try:
            # 顾客会看到"正在输入……"
            # The customer sees "typing..."
            call("sendChatAction", chat_id=chat_id, action="typing")
        except RuntimeError:
            # 显示不了"正在输入"不要紧，照样回答
            # Failing to show "typing" does not matter; answer anyway
            pass
        try:
            return chat_id, self.reply_for(chat_id, text)
        except Exception:
            log.exception("Telegram 回答出错（chat %s）", chat_id)
            return chat_id, ERROR_ANSWER

    def run_once(self):
        """问一次 Telegram，把拿到的讯息全部回完。返回处理了几则。
        Ask Telegram once and answer every message received. Returns how many were handled.
        """
        updates = get_updates(self.offset)
        for update in updates:
            # 先记下来：就算回覆失败，也不会一直重复回同一则
            # Record it first: even if the reply fails, the same message is not answered again and again
            self.offset = update["update_id"] + 1
            result = self.handle_update(update)
            if result:
                send_message(*result)
                self.handled += 1
        self.last_check = datetime.now(rules.TIMEZONE)
        self.last_error = None
        return len(updates)

    # ---------- 开关（网页「Telegram」分页） / on-off switch (web "Telegram" tab) ----------
    @property
    def running(self):
        with self._lock:
            return self._thread is not None and not self._stop.is_set()

    def start(self):
        if not configured():
            raise RuntimeError("还没设定 TELEGRAM_SUPPORT_BOT_TOKEN（.env）")
        with self._lock:
            self._stop.clear()
            # 已经有线程（例如刚按关、还在等 Telegram）就沿用，不开第二个
            # If a thread already exists (e.g. just switched off, still waiting on Telegram), reuse it instead of starting a second one
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="telegram-bot", daemon=True)
                self._thread.start()
                print("Telegram 客服机器人：开启", flush=True)

    def stop(self):
        """按「关」：最多等 POLL_TIMEOUT 秒（正在等 Telegram 的那一次）才真的停。
        Switching off: it really stops within POLL_TIMEOUT seconds (after the Telegram request in progress).
        那段时间收到的讯息不会处理，留给下次打开。
        Messages arriving in that time are not handled; they wait for the next time it is switched on.
        """
        with self._lock:
            if self._thread is not None and not self._stop.is_set():
                print("Telegram 客服机器人：关闭", flush=True)
            self._stop.set()

    def _loop(self):
        while True:
            with self._lock:
                if self._stop.is_set():
                    self._thread = None
                    return
            try:
                self.run_once()
            # 网络断了、token 错了……等一下再试，不要整个停掉
            # Network down, wrong token... wait and retry instead of stopping completely
            except Exception as error:
                self.last_error = str(error)
                log.warning("Telegram 客服机器人出错，%s 秒后再试：%s", RETRY_SECONDS, error)
                self._stop.wait(RETRY_SECONDS)

    def status(self):
        """给网页「Telegram」分页看的状态。
        Status for the web "Telegram" tab.
        """
        if configured() and not self.username:
            try:
                self.username = call("getMe")["username"]
            except RuntimeError as error:
                self.last_error = str(error)
        return {
            "running": self.running,
            "configured": configured(),
            "username": self.username,
            "chats": len(self.agents),
            "handled": self.handled,
            "last_check": self.last_check.strftime("%Y-%m-%d %H:%M:%S") if self.last_check else None,
            "last_error": self.last_error,
        }


bot = SupportBot()


if __name__ == "__main__":
    # 终端机测试：一直跑，直到按 Ctrl+C（不要和网页的开关同时开）
    # Terminal test: runs until Ctrl+C (do not use together with the web switch)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    print(f"Telegram 客服机器人 @{call('getMe')['username']} 开始收讯息（Ctrl+C 停止）", flush=True)
    try:
        while True:
            try:
                bot.run_once()
            except RuntimeError as error:
                print(f"出错：{error}", flush=True)
                threading.Event().wait(RETRY_SECONDS)
    except KeyboardInterrupt:
        print("已停止", flush=True)
