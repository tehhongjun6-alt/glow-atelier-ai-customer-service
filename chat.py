"""在终端里和客服 Agent 聊天

聊天模型是 DeepSeek（deepseek.py）。.env 要填 DEEPSEEK_API_KEY。

用法（在 AI Customer Service 1 资料夹里）：
    "../AI Customer Service/.venv/Scripts/python.exe" -X utf8 chat.py
输入 exit 离开。
"""

import uuid

from langfuse import get_client, propagate_attributes

from deepseek import MODEL, CustomerServiceAgent


def main():
    agent = CustomerServiceAgent()
    session_id = f"terminal-{uuid.uuid4().hex[:8]}"   # Langfuse：这次终端机对话的编号，每一题都贴上
    print(f"Glow Atelier 光研美学 客服（DeepSeek：{MODEL}）。输入 exit 离开。\n")

    try:
        while True:
            message = input("你：").strip()
            if message.lower() in {"exit", "quit"}:
                break
            if not message:
                continue

            with propagate_attributes(session_id=session_id, tags=["terminal"]):
                result = agent.chat(message)

            # 先显示 AI 用了哪些工具（看得到 Agent 的"思考过程"）
            for step in result["trace"]:
                print(f"   🔍 {step['tool']}({step['args'].get('query', '')}) → {', '.join(step['results'][:3])}")
            print(f"\n客服：{result['answer']}\n")
    finally:
        # Langfuse 是在背景"排队、批量"送出记录的。终端机程序一结束，排队箱里还没送的就会不见，
        # 所以离开前叫它把箱子清空送出（后端服务器一直开着，不用这一步）
        get_client().flush()


if __name__ == "__main__":
    main()
