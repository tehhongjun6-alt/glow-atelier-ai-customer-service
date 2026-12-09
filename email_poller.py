"""网页「邮箱」分页的开关：在后端里开一个背景线程，每 60 秒检查一次 Gmail
The switch on the web "Email" tab: a background thread in the backend that checks Gmail every 60 seconds

- 预设是「关」：后端启动（或改代码自动重载）之后都是关着的，不会自己去读信箱
- Off by default: after the backend starts (or reloads on a code change) it is off and never reads the inbox on its own
- 打开：开一个背景线程，每一轮调用 email_worker.run_once()（真的会回信）
- On: starts a background thread that calls email_worker.run_once() every round (really sends replies)
- 关闭：通知线程停下来；正在处理的那一轮会先做完
- Off: tells the thread to stop; a round already in progress finishes first
- 同一时间最多只有一个线程（用锁保护），连按两次「开」也不会重复回信
- At most one thread at a time (protected by a lock), so pressing "on" twice never sends duplicate replies

安全规则（只看公司信箱、不碰旧信、加标签……）全部在 email_worker.py，这里只负责"什么时候跑"。
All safety rules (company inbox only, no old mail, labels...) live in email_worker.py; this file only decides when to run.
⚠️ 开关要员工登录才能用（api.py 的 require_staff）。
⚠️ The switch requires a staff login (require_staff in api.py).
⚠️ 开着这个开关时，不要同时在终端跑 email_worker.py，两边可能会抢着回同一封信。
⚠️ While the switch is on, do not also run email_worker.py in a terminal, or both may answer the same email.

为什么要"锁"（threading.Lock）？
Why a lock (threading.Lock)?
    按「开」「关」的是网页请求的线程，跑信箱的是背景线程，两边会同时读写 _thread、_stop。
    The on/off buttons run in web request threads while the inbox runs in a background thread, and both read and write _thread and _stop.
    锁 = 一次只让一个人进去改，避免"两边同时以为没有线程 → 各开一个 → 同一封信回两次"。
    A lock lets only one side change them at a time, avoiding "both think there is no thread → each starts one → an email is answered twice".
"""

import threading
from datetime import datetime

import email_worker
from booking import rules


class EmailPoller:
    def __init__(self, run_once=email_worker.run_once, interval=email_worker.POLL_SECONDS):
        self._run_once = run_once
        self.interval = interval
        self._lock = threading.Lock()
        # Event = 一个"旗子"：举起来（set）就代表要停
        # Event = a flag: raising it (set) means "stop"
        self._stop = threading.Event()
        self._thread = None
        # 上次成功检查完的时间
        # The time of the last successful check
        self.last_check = None
        # 上一轮的错误（成功一轮就清掉）
        # The last round's error (cleared after a successful round)
        self.last_error = None

    @property
    def running(self):
        with self._lock:
            return self._thread is not None and not self._stop.is_set()

    def start(self):
        with self._lock:
            self._stop.clear()
            # 线程还在（例如刚按关、这一轮还没做完）就沿用它，不开第二个
            # If the thread is still alive (e.g. just switched off, round not finished), reuse it instead of starting a second one
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="email-poller", daemon=True)
                self._thread.start()
                email_worker.say(f"邮箱自动回复：开启（每 {self.interval} 秒检查一次）")

    def stop(self):
        with self._lock:
            if self._thread is not None and not self._stop.is_set():
                email_worker.say("邮箱自动回复：关闭")
            self._stop.set()

    def _loop(self):
        while True:
            with self._lock:
                if self._stop.is_set():
                    self._thread = None
                    return
            try:
                self._run_once(dry_run=False)
                self.last_check = datetime.now(rules.TIMEZONE)
                self.last_error = None
            # 网络断了、授权过期……下一轮再试，不要整个停掉
            # Network down, authorisation expired... try again next round instead of stopping completely
            except Exception as error:
                email_worker.say(f"⚠️ 邮箱自动回复：这一轮出错，等下一轮再试：{type(error).__name__}: {error}")
                self.last_error = f"{type(error).__name__}: {error}"
            # 睡到下一轮；按「关」会马上醒来
            # Sleep until the next round; switching off wakes it immediately
            self._stop.wait(self.interval)

    def status(self):
        """给前端「邮箱」分页看的状态。
        Status for the frontend "Email" tab.
        """
        try:
            address = email_worker.gmail.company_address()
        except RuntimeError as error:
            address, self.last_error = None, str(error)
        return {
            "running": self.running,
            "address": address,
            "interval_seconds": self.interval,
            "last_check": self.last_check.strftime("%Y-%m-%d %H:%M:%S") if self.last_check else None,
            "last_error": self.last_error,
        }


poller = EmailPoller()
