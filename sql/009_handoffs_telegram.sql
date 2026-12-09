-- 工单的"渠道"多允许 telegram（Telegram 客服机器人开的工单）
-- Allow telegram as a ticket channel (tickets opened by the Telegram support bot)
-- 之前（sql/004_handoffs.sql）只允许 'chat'、'email'，Telegram 的工单会被数据库挡下。
-- Before this (sql/004_handoffs.sql) only 'chat' and 'email' were allowed, so Telegram tickets were rejected by the database.
-- 只是多允许一个值：已有的工单不受影响。
-- It only allows one more value: existing tickets are not affected.
-- 已经在 Supabase 执行过（migration 名称：handoffs_allow_telegram_channel）。
-- Already applied in Supabase (migration name: handoffs_allow_telegram_channel).

alter table public.handoffs drop constraint handoffs_channel_check;
alter table public.handoffs add constraint handoffs_channel_check
    check (channel in ('chat', 'email', 'telegram'));
