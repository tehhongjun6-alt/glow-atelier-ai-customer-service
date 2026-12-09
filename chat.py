"""在终端里和客服 Agent 聊天
Chat with the customer service agent in the terminal

聊天模型是 DeepSeek（deepseek.py）。.env 要填 DEEPSEEK_API_KEY。
The chat model is DeepSeek (deepseek.py). DEEPSEEK_API_KEY must be set in .env.

用法（在项目文件夹里）：
Usage (from the project folder):
    .venv/Scripts/python.exe -X utf8 chat.py
输入 exit 离开。
Type exit to quit.
"""

import uuid

from langfuse import get_client, propagate_attributes

from deepseek import MODEL, CustomerServiceAgent


def main():
    agent = CustomerServiceAgent()
    # Langfuse：这次终端机对话的编号，每一题都贴上
    # Langfuse: an ID for this terminal conversation, attached to every question
    session_id = f"terminal-{uuid.uuid4().hex[:8]}"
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
            # First show which tools the AI used (the agent's "thinking process")
            for step in result["trace"]:
                print(f"   🔍 {step['tool']}({step['args'].get('query', '')}) → {', '.join(step['results'][:3])}")
            print(f"\n客服：{result['answer']}\n")
    finally:
        # Langfuse 是在背景"排队、批量"送出记录的。终端机程序一结束，排队箱里还没送的就会不见，
        # Langfuse sends records in the background in batches. When a terminal program exits, anything still queued is lost,
        # 所以离开前叫它把箱子清空送出（后端服务器一直开着，不用这一步）
        # so flush the queue before leaving (the backend server keeps running and does not need this)
        get_client().flush()


if __name__ == "__main__":
    main()
