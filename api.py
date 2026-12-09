"""后端 API（FastAPI）
Backend API (FastAPI)

浏览器不能直接调用 Python，所以要有一个"柜台"：前端把请求送到这里，这里交给 Agent，再把答案送回去。
Browsers cannot call Python directly, so there is a "front desk": the frontend sends requests here, this passes them to the agent and sends the answer back.
API key、数据库都只留在后端，浏览器永远拿不到。
API keys and the database stay in the backend; the browser never gets them.

网址一览（前端 frontend/src/api.ts 会调用这些）：
URL list (called by frontend/src/api.ts):
    顾客用（不用登录）
    For customers (no login)
        GET  /api/health                   服务器活着吗
        GET  /api/health                   is the server alive
        POST /api/chat                     聊天，一次拿到完整答案（Postman 测试用）
        POST /api/chat                     chat, full answer at once (for Postman testing)
        POST /api/chat/stream              聊天，逐字回传（SSE），网页聊天用这个
        POST /api/chat/stream              chat, streamed piece by piece (SSE); used by web chat
        POST /api/chat/reset               开新对话：删掉这位顾客的 Agent
        POST /api/chat/reset               new conversation: delete this customer's agent
        GET  /api/knowledge                知识库原文 + 切块清单（公开资料）
        GET  /api/knowledge                knowledge base text + chunk list (public information)
    员工用（要登录：有顾客的电话、电邮、对话）
    For staff (login required: contains customer phones, emails, conversations)
        POST /api/auth/login               员工登录，拿到 token
        POST /api/auth/login               staff login, returns a token
        GET  /api/auth/me                  目前登录的是哪位员工
        GET  /api/auth/me                  which staff member is logged in
        GET  /api/bookings                 预约清单（日历）
        GET  /api/bookings                 booking list (calendar)
        GET  /api/handoffs                 转人工工单清单
        GET  /api/handoffs                 handoff ticket list
        GET  /api/handoffs/{code}          一张工单的详情（含对话）
        GET  /api/handoffs/{code}          one ticket's details (with the conversation)
        POST /api/handoffs/{code}/accept   接受工单
        POST /api/handoffs/{code}/accept   accept a ticket
        POST /api/handoffs/{code}/resolve  处理完毕
        POST /api/handoffs/{code}/resolve  mark as resolved
        GET  /api/email/status             邮箱自动回复的状态
        GET  /api/email/status             email auto-reply status
        POST /api/email/start、/stop       打开／关闭（预设关，打开后每 60 秒自动回信）
        POST /api/email/start, /stop       switch on / off (off by default; when on, replies automatically every 60 seconds)
        GET  /api/telegram/status          Telegram 客服机器人的状态
        GET  /api/telegram/status          Telegram support bot status
        POST /api/telegram/start、/stop    打开／关闭（预设关，打开后顾客在 Telegram 传讯息，AI 会回答）
        POST /api/telegram/start, /stop    switch on / off (off by default; when on, the AI answers customers on Telegram)

怎么启动（在项目文件夹里）：
How to start (in the project folder):
    python -m uvicorn api:app --port 8020 --reload
然后打开 http://localhost:8020/docs 可以直接试每一个网址。
Then open http://localhost:8020/docs to try every URL directly.
"""

import json
import logging
import os
import queue
import threading
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langfuse import propagate_attributes
from pydantic import BaseModel

from booking import bookings, rules
from chat import MODEL, CustomerServiceAgent
from email_poller import poller
from handoff import handoffs
from rag.chunker import chunk_file
from ratelimit import chat_limiter, client_ip
from staff_auth import login, require_staff
from supabase_db import supabase
from telegram_bot import bot as support_bot

KNOWLEDGE_FILE = Path(__file__).resolve().parent / "knowledge_base" / "glow_atelier.md"
FALLBACK_ANSWER = "不好意思，系统暂时没办法回答这个问题，请稍后再试，或直接联系我们的门市同事。"
log = logging.getLogger("glow.api")

app = FastAPI(title="Glow Atelier AI 客服 API")

# CORS：前端（5190）和后端（8020）对浏览器来说是两个不同的网站。
# CORS: to the browser, the frontend (5190) and backend (8020) are two different sites.
# 浏览器预设不让 A 网站读 B 网站的回答，所以后端要明讲：允许 5190 来调用我
# By default a browser stops site A reading site B's responses, so the backend must say: 5190 may call me
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5190", "http://127.0.0.1:5190"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 号码牌（session_id）→ 这位顾客的 Agent
# Ticket number (session_id) → this customer's agent
sessions = {}


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str


def get_agent(session_id):
    if session_id not in sessions:
        sessions[session_id] = CustomerServiceAgent()
    return sessions[session_id]


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ---------- 聊天 / chat ----------
def _check_message(req: ChatRequest, request: Request):
    """讯息不能是空的；太长就截掉（避免有人贴一整本书进来）；发太多次就挡下。返回 (讯息, session_id)。
    The message must not be empty; long ones are cut (so nobody pastes a whole book); too many are blocked. Returns (message, session_id).
    """
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "讯息不能是空的")
    # Rate limit：在叫 AI 之前就挡，被挡的请求一毛钱都不花（数字和原因见 ratelimit.py）
    # Rate limit: blocked before calling the AI, so a blocked request costs nothing (numbers and reasons in ratelimit.py)
    limited = chat_limiter.check(client_ip(request))
    if limited:
        raise HTTPException(429, limited)
    return message[:2000], req.session_id or uuid.uuid4().hex


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """一次拿到完整答案。网页聊天改用下面的 /api/chat/stream，这个留着给 Postman 测试。
    Returns the full answer at once. Web chat uses /api/chat/stream below; this one is kept for Postman testing.
    """
    message, session_id = _check_message(req, request)
    # Langfuse：这一题的记录贴上 session_id，Sessions 页面就会把同一位顾客的每一题排在一起
    # Langfuse: tag this trace with session_id so the Sessions page groups each customer's messages together
    with propagate_attributes(session_id=session_id, tags=["chat"]):
        result = get_agent(session_id).chat(message)
    return {"session_id": session_id, "model": MODEL, **result}


# ---------- 逐字显示（Streaming） / streaming ----------
# 一般的 /api/chat：AI 全部想完、写完才回传，顾客要盯着"思考中"等好几秒。
# Plain /api/chat replies only after the AI has finished, so the customer stares at "thinking" for seconds.
# /api/chat/stream 用 SSE（Server-Sent Events）一边生成一边送，一次送一个"事件"：
# /api/chat/stream uses SSE (Server-Sent Events) to send while generating, one event at a time:
#     start（发号码牌）→ tool（每用完一个工具）→ delta（一小段文字，很多次）→ done（完整答案和过程）
#     start (issue the session id) → tool (after each tool) → delta (a bit of text, many times) → done (full answer and trace)
# 每个事件是一行 "data: {...}"，事件和事件之间空一行，浏览器收到一段就画一段。
# Each event is one "data: {...}" line followed by a blank line; the browser draws each piece as it arrives.
#
# 为什么要开另一个线程（thread）？
# Why another thread?
#     agent.chat() 要跑很久，而且一边跑一边产生事件。
#     agent.chat() runs for a while and produces events as it goes.
#     让它在另一个线程里跑，事件放进 queue（排队的箱子）；这里从 queue 一个一个拿出来送给浏览器。
#     It runs in another thread and puts events into a queue; this code takes them out one by one and sends them to the browser.
# 超过这么久没有任何新进度，就告诉顾客系统太慢，不让画面一直转
# With no progress for this long, tell the customer the system is slow instead of spinning forever
STREAM_IDLE_SECONDS = 60
SLOW_ANSWER = "不好意思，系统现在回应比较慢，请稍后再试，或直接联系我们的门市同事。"


def _sse(event):
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    message, session_id = _check_message(req, request)
    agent = get_agent(session_id)
    events = queue.Queue()

    def work():
        try:
            # Langfuse：新的线程不会继承外面的设定，所以 session_id 要在线程"里面"贴
            # Langfuse: a new thread does not inherit outside settings, so session_id is set inside the thread
            with propagate_attributes(session_id=session_id, tags=["chat"]):
                # Agent 每有进度，就丢一个事件进 queue
                # Each time the agent makes progress, it puts an event into the queue
                result = agent.chat(message, on_event=events.put)
            events.put({"type": "done", "session_id": session_id, "model": MODEL, **result})
        except Exception:
            log.exception("逐字回答出错（session %s）", session_id)
            events.put({"type": "error", "message": FALLBACK_ANSWER})

    threading.Thread(target=work, name="chat-stream", daemon=True).start()

    def stream():
        yield _sse({"type": "start", "session_id": session_id})
        while True:
            try:
                event = events.get(timeout=STREAM_IDLE_SECONDS)
            except queue.Empty:
                yield _sse({"type": "error", "message": SLOW_ANSWER})
                return
            yield _sse(event)
            if event["type"] in ("done", "error"):
                return

    # no-cache / X-Accel-Buffering：叫浏览器和代理服务器不要先存起来，收到一段就马上送出去
    # no-cache / X-Accel-Buffering: tell browsers and proxies not to buffer, so each piece goes out immediately
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/reset")
def reset_chat(req: ChatRequest):
    """开新对话：把这位顾客的 Agent 删掉。下一句话会拿到新的号码牌、新的 Agent。
    New conversation: delete this customer's agent. The next message gets a new session id and a new agent.
    """
    sessions.pop(req.session_id or "", None)
    return {"ok": True}


# ---------- 员工登录 / staff login ----------
# 登录和检查 token 的细节在 staff_auth.py（用 Supabase Auth）。
# Login and token checks live in staff_auth.py (using Supabase Auth).
# 后台的网址都加上 dependencies=[Depends(require_staff)]：FastAPI 会先跑 require_staff，
# Staff URLs all have dependencies=[Depends(require_staff)]: FastAPI runs require_staff first,
# 没带 token、token 过期、不是员工 → 直接回 401／403，根本不会走进下面的函数。
# and no token, an expired token or a non-staff account → 401 / 403 straight away, never reaching the function.
class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
def staff_login(req: LoginRequest):
    return login(req.email, req.password)


@app.get("/api/auth/me")
def staff_me(staff: dict = Depends(require_staff)):
    return {"staff": staff}


# ---------- 知识库（公开资料，不用登录） / knowledge base (public, no login) ----------
@app.get("/api/knowledge")
def knowledge():
    chunks = chunk_file(KNOWLEDGE_FILE)
    return {
        "file": KNOWLEDGE_FILE.name,
        "markdown": KNOWLEDGE_FILE.read_text(encoding="utf-8"),
        "chunks": [{"title": c["title"], "category": c["category"], "length": len(c["content"])} for c in chunks],
    }


# ---------- 预约日历（员工） / booking calendar (staff) ----------
# 有顾客电话、邮箱 → 只给员工看
# Contains customer phones and emails → staff only
@app.get("/api/bookings", dependencies=[Depends(require_staff)])
def list_bookings(days: int = 30, include_cancelled: bool = True):
    start = rules.now().replace(hour=0, minute=0, second=0, microsecond=0)
    query = (
        supabase.table("bookings").select("*")
        .gte("start_at", start.isoformat())
        .lt("start_at", (start + timedelta(days=days)).isoformat())
        .order("start_at")
    )
    if not include_cancelled:
        query = query.eq("status", "confirmed")
    return {
        "bookings": [bookings.describe(r) for r in query.execute().data],
        # 前端用来嵌入 Google Calendar
        # Used by the frontend to embed Google Calendar
        "google_calendar_id": os.getenv("GOOGLE_CALENDAR_ID"),
    }


# ---------- 转人工后台（员工） / handoff desk (staff) ----------
class AcceptRequest(BaseModel):
    staff: str


class ResolveRequest(BaseModel):
    note: str = ""


def _check(result):
    """handoffs.py 失败时返回 {"success": False, "error": ...} → 变成 HTTP 400，前端会显示原因。
    On failure handoffs.py returns {"success": False, "error": ...} → turned into HTTP 400 so the frontend shows the reason.
    """
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result["handoff"]


@app.get("/api/handoffs", dependencies=[Depends(require_staff)])
def list_handoffs(status: str | None = None):
    rows = handoffs.list_handoffs(status)
    return {"handoffs": sorted(rows, key=lambda h: h["created_at"], reverse=True)}


@app.get("/api/handoffs/{ticket_code}", dependencies=[Depends(require_staff)])
def get_handoff(ticket_code: str):
    row = handoffs.get_handoff(ticket_code)
    if not row:
        raise HTTPException(404, f"找不到工单 {ticket_code}")
    return {**handoffs.describe(row), "conversation": row["conversation"]}


@app.post("/api/handoffs/{ticket_code}/accept", dependencies=[Depends(require_staff)])
def accept_handoff(ticket_code: str, req: AcceptRequest):
    return _check(handoffs.accept(ticket_code, req.staff))


@app.post("/api/handoffs/{ticket_code}/resolve", dependencies=[Depends(require_staff)])
def resolve_handoff(ticket_code: str, req: ResolveRequest):
    return _check(handoffs.resolve(ticket_code, req.note))


# ---------- 邮箱自动回复（员工） / email auto-reply (staff) ----------
# 前端的「邮箱」分页会调用这 3 个网址。开关预设是「关」（后端每次启动都是关的），
# The frontend "Email" tab calls these 3 URLs. The switch is off by default (off every time the backend starts);
# 员工登录后按「开」才会每 60 秒检查一次公司信箱、自动回信（规则见 email_worker.py）。
# only after a staff member logs in and presses "on" is the inbox checked every 60 seconds with auto-replies (rules in email_worker.py).
@app.get("/api/email/status", dependencies=[Depends(require_staff)])
def email_status():
    return poller.status()


@app.post("/api/email/start", dependencies=[Depends(require_staff)])
def email_start():
    poller.start()
    return poller.status()


@app.post("/api/email/stop", dependencies=[Depends(require_staff)])
def email_stop():
    poller.stop()
    return poller.status()


# ---------- Telegram 客服机器人（员工） / Telegram support bot (staff) ----------
# 前端的「Telegram」分页调用这 3 个网址。和邮箱一样预设「关」，员工按「开」才开始收顾客的讯息（见 telegram_bot.py）。
# The frontend "Telegram" tab calls these 3 URLs. Like email it is off by default; customer messages are received only after staff press "on" (see telegram_bot.py).
@app.get("/api/telegram/status", dependencies=[Depends(require_staff)])
def telegram_status():
    return support_bot.status()


@app.post("/api/telegram/start", dependencies=[Depends(require_staff)])
def telegram_start():
    try:
        support_bot.start()
    # 还没设定 token
    # The token is not set yet
    except RuntimeError as error:
        raise HTTPException(400, str(error))
    return support_bot.status()


@app.post("/api/telegram/stop", dependencies=[Depends(require_staff)])
def telegram_stop():
    support_bot.stop()
    return support_bot.status()
