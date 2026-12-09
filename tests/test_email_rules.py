"""电邮渠道的规则（email_worker.py、integrations/gmail.py）：哪些信不回、引用的旧信要去掉
Email channel rules (email_worker.py, integrations/gmail.py): which mail gets no reply, and removing quoted old mail
"""

import email_worker
from integrations import gmail

COMPANY = "company@example.com"


def mail(**changes):
    msg = {"headers": {}, "delivered_to": COMPANY, "to": COMPANY, "from_address": "chen@example.com",
           "from_name": "陈小明", "subject": "询问", "body": "请问价格？"}
    msg.update(changes)
    return msg


def test_normal_customer_mail_is_answered():
    assert email_worker.skip_reason(mail(), COMPANY) is None


def test_skip_mail_that_should_not_get_ai_reply():
    assert email_worker.skip_reason(mail(delivered_to="me@example.com", to="me@example.com"), COMPANY)
    assert email_worker.skip_reason(mail(from_address="no-reply@shop.com"), COMPANY)
    assert email_worker.skip_reason(mail(headers={"auto-submitted": "auto-replied"}), COMPANY)
    assert email_worker.skip_reason(mail(headers={"list-unsubscribe": "<x>"}), COMPANY)
    assert email_worker.skip_reason(mail(headers={gmail.AI_HEADER.lower(): "1"}), COMPANY)
    assert email_worker.skip_reason(mail(body="  "), COMPANY)


def test_quoted_old_mail_is_removed():
    text = "好的，谢谢\n\n陈小明 <chen@example.com> 于 2026年11月15日 写道：\n> 旧的内容"
    assert gmail._strip_quoted(text) == "好的，谢谢"
    assert gmail._strip_quoted("新问题\nOn Mon, Nov 16 Glow wrote:\n> old") == "新问题"


def test_signature_is_added_once():
    signed = email_worker.with_signature("您好")
    assert signed.endswith(email_worker.SIGNATURE)
    assert email_worker.with_signature(signed) == signed
