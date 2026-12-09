import { useEffect, useState } from "react";
import { api, type TelegramStatus } from "../api";

// 「Telegram」分页：Telegram 客服机器人的开关（预设关闭）。样式沿用「邮箱」分页。
// The "Telegram" tab: the switch for the Telegram support bot (off by default). It reuses the "Email" tab's styles.
export default function TelegramPanel() {
  const [status, setStatus] = useState<TelegramStatus | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  // 打开这个分页时，每 10 秒更新一次状态
  // While this tab is open, refresh the status every 10 seconds
  useEffect(() => {
    const load = () =>
      api.telegramStatus().then((s) => { setStatus(s); setError(""); }).catch((e) => setError((e as Error).message));
    load();
    const timer = setInterval(load, 10_000);
    return () => clearInterval(timer);
  }, []);

  async function toggle() {
    if (!status) return;
    setSaving(true);
    setError("");
    try {
      setStatus(await (status.running ? api.telegramStop() : api.telegramStart()));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  if (!status) return error ? <p className="panel-error">{error}</p> : <p className="panel-loading">载入中……</p>;

  return (
    <div className="email-panel">
      <div className="email-switch-row">
        <div>
          <h3 className="email-title">Telegram 客服机器人</h3>
          <p className="panel-intro">
            打开后，顾客在 Telegram 传讯息给机器人，AI 会<strong>马上回答</strong>（也能预约、转人工）。
            后端重启后会自动回到「关」。按「关」之后最多 25 秒才会完全停下。
          </p>
        </div>
        <button
          role="switch"
          aria-checked={status.running}
          aria-label="Telegram 客服机器人"
          className={status.running ? "switch is-on" : "switch"}
          disabled={saving || !status.configured}
          onClick={toggle}
        >
          <span className="switch-knob" />
          <span className="switch-text">{status.running ? "开" : "关"}</span>
        </button>
      </div>

      <dl className="facts">
        <dt>状态</dt>
        <dd>{status.running ? "运行中" : "已关闭"}</dd>
        <dt>机器人</dt>
        <dd>
          {status.username ? (
            <a href={`https://t.me/${status.username}`} target="_blank" rel="noreferrer">@{status.username}</a>
          ) : status.configured ? "（查不到，看下面的错误）" : "（还没设定 TELEGRAM_SUPPORT_BOT_TOKEN）"}
        </dd>
        <dt>对话中的顾客</dt>
        <dd>{status.chats} 位</dd>
        <dt>已回覆</dt>
        <dd>{status.handled} 则</dd>
        <dt>上次检查</dt>
        <dd>{status.last_check ?? "还没检查过"}</dd>
      </dl>

      {status.last_error && <p className="panel-error email-error">出错：{status.last_error}</p>}
      {error && <p className="panel-error email-error">{error}</p>}
    </div>
  );
}
