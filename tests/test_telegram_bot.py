"""客服机器人（telegram_bot.py）：假的 AI、假的 Telegram，只测处理规则
Support bot (telegram_bot.py): fake AI, fake Telegram, only the handling rules are tested
"""

import pytest

import telegram_bot as tb
from ratelimit import RateLimiter


class FakeAgent:
    count = 0

    def __init__(self):
        FakeAgent.count += 1
        self.number = FakeAgent.count

    def chat(self, text):
        return {"answer": f"agent{self.number}:{text}"}


@pytest.fixture
def bot(monkeypatch):
    FakeAgent.count = 0
    sent = []
    monkeypatch.setattr(tb, "call", lambda method, http_timeout=10, **p: sent.append((method, p)) or {})
    monkeypatch.setattr(tb, "chat_limiter", RateLimiter(8, 60, 300))
    b = tb.SupportBot(agent_factory=FakeAgent)
    b.sent = sent
    return b


def update(update_id, chat_id, text=None, chat_type="private", **extra):
    message = {"chat": {"id": chat_id, "type": chat_type}, **extra}
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


def test_start_shows_welcome(bot):
    assert bot.handle_update(update(1, 111, "/start")) == (111, tb.WELCOME)


def test_same_person_keeps_one_conversation(bot):
    bot.handle_update(update(1, 111, "你好"))
    assert bot.handle_update(update(2, 111, "价格"))[1] == "agent1:价格"
    # 另一个人 → 另一个对话
    # Another person → another conversation
    assert bot.handle_update(update(3, 222, "你好"))[1] == "agent2:你好"


def test_reset_starts_new_conversation(bot):
    bot.handle_update(update(1, 111, "你好"))
    assert bot.handle_update(update(2, 111, "/reset"))[1] == tb.RESET_DONE
    assert bot.handle_update(update(3, 111, "hi"))[1] == "agent2:hi"


def test_sticker_asks_for_text(bot):
    assert bot.handle_update(update(1, 111, sticker={})) == (111, tb.TEXT_ONLY)


def test_group_and_non_message_are_ignored(bot):
    assert bot.handle_update(update(1, -999, "hi", chat_type="group")) is None
    assert bot.handle_update({"update_id": 2, "edited_message": {}}) is None


def test_rate_limit_per_telegram_account(bot):
    answers = [bot.handle_update(update(i, 333, "x"))[1] for i in range(9)]
    assert "太快" in answers[-1]


def test_ai_error_gives_apology(bot, monkeypatch):
    monkeypatch.setattr(FakeAgent, "chat", lambda self, text: 1 / 0)
    assert bot.handle_update(update(1, 444, "hi")) == (444, tb.ERROR_ANSWER)


def test_run_once_moves_offset_and_splits_long_answer(bot, monkeypatch):
    monkeypatch.setattr(FakeAgent, "chat", lambda self, text: {"answer": "好" * 9000})
    monkeypatch.setattr(tb, "get_updates", lambda offset, timeout=25: [update(50, 555, "长")])
    assert bot.run_once() == 1
    # 下次不会再拿到同一则
    # The same message is not fetched again next time
    assert bot.offset == 51
    # 9000 字切成 3 则
    # 9000 characters are split into 3 messages
    assert sum(1 for method, _ in bot.sent if method == "sendMessage") == 3


def test_cannot_start_without_token(bot):
    with pytest.raises(RuntimeError, match="TELEGRAM_SUPPORT_BOT_TOKEN"):
        bot.start()
