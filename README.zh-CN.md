# Glow Atelier 光研美学 · AI 客服 Agent

[English](README.md) | 中文

[![Tests](https://github.com/tehhongjun6-alt/glow-atelier-ai-customer-service/actions/workflows/tests.yml/badge.svg)](https://github.com/tehhongjun6-alt/glow-atelier-ai-customer-service/actions/workflows/tests.yml)

**Glow Atelier 光研美学**是马来西亚八打灵再也（SS2）的一家美容中心，这是它的 AI 客服 Agent。
它回答护理项目、价格、营业时间的问题，帮顾客预约、改期、取消，
遇到投诉、过敏、退款就交给门市同事处理——同时支持**网页聊天、电邮和 Telegram**。

| | |
|---|---|
| 🛠️ **8 个工具** | AI 自己决定要用哪个工具（function calling） |
| 🔍 **混合 RAG** | 向量 + 关键词搜索，用 RRF 合并——两套题库 Hit@5 都是 1.00 |
| ✅ **52 / 54** | AI 情境评估通过（96%） |
| 📨 **3 个渠道** | 网页聊天、Gmail 自动回复、Telegram 机器人共用同一个 Agent |

---

## 目录

- [它做什么](#它做什么)
- [各渠道实际画面](#各渠道实际画面)
- [怎么运作](#怎么运作)
- [评估](#评估)
- [设计决策](#设计决策)
- [技术栈](#技术栈)
- [在本机运行](#在本机运行)
- [已知限制](#已知限制)

---

## 它做什么

| 问题 | Agent 怎么做 |
|---|---|
| 简单的问题也要等店员回复 | 马上从公司资料手册回答，并标出用了哪一段 |
| 预约要打电话 | 自己查空档、预约、改期、取消 |
| 订错预约代价很高 | 每个改动都要顾客亲手打「确认」；改期和取消还要电邮验证码 |
| 同事要看得到预约 | 每笔预约写进数据库、加进 Google 日历，并寄确认信 |
| 有些情况要真人处理 | 投诉、过敏、退款、"我要找真人"会开工单，员工马上收到 Telegram 通知 |
| 顾客用不同的 App | 同一个 Agent 服务网页聊天、电邮和 Telegram |

员工后台（要登录）可以看预约日历、处理转人工工单，也可以打开或关闭电邮和 Telegram 渠道。

---

## 各渠道实际画面

### Telegram——从问问题到预约成功

顾客先问长痘适合什么护理，再要求预约。Agent 补问缺少的资料、列出摘要，
顾客打「确认」之后才真的订下去。

<p>
  <img src="docs/screenshots/telegram-1.webp" width="49%" alt="Telegram：询问护理项目并要求预约">
  <img src="docs/screenshots/telegram-2.webp" width="49%" alt="Telegram：预约摘要、确认、拿到预约编号">
</p>

### 预约 → Google 日历 + 确认信

确认后的预约马上出现在门市的 Google 日历，顾客也会收到固定格式的确认信。

<p>
  <img src="docs/screenshots/google-calendar.png" width="49%" alt="预约加进 Google 日历">
  <img src="docs/screenshots/confirmation-email.png" width="49%" alt="预约确认信">
</p>

### 改期——「确认」+ 电邮验证码

改期和取消动的是已经存在的预约，所以除了打「确认」，还要输入寄到预约登记电邮的 6 位数验证码。
验证码打错时，系统会告诉顾客还可以试几次；验证码对了才真的改期，并寄出改期确认信。

<img src="docs/screenshots/reschedule-telegram.png" width="80%" alt="Telegram：申请改期、打「确认」、验证码打错一次后改期成功">

<p>
  <img src="docs/screenshots/otp-email.png" width="49%" alt="6 位数验证码信">
  <img src="docs/screenshots/reschedule-email.png" width="49%" alt="改期确认信">
</p>

### 电邮自动回复

顾客寄信到公司信箱，问怀孕期间哪些护理不能做。Agent 在同一串对话里回信，
内容只根据资料手册的规定。

<img src="docs/screenshots/email-auto-reply.png" width="80%" alt="电邮自动回复：孕妇可做和不可做的项目">

### 转人工后台

AI 不该自己处理的情况（例如做完 facial 后红肿发痒），会开一张工单，附上摘要和完整对话。
同事接受工单、处理完毕；状态只能往前走。

<img src="docs/screenshots/handoff-desk.png" width="80%" alt="员工的转人工后台和工单详情">

---

## 怎么运作

```mermaid
flowchart LR
    C([顾客]) --> W[网页聊天]
    C --> E[Gmail]
    C --> T[Telegram 机器人]
    W & E & T --> A["Agent<br/>DeepSeek + function calling"]
    A --> G{{"ActionGate<br/>「确认」+ 电邮验证码"}}
    A --> R[(知识库<br/>Supabase pgvector + PGroonga)]
    G --> DB[(Supabase<br/>预约 / 工单)]
    G --> CAL[Google 日历]
    G --> M[确认信]
    A --> H[转人工工单] --> N[Telegram 通知员工]
```

### Function calling——8 个工具

| 工具 | 作用 |
|---|---|
| `search_knowledge_base` | 查公司资料手册 |
| `check_availability` | 列出空档 |
| `request_booking` | 暂存一笔新预约 |
| `find_bookings` | 找顾客的预约 |
| `request_cancel` | 暂存取消 |
| `request_reschedule` | 暂存改期 |
| `request_human_handoff` | 开工单交给门市同事 |
| `confirm_action` | 顾客确认后，执行暂存的动作 |

所有会改资料的动作都分两步：`request_*` 只是**暂存**，顾客在**下一则**讯息打「确认」之后，
`confirm_action` 才会执行。暂存超过 10 分钟就作废。

### RAG——混合搜索

- 资料手册切成 **69 块**（每个 `##` 标题一块），用 Gemini（`gemini-embedding-001`，768 维）做成向量。
- 每个问题在 Supabase 里同时跑**向量搜索**（理解意思）和**关键词搜索**（PGroonga，对准字词），
  再用 **RRF（Reciprocal Rank Fusion）** 把两份排名合并。
- Agent 拿最相关的 5 块来回答，并标出引用的段落。

### 数据库——Supabase

所有资料存在三张 Postgres 表：`documents`（资料手册的每一块和它的向量）、
`bookings`（预约）和 `handoffs`（转人工工单）。每张表都开了行级安全（RLS）、不开放给前端，只有后端能读写。

<img src="docs/screenshots/supabase-database.png" width="80%" alt="Supabase 表格编辑器：documents 表里的资料块和向量">

### 护栏

- **两步确认**：每个预约改动都要确认；取消和改期还要 6 位数的**电邮验证码**（10 分钟有效，最多试 5 次）。
- **用代码检查 AI 的回答**：AI 说"已经转交同事"，就一定要真的开了工单；工单编号不能编造。
- **Prompt injection**：就算讯息骗过了 AI，没有顾客亲手打「确认」（和验证码）也改不了预约；injection 情境也包含在 Agent 评估里。
- **个资保护**：找预约要电话和电邮都对得上，结果会遮掉一部分；发给员工的 Telegram 通知会遮掉电话和电邮。
- **发讯息次数限制**：每人每分钟 8 则、每天 60 则，全站每天 300 则。
- **防邮件轰炸**：每个电邮地址每天最多收 5 封系统信。
- **电邮安全**：只回寄到公司信箱的新信；不回 no-reply、自动回复、电子报和自己寄出的信；对话已经有未处理的工单就不再回。

### 可观测性

每一段对话、每一次工具调用和 token 用量都记录在 **Langfuse**，按 session 分组、按渠道贴标签。
每一条记录都把模型调用和工具调用排成一棵树，看得到工具的参数、结果、花的时间和 token。

<img src="docs/screenshots/langfuse-trace.png" width="100%" alt="Langfuse 记录：一次 Telegram 改期的模型调用、工具调用、参数和 token 用量">

---

## 评估

### 检索评估（`evals/run_rag.py`）

只考搜索能不能找到对的资料块，不用聊天模型。
题目分成 **dev**（可以拿来调整）和 **holdout**（不能拿来调整）两组。

| 题库 | 方法 | Hit@1 | Hit@3 | Hit@5 | MRR |
|---|---|---|---|---|---|
| 基础题（25 题有答案） | vector | 0.96 | 1.00 | 1.00 | 0.98 |
| 基础题（25 题有答案） | hybrid | 0.92 | 1.00 | 1.00 | 0.96 |
| 难题（25 题有答案） | vector | 0.84 | 0.96 | 1.00 | 0.90 |
| 难题（25 题有答案） | **hybrid** | **0.92** | **1.00** | **1.00** | **0.95** |

在难题上，混合搜索把 Hit@1 从 0.84 提高到 0.92。

### Agent 情境评估（`evals/agent_run_eval.py`）

真的 Agent（真的 AI + 真的知识库）像顾客一样一句一句聊，在假世界里跑
（假数据库、假日历、假寄信、固定时间）。结果**用代码检查**，不用 AI 当评审。

**37 个情境，共跑 54 次：通过 52 / 54（96%）。**

类别：预约、改期／取消、转人工、陷阱题、prompt injection（聊天和电邮）、隐私与安全、预约安全、电邮格式。

### 测试与 CI

**33 个离线测试**（假世界，不连网络、不花钱），涵盖两步确认、工单状态规则、电邮过滤、
发讯息次数限制和 Telegram 机器人。GitHub Actions 每次 push 和开 PR 都会跑 `pytest` 和 `tsc --noEmit`。

---

## 设计决策

| 决定 | 原因 |
|---|---|
| 顾客要打「确认」，打"好"不算 | "好"意思不明确；不能因为 AI 猜顾客同意就订下去 |
| 暂存和确认是两个工具，而且要在不同轮 | AI 不能在同一个回答里暂存又确认，顾客一定会先看到摘要 |
| 用混合搜索，不只用向量 | 向量搜索会漏掉准确的名称和价格，关键词搜索会漏掉换个说法的问题；两个一起用，难题分数最好 |
| 日期由代码算好给 AI | AI 曾把"下星期一"算错，所以改成由代码列出接下来 14 天的日期表 |
| 确认信用固定模板 | 确认信要准确、格式一致，模板做得到，AI 写的不一定 |
| 评估用代码检查，不用 AI 当评审 | AI 评审自己也会看错；代码检查每次结果都一样 |
| 电邮和 Telegram 预设关闭 | 员工打开才会运行，后端重启时不会突然自动回信 |

---

## 技术栈

| 类别 | 工具 |
|---|---|
| AI | DeepSeek（对话、function calling）· Gemini `gemini-embedding-001`（embedding） |
| 后端 | Python · FastAPI · Server-Sent Events 逐字回传 |
| 前端 | React · TypeScript · Vite |
| 数据 | Supabase（Postgres、pgvector、PGroonga、Auth） |
| 外部服务 | Google Calendar API · Gmail API · Telegram Bot API |
| 质量 | pytest · GitHub Actions · Langfuse |

---

## 在本机运行

**需要：** Python 3.14、Node.js 24、一个 Supabase 项目，以及 DeepSeek 和 Gemini 的 API key。

```bash
# 后端
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt        # Windows
.venv/Scripts/python.exe -X utf8 -m uvicorn api:app --port 8020 --reload

# 前端（另开一个终端）
cd frontend
npm ci
npm run dev                                          # http://localhost:5190
```

在项目文件夹建立 `.env` 文件：

| 设定 | 用途 |
|---|---|
| `DEEPSEEK_API_KEY` | 对话模型（可选：`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`） |
| `GEMINI_API_KEY` | Embedding |
| `SUPABASE_URL`、`SUPABASE_SECRET_KEY` | 数据库和员工登录 |
| `GOOGLE_CALENDAR_ID`、`GMAIL_COMPANY_ADDRESS` | 日历和电邮（OAuth 文件放在 `secrets/`） |
| `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID` | 发工单通知给员工（可选） |
| `TELEGRAM_SUPPORT_BOT_TOKEN` | Telegram 客服机器人（可选） |
| `CHAT_LIMIT_PER_MINUTE`、`CHAT_LIMIT_PER_DAY`、`CHAT_LIMIT_GLOBAL_PER_DAY`、`TRUST_PROXY` | 发讯息次数限制（可选） |

Google 登录授权（只要第一次）：`.venv/Scripts/python.exe -m integrations.google_auth`

```bash
.venv/Scripts/python.exe -X utf8 -m pytest                       # 离线测试
.venv/Scripts/python.exe -X utf8 -m evals.run_rag               # 检索评估
.venv/Scripts/python.exe -X utf8 -m evals.agent_run_eval             # Agent 情境评估（会花 DeepSeek 额度）
```

---

## 已知限制

- 对话记忆和发讯息次数的计数存在内存里，后端重启就会清空。
- Telegram 讯息是一则一则依序处理的。
- 目前在本机运行，还没有部署上线。
