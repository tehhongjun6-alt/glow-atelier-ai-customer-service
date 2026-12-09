"""转人工工单（handoff/handoffs.py）：状态只能照顺序往前走
Handoff tickets (handoff/handoffs.py): status only moves forward in order
"""

from handoff import handoffs


def open_ticket():
    return handoffs.create_handoff("complaint", "顾客不满意", "0128886666")["handoff"]["ticket_code"]


def test_ticket_goes_processing_accepted_resolved(world):
    code = open_ticket()
    assert handoffs.accept(code, "Amy")["handoff"]["status"] == "accepted"
    assert handoffs.resolve(code, "已联络")["handoff"]["status"] == "resolved"


def test_cannot_skip_or_go_back(world):
    code = open_ticket()
    # 还没接受就不能处理完毕
    # Cannot be resolved before it is accepted
    assert not handoffs.resolve(code)["success"]
    handoffs.accept(code, "Amy")
    # 已经被接受，不能再接受一次
    # Already accepted, cannot be accepted again
    assert not handoffs.accept(code, "Ben")["success"]


def test_unknown_reason_becomes_other(world):
    assert handoffs.create_handoff("random", "摘要", "0128886666")["handoff"]["reason"] == "other"


def test_needs_contact_and_summary(world):
    assert not handoffs.create_handoff("other", "摘要", "")["success"]
    assert not handoffs.create_handoff("other", "  ", "0128886666")["success"]
