"""工单通知机器人（integrations/telegram.py + handoffs.notify_staff）
Ticket notice bot (integrations/telegram.py + handoffs.notify_staff)
"""

from handoff import handoffs
from integrations import telegram

# 先把"真的 send"存起来：其他测试的假世界（FakeWorld.install）会把 telegram.send 换成假的，
# Keep the real send first: other tests' fake world (FakeWorld.install) replaces telegram.send with a fake
# 而且换了不会换回来；测试是在所有测试档 import 完之后才开始跑，所以这里拿到的一定是真的
# and never puts it back; tests only start after every test file is imported, so this is always the real one
REAL_SEND = telegram.send


def test_mask_hides_email_and_phone():
    assert telegram.mask("chen.demo@example.com / 012-888 6666") == "ch***@example.com / 012-***6666"


def test_not_configured_sends_nothing():
    assert telegram.configured() is False
    assert REAL_SEND("hi") is False


def test_new_ticket_notifies_staff(world):
    result = handoffs.create_handoff("complaint", "顾客不满意", "0128886666",
                                     customer_name="陈小明", booking_code="GA-ABC123", channel="telegram")
    assert result["success"]
    assert len(world.telegram) == 1
    notice = world.telegram[0]
    assert result["handoff"]["ticket_code"] in notice
    assert "渠道：Telegram" in notice and "GA-ABC123" in notice


def test_same_email_thread_notifies_once(world):
    for summary in ("第一封", "第二封"):
        handoffs.create_handoff("other", summary, "x@example.com", channel="email", email_thread_id="t1")
    assert len(world.telegram) == 1


def test_failed_ticket_does_not_notify(world):
    assert not handoffs.create_handoff("other", "没有联系方式", "")["success"]
    assert world.telegram == []
