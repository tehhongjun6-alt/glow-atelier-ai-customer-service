-- 第 13 课：工单的"渠道"多允许 telegram（Telegram 客服机器人开的工单）
-- 原本（原本项目 backend/sql/004_handoffs.sql）只允许 'chat'、'email'，Telegram 的工单会被数据库挡下。
-- 只是多允许一个值：原本的工单、原本项目都不受影响。
-- 已经在 Supabase 执行过（migration 名称：handoffs_allow_telegram_channel）。

alter table public.handoffs drop constraint handoffs_channel_check;
alter table public.handoffs add constraint handoffs_channel_check
    check (channel in ('chat', 'email', 'telegram'));
