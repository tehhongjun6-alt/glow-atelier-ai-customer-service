"""第 10 课：后端 API（FastAPI）

浏览器不能直接调用 Python，所以要有一个"柜台"：前端把请求送到这里，这里交给 Agent，再把答案送回去。
API key、数据库都只留在后端，浏览器永远拿不到。

网址一览（前端 frontend/src/api.ts 会调用这些）：
    顾客用（不用登录）
        GET  /api/health                   服务器活着吗
        POST /api/chat                     聊天，一次拿到完整答案（Postman 测试用）
        POST /api/chat/stream              聊天，逐字回传（SSE），网页聊天用这个
        POST /api/chat/reset               开新对话：删掉这位顾客的 Agent
        GET  /api/knowledge                知识库原文 + 切块清单（公开资料）
    员工用（要登录：有顾客的电话、电邮、对话）
        POST /api/auth/login               员工登录，拿到 token
        GET  /api/auth/me                  目前登录的是哪位员工
        GET  /api/bookings                 预约清单（日历）
        GET  /api/handoffs                 转人工工单清单
        GET  /api/handoffs/{code}          一张工单的详情（含对话）
        POST /api/handoffs/{code}/accept   接受工单
        POST /api/handoffs/{code}/resolve  处理完毕
        GET  /api/email/status             邮箱自动回复的状态
        POST /api/email/start、/stop       打开／关闭（第 12 课；预设关，打开后每 60 秒自动回信）
        GET  /api/telegram/status          Telegram 客服机器人的状态（第 13 课）
        POST /api/telegram/start、/stop    打开／关闭（预设关，打开后顾客在 Telegram 传讯息，AI 会回答）

怎么启动（在 AI Customer Service 1 这个文件夹里）：
    python -m uvicorn api:app --port 8020 --reload
然后打开 http://localhost:8020/docs 可以直接试每一个网址。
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

app = FastAPI(title="Glow Atelier AI 客服 API（学习版）")

# CORS：前端（5190）和后端（8020）对浏览器来说是两个不同的网站。
# 浏览器预设不让 A 网站读 B 网站的回答，所以后端要明讲：允许 5190 来调用我
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5190", "http://127.0.0.1:5190"],
    allow_methods=["*"],
    allow_headers=["*"],
)

sessions = {}   # 号码牌（session_id）→ 这位顾客的 Agent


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


# ---------- 聊天 ----------
def _check_message(req: ChatRequest, request: Request):
    """讯息不能是空的；太长就截掉（避免有人贴一整本书进来）；发太多次就挡下。返回 (讯息, session_id)。"""
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "讯息不能是空的")
    # Rate limit：在叫 AI 之前就挡，被挡的请求一毛钱都不花（数字和原因见 ratelimit.py）
    limited = chat_limiter.check(client_ip(request))
    if limited:
        raise HTTPException(429, limited)
    return message[:2000], req.session_id or uuid.uuid4().hex


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """一次拿到完整答案。网页聊天改用下面的 /api/chat/stream，这个留着给 Postman 测试。"""
    message, session_id = _check_message(req, request)
    # Langfuse：这一题的记录贴上 session_id，Sessions 页面就会把同一位顾客的每一题排在一起
    with propagate_attributes(session_id=session_id, tags=["chat"]):
        result = get_agent(session_id).chat(message)
    return {"session_id": session_id, "model": MODEL, **result}


# ---------- 逐字显示（Streaming） ----------
# 一般的 /api/chat：AI 全部想完、写完才回传，顾客要盯着"思考中"等好几秒。
# /api/chat/stream 用 SSE（Server-Sent Events）一边生成一边送，一次送一个"事件"：
#     start（发号码牌）→ tool（每用完一个工具）→ delta（一小段文字，很多次）→ done（完整答案和过程）
# 每个事件是一行 "data: {...}"，事件和事件之间空一行，浏览器收到一段就画一段。
#
# 为什么要开另一个线程（thread）？
#     agent.chat() 要跑很久，而且一边跑一边产生事件。
#     让它在另一个线程里跑，事件放进 queue（排队的箱子）；这里从 queue 一个一个拿出来送给浏览器。
STREAM_IDLE_SECONDS = 60   # 超过这么久没有任何新进度，就告诉顾客系统太慢，不让画面一直转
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
            with propagate_attributes(session_id=session_id, tags=["chat"]):
                result = agent.chat(message, on_event=events.put)   # Agent 每有进度，就丢一个事件进 queue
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
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/reset")
def reset_chat(req: ChatRequest):
    """开新对话：把这位顾客的 Agent 删掉。下一句话会拿到新的号码牌、新的 Agent。"""
    sessions.pop(req.session_id or "", None)
    return {"ok": True}


# ---------- 员工登录 ----------
# 登录和检查 token 的细节在 staff_auth.py（用 Supabase Auth）。
# 后台的网址都加上 dependencies=[Depends(require_staff)]：FastAPI 会先跑 require_staff，
# 没带 token、token 过期、不是员工 → 直接回 401／403，根本不会走进下面的函数。
class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
def staff_login(req: LoginRequest):
    return login(req.email, req.password)


@app.get("/api/auth/me")
def staff_me(staff: dict = Depends(require_staff)):
    return {"staff": staff}


# ---------- 知识库（公开资料，不用登录） ----------
@app.get("/api/knowledge")
def knowledge():
    chunks = chunk_file(KNOWLEDGE_FILE)
    return {
        "file": KNOWLEDGE_FILE.name,
        "markdown": KNOWLEDGE_FILE.read_text(encoding="utf-8"),
        "chunks": [{"title": c["title"], "category": c["category"], "length": len(c["content"])} for c in chunks],
    }


# ---------- 预约日历（员工） ----------
@app.get("/api/bookings", dependencies=[Depends(require_staff)])   # 有顾客电话、邮箱 → 只给员工看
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
        "google_calendar_id": os.getenv("GOOGLE_CALENDAR_ID"),   # 前端用来嵌入 Google Calendar
    }


# ---------- 转人工后台（员工） ----------
class AcceptRequest(BaseModel):
    staff: str


class ResolveRequest(BaseModel):
    note: str = ""


def _check(result):
    """handoffs.py 失败时返回 {"success": False, "error": ...} → 变成 HTTP 400，前端会显示原因。"""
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


# ---------- 邮箱自动回复（员工）：第 12 课 ----------
# 前端的「邮箱」分页会调用这 3 个网址。开关预设是「关」（后端每次启动都是关的），
# 员工登录后按「开」才会每 60 秒检查一次公司信箱、自动回信（规则见 email_worker.py）。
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


# ---------- Telegram 客服机器人（员工）：第 13 课 ----------
# 前端的「Telegram」分页调用这 3 个网址。和邮箱一样预设「关」，员工按「开」才开始收顾客的讯息（见 telegram_bot.py）。
@app.get("/api/telegram/status", dependencies=[Depends(require_staff)])
def telegram_status():
    return support_bot.status()


@app.post("/api/telegram/start", dependencies=[Depends(require_staff)])
def telegram_start():
    try:
        support_bot.start()
    except RuntimeError as error:   # 还没设定 token
        raise HTTPException(400, str(error))
    return support_bot.status()


@app.post("/api/telegram/stop", dependencies=[Depends(require_staff)])
def telegram_stop():
    support_bot.stop()
    return support_bot.status()
