"""Rate limit（使用次数限制）：挡住狂按发送，保护 AI 额度

为什么要：每一则聊天讯息都要叫 DeepSeek，用多少付多少。
有人写程序一直送讯息，一个晚上就能把额度烧光。

怎么认"同一个人"：用 IP 地址（网页聊天的顾客没有登录，IP 是每个请求都一定有、顾客又改不了的标记）。

三道限制（任何一道超过就拒绝，API 回 429 Too Many Requests）：
    1. 每个 IP 每分钟最多 8 则    → 挡住狂按（真人一分钟大概 2–4 则）
    2. 每个 IP 每天最多 60 则     → 挡住同一个人玩一整天（正常对话 10–20 则就聊完）
    3. 全站每天最多 300 则        → 不管来多少人、换多少 IP，一天最多就花这么多 AI 额度
数字可以在 .env 改：CHAT_LIMIT_PER_MINUTE、CHAT_LIMIT_PER_DAY、CHAT_LIMIT_GLOBAL_PER_DAY

"每分钟"怎么数（滑动窗口）：
    每个 IP 一张清单，记下最近每一则讯息的时间。
    新讯息来了 → 先划掉 60 秒以前的 → 剩几个就是"最近一分钟发了几则"。

限制在哪里：
    - 计数存在记忆体：后端重启就归零；多台服务器时要改用 Redis 这类共用的储存
    - 同一个 WiFi 的人共用 IP，可能一起被挡（所以上限不能设太低）
"""

import math
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from booking import rules

load_dotenv(Path(__file__).resolve().parent / ".env")


class RateLimiter:
    def __init__(self, per_minute, per_day, global_per_day, clock=time.time):
        self.per_minute = per_minute
        self.per_day = per_day
        self.global_per_day = global_per_day
        self.clock = clock                    # 现在几点（测试时可以换成假的时钟，不用真的等一分钟）
        self.recent = defaultdict(deque)      # IP → 最近一分钟内每则讯息的时间
        self.day = None                       # 今天的日期；换日就把"每天"的计数清掉
        self.daily = defaultdict(int)         # IP → 今天几则
        self.global_daily = 0                 # 全站今天几则
        self.lock = threading.Lock()          # FastAPI 会同时处理好几个请求，计数时一次只让一个人改

    def check(self, key):
        """可以就记一次、返回 None；超过限制就返回原因（中文，直接给顾客看）。"""
        with self.lock:
            now = self.clock()
            today = datetime.fromtimestamp(now, rules.TIMEZONE).strftime("%Y-%m-%d")
            if today != self.day:   # 过了午夜（吉隆坡时间）：每天的计数从 0 开始
                self.day, self.daily, self.global_daily = today, defaultdict(int), 0

            window = self.recent[key]
            while window and now - window[0] >= 60:   # 划掉 60 秒以前的
                window.popleft()

            if self.global_daily >= self.global_per_day:
                return "今天的体验人数已经满了，请明天再来试试，或直接联系我们的门市同事。"
            if self.daily[key] >= self.per_day:
                return f"今天已经发了 {self.per_day} 则讯息，达到每人每日上限，请明天再来试试。"
            if len(window) >= self.per_minute:
                wait = math.ceil(60 - (now - window[0]))   # 最旧那一则满 60 秒，就空出一个位子（无条件进位）
                return f"讯息发得太快了，请等 {wait} 秒再试。"

            window.append(now)
            self.daily[key] += 1
            self.global_daily += 1
            return None


chat_limiter = RateLimiter(
    per_minute=int(os.getenv("CHAT_LIMIT_PER_MINUTE", "8")),
    per_day=int(os.getenv("CHAT_LIMIT_PER_DAY", "60")),
    global_per_day=int(os.getenv("CHAT_LIMIT_GLOBAL_PER_DAY", "300")),
)

# 部署到网上时，请求常常先经过代理（例如 Render、Cloudflare），后端看到的 IP 都是代理的。
# 代理会把真正的 IP 写在 X-Forwarded-For 标头。可是这个标头任何人都能自己乱写，
# 所以只有确定前面真的有代理时，才在 .env 设 TRUST_PROXY=true 去相信它。
TRUST_PROXY = os.getenv("TRUST_PROXY", "").strip().lower() == "true"


def client_ip(request):
    """这个请求来自哪个 IP。"""
    if TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()   # 第一个 = 最原始的顾客
    return request.client.host if request.client else "unknown"
