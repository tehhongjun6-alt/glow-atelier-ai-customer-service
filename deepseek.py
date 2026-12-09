"""客服 Agent（DeepSeek）
Customer service agent (DeepSeek)

Agent 循环（Agent Loop）：
Agent loop:

    顾客讯息 / customer message
       ↓
    ┌─► 交给 DeepSeek（附上 prompt + 工具说明书 + 对话记录）
    │   send to DeepSeek (with prompt + tool definitions + conversation history)
    │      ↓
    │   DeepSeek 决定：直接回答？还是先用工具？
    │   DeepSeek decides: answer now, or use a tool first?
    │      ├─ 直接回答 → 结束，把答案给顾客
    │      │  answer → done, give the answer to the customer
    │      └─ 要用工具 → 我们执行工具（例如查知识库）
    │         use a tool → we run the tool (e.g. search the knowledge base)
    │                      ↓
    └────────────── 把工具结果交回给 DeepSeek
                    send the tool result back to DeepSeek

"Agent" = AI 自己决定下一步：要不要查、查什么、查不到要不要换个说法再查。
"Agent" = the AI decides the next step itself: whether to search, what to search, and whether to retry with other words.
我们的代码只负责"照它说的做，再把结果交回去"。
Our code only "does what it asks and hands the result back".

DeepSeek 用的是 OpenAI 格式（用 OpenAI 的套件，只要把 base_url 换成 DeepSeek 的网址）：
DeepSeek uses the OpenAI format (the OpenAI package works, just point base_url at DeepSeek):
    系统设定 prompt     对话记录第一则 {"role": "system", ...}
    system prompt       first message in the history {"role": "system", ...}
    工具说明书          {"type": "function", "function": {...}}（写在 tools.py）
    tool definitions    {"type": "function", "function": {...}} (in tools.py)
    对话记录            普通字典 {"role": "user", "content": "..."}
    history             plain dicts {"role": "user", "content": "..."}
    AI 要用工具         message.tool_calls（每个有 id）
    AI wants a tool     message.tool_calls (each has an id)
    工具参数            一段 JSON 文字，要自己 json.loads
    tool arguments      a JSON string; parse it with json.loads
    工具结果交回去      {"role": "tool", "tool_call_id": id, ...}
    tool result back    {"role": "tool", "tool_call_id": id, ...}
Qwen、Kimi、OpenRouter……也都是这个格式。
Qwen, Kimi, OpenRouter... all use this same format.

只有聊天用 DeepSeek；知识库搜索的 embedding 还是 Gemini（rag/embeddings.py）。
Only chat uses DeepSeek; knowledge base embeddings still use Gemini (rag/embeddings.py).
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import openai
from dotenv import load_dotenv
from langfuse import get_client, observe
from openai import OpenAI

import guards
from actions import ActionGate
from booking import rules
from prompts import CHANNEL_NOTES, SYSTEM_PROMPT
from tools import TOOL_FUNCTIONS, TOOLS

load_dotenv(Path(__file__).resolve().parent / ".env")

# 网址和模型名字从 .env 读：换平台、换模型只要改 .env，不用改代码
# The URL and model name come from .env: switching platform or model only needs .env, not code
#   DeepSeek 官方：不用填，用下面的预设值
#   Official DeepSeek: leave empty, the defaults below are used
#   第三方平台（中转站）：填平台给的网址和平台上的模型名字，例如
#   Third-party platform (relay): fill in its URL and model name, for example
#     DEEPSEEK_BASE_URL=https://平台网址/v1
#     DEEPSEEK_MODEL=deepseek-v4.1-flash-1017
BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "").strip() or "https://api.deepseek.com"
# flash／chat 这一档：快、便宜、支援工具调用
# The flash / chat tier: fast, cheap, supports tool calling
MODEL = os.getenv("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"
MAX_STEPS = 5
TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")
WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
FALLBACK_ANSWER = "不好意思，系统暂时没办法回答这个问题，请稍后再试，或直接联系我们的门市同事。"

# ① 连接模型：用 OpenAI 的套件，但网址指向 DeepSeek
# ① Connect to the model: the OpenAI package, pointed at DeepSeek
#    .env 还没填 DEEPSEEK_API_KEY 时用一个假值：程序照样能启动，真的问 AI 时才会收到 401（key 不对）
#    Without DEEPSEEK_API_KEY in .env a placeholder is used: the app still starts, and only a real AI call gets 401
client = OpenAI(api_key=os.getenv("DEEPSEEK_API_KEY") or "not-set", base_url=BASE_URL)


def _report_usage(usage):
    """告诉 Langfuse 这次用了哪个模型、几个 token（@observe 自己不知道，要我们说）。
    Tell Langfuse which model and how many tokens were used (@observe cannot know this by itself).
    Langfuse 会照模型名字和 token 数算出花了多少钱。
    Langfuse uses the model name and token counts to calculate the cost.
    """
    if usage:
        get_client().update_current_generation(model=MODEL, usage_details={
            "input": usage.prompt_tokens or 0, "output": usage.completion_tokens or 0})


def date_table(now, days=14):
    """未来 14 天的日期表：几号、星期几、有没有营业。
    A table of the next 14 days: date, weekday, open or closed.

    LLM 不擅长算日期（测试时把"下星期一"算成 11-17，其实是星期二），
    LLMs are bad at date arithmetic (in testing "next Monday" became 11-17, which is a Tuesday),
    所以由代码先算好，AI 照着看，不用自己算。
    so code works it out first and the AI just reads it.
    """
    lines = []
    for i in range(days):
        day = now + timedelta(days=i)
        label = {0: "今天", 1: "明天", 2: "后天"}.get(i, "")
        # 星期一、公共假期 → 返回原因；有营业 → None
        # Monday or public holiday → returns the reason; open → None
        closed = rules.closed_reason(day)
        status = "休息" if closed else "营业"
        lines.append(f"{day:%Y-%m-%d} {WEEKDAYS[day.weekday()]} {label} {status}".replace("  ", " "))
    return "\n".join(lines)


def system_prompt(channel_note=""):
    """prompt + 渠道规则 + 现在时间 + 日期表。OpenAI 格式里，它是对话记录的第一则。
    Prompt + channel rules + current time + date table. In the OpenAI format it is the first message.

    channel_note：网页聊天、电邮、Telegram 的写法不一样（例如电邮要纯文字、要署名），见 prompts.CHANNEL_NOTES。
    channel_note: web chat, email and Telegram are written differently (e.g. email is plain text with a signature), see prompts.CHANNEL_NOTES.

    附上"现在时间"：AI 自己不知道今天几号，顾客问"今天有开吗""明天"会答错。
    The current time is included: the AI does not know today's date, so "are you open today" or "tomorrow" would be wrong.
    """
    now = datetime.now(TIMEZONE)
    clock = (f"\n## 现在时间\n{now:%Y-%m-%d} {WEEKDAYS[now.weekday()]} {now:%H:%M}（吉隆坡时间）\n"
             f"\n## 未来 14 天的日期（照这张表，不要自己算日期）\n{date_table(now)}\n")
    return {"role": "system", "content": SYSTEM_PROMPT + channel_note + clock}


class CustomerServiceAgent:
    """一位顾客 = 一个 Agent，记住这位顾客的对话（短期记忆）。
    One customer = one agent, which remembers this customer's conversation (short-term memory).
    """

    def __init__(self, channel="chat", customer_email=None, email_thread_id=None):
        # 渠道："chat"（网页聊天）、"email"（电邮）、"telegram"
        # Channel: "chat" (web chat), "email", or "telegram"
        self.channel = channel
        # 这个渠道的写法规则，每次问 AI 都附上
        # This channel's writing rules, sent with every AI request
        self.channel_note = CHANNEL_NOTES[channel]
        # 电邮渠道：寄件人地址（预约、转人工可以直接用）
        # Email channel: the sender's address (used directly for bookings and handoffs)
        self.customer_email = customer_email
        # 电邮渠道：Gmail 对话 ID（工单要记下，之后不再自动回）
        # Email channel: Gmail thread ID (saved on tickets so the AI stops replying to that thread)
        self.email_thread_id = email_thread_id
        # ③ 对话记录（普通字典）：每次问 AI 都整个送过去
        # ③ Conversation history (plain dicts): the whole thing is sent on every request
        self.history = []
        # 两段式确认：记录轮次和等待确认的动作
        # Two-step confirmation: tracks turns and the action waiting for confirmation
        self.gate = ActionGate()
        # 这一轮进行中的对话（转人工时，工单要存到"现在为止"的对话）
        # The conversation in progress this turn (a handoff ticket saves the conversation "so far")
        self.current_contents = []
        # 这段对话真的开过的工单编号（guards.py 用来检查 AI 有没有编号码）
        # Ticket codes really opened in this conversation (guards.py checks the AI did not make one up)
        self.ticket_codes = set()

    # Langfuse：整题是一棵树的"树根"；里面调用的 _ask、_run_tool 会自动变成它的子节点
    # Langfuse: the whole question is the root of a tree; _ask and _run_tool inside become its children
    @observe(name="customer-chat", as_type="agent")
    def chat(self, message, on_event=None):
        """on_event（网页逐字显示用）：有传进来的话
        on_event (for word-by-word display on the web): if given,
            - AI 每产生一小段文字 → on_event({"type": "delta", "text": ...})
            - each small piece of AI text → on_event({"type": "delta", "text": ...})
            - 每用完一个工具     → on_event({"type": "tool", "step": ...})
            - after each tool is used     → on_event({"type": "tool", "step": ...})
        终端机 chat.py 不传，照旧一次拿到完整答案。
        The terminal chat.py does not pass it and gets the full answer at once.
        """
        on_text = (lambda text: on_event({"type": "delta", "text": text})) if on_event else None
        # 新的一轮；顾客这句话也交给 gate（confirm 要比对是不是「确认」）
        # A new turn; the gate also gets this message (confirm checks whether it is 「确认」)
        self.gate.new_turn(message)
        contents = self.history + [{"role": "user", "content": message}]
        # 同一个 list：循环里 append 的东西，这里也看得到
        # Same list object: anything appended in the loop is visible here too
        self.current_contents = contents
        trace = []
        # 这一题用了多少 token（网页上会显示）
        # How many tokens this question used (shown on the web page)
        tokens = {"input": 0, "output": 0}
        answer = None

        # ② Agent 循环
        # ② Agent loop
        for _ in range(MAX_STEPS):
            try:
                text, calls, usage = self._ask(contents, on_text, self.channel_note)
            except openai.APIError as error:
                trace.append({"tool": "error", "args": {}, "results": [f"{getattr(error, 'status_code', '')} {type(error).__name__}"]})
                break
            if usage:
                tokens["input"] += usage.prompt_tokens or 0
                tokens["output"] += usage.completion_tokens or 0

            # AI 这一轮说的话放进对话记录。有要用工具的话，tool_calls 也要原样留着
            # Add what the AI said to the history. If it wants tools, keep tool_calls exactly as given
            assistant = {"role": "assistant", "content": text}
            if calls:
                assistant["tool_calls"] = [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in calls
                ]
            contents.append(assistant)

            if not calls:
                # 没有要用工具 → 这就是最后的答案
                # No tools wanted → this is the final answer
                answer = text
                break

            # AI 要用工具：一个一个执行。每个结果要带 tool_call_id，DeepSeek 才知道是哪一次调用的答案
            # The AI wants tools: run them one by one. Each result carries tool_call_id so DeepSeek knows which call it answers
            for call in calls:
                args = self._parse_args(call["arguments"])
                result, info = self._run_tool(call["name"], args)
                trace.append({"tool": call["name"], "args": args, "results": info})
                if on_event:
                    # 网页上马上显示"查知识库……"
                    # The web page immediately shows "searching the knowledge base..."
                    on_event({"type": "tool", "step": trace[-1]})
                contents.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                })

        self.history = contents
        answer = (answer or FALLBACK_ANSWER).strip()
        # 交给顾客前，代码最后检查一次（说谎检测、工单编号）
        # A final code check before the customer sees it (false handoff claims, ticket codes)
        answer = guards.check(self, answer, trace)
        return {"answer": answer, "trace": trace, "tokens": tokens}

    @staticmethod
    # Langfuse：每问一次模型 = 一个节点（会算 token 和钱）
    # Langfuse: each model call = one node (tokens and cost are counted)
    @observe(name="deepseek-call", as_type="generation")
    def _ask(contents, on_text=None, channel_note=""):
        """问 DeepSeek 一次。返回 (文字, 工具调用清单, token 用量)。
        Ask DeepSeek once. Returns (text, list of tool calls, token usage).

        on_text 有的话用逐字模式（stream=True）：DeepSeek 一边写一边送，每一小段就交给 on_text。
        With on_text, streaming mode is used (stream=True): DeepSeek sends text as it writes, each piece goes to on_text.
        工具调用在逐字模式里也是一小块一小块来的，要自己用 index 拼回完整的。
        In streaming mode tool calls also arrive in pieces and are joined back together by index.
        """
        # 系统设定放第一则，每次重新附上（时间会变）
        # The system prompt goes first and is rebuilt every time (the time changes)
        messages = [system_prompt(channel_note)] + contents
        if not on_text:
            response = client.chat.completions.create(model=MODEL, messages=messages, tools=TOOLS)
            reply = response.choices[0].message
            calls = [{"id": c.id, "name": c.function.name, "arguments": c.function.arguments or ""}
                     for c in reply.tool_calls or []]
            _report_usage(response.usage)
            return reply.content or "", calls, response.usage

        stream = client.chat.completions.create(model=MODEL, messages=messages, tools=TOOLS,
                                                stream=True, stream_options={"include_usage": True})
        text, calls, usage = [], {}, None
        for chunk in stream:
            # token 数在最后一块
            # Token counts arrive in the last chunk
            usage = chunk.usage or usage
            for choice in chunk.choices:
                delta = choice.delta
                if delta.content:
                    text.append(delta.content)
                    on_text(delta.content)
                # 同一个工具调用分好几块来，用 index 认出是哪一个
                # One tool call arrives in several pieces; index tells which call each piece belongs to
                for piece in delta.tool_calls or []:
                    slot = calls.setdefault(piece.index, {"id": "", "name": "", "arguments": ""})
                    slot["id"] = piece.id or slot["id"]
                    if piece.function:
                        slot["name"] += piece.function.name or ""
                        slot["arguments"] += piece.function.arguments or ""
        _report_usage(usage)
        return "".join(text), [calls[i] for i in sorted(calls)], usage

    @staticmethod
    def _parse_args(text):
        """OpenAI 格式的参数是一段 JSON 文字，要自己转成字典。AI 偶尔写坏，坏了就当没有参数。
        In the OpenAI format arguments are a JSON string to convert into a dict. If the AI writes broken JSON, use no arguments.
        """
        try:
            args = json.loads(text or "{}")
        except json.JSONDecodeError:
            return {}
        return args if isinstance(args, dict) else {}

    def transcript(self):
        """把对话整理成文字记录，转人工时存进工单。
        Turn the conversation into a plain transcript, saved on handoff tickets.

        OpenAI 格式的对话记录是普通字典：
        In the OpenAI format the history is plain dicts:
            role="user"       顾客说的话        → 留
            role="user"       customer message  → kept
            role="assistant"  客服说的话        → 有文字才留（只有 tool_calls、没有文字的不留）
            role="assistant"  agent message     → kept only if it has text (tool_calls only → dropped)
            role="tool"       工具结果          → 不留
            role="tool"       tool result       → dropped
        """
        lines = []
        for message in self.current_contents or self.history:
            text = (message.get("content") or "").strip()
            if message["role"] == "user" and text:
                lines.append({"role": "customer", "text": text})
            elif message["role"] == "assistant" and text:
                lines.append({"role": "ai", "text": text})
        return lines

    # Langfuse：每用一次工具 = 一个节点（记下工具名字、参数、结果）
    # Langfuse: each tool use = one node (records tool name, arguments and result)
    @observe(name="run-tool", as_type="tool")
    def _run_tool(self, name, args):
        """照 AI 给的工具名字，从对照表找出 Python 函数来执行。
        Look up the Python function for the tool name the AI gave, and run it.
        """
        function = TOOL_FUNCTIONS.get(name)
        if function is None:
            return {"error": f"没有这个工具：{name}"}, []
        try:
            return function(self, **args)
        except Exception as error:
            # AI 只会收到"系统暂时有问题"；真正的错误原因记在 Langfuse，这个节点会标成红色 ERROR
            # The AI only gets "system problem"; the real error goes to Langfuse, where this node is marked as a red ERROR
            get_client().update_current_span(level="ERROR", status_message=f"{type(error).__name__}: {error}")
            return {"error": "系统暂时有问题"}, ["❌ 工具出错"]
