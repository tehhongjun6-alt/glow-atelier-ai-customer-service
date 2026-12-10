-- ============================================================
-- 转人工工单
-- Human handoff tickets
-- 已经在 Supabase 执行过（migration：create_handoffs_table）。
-- Already applied in Supabase (migration: create_handoffs_table).
--
-- 状态只能照顺序往前走：
-- Status only moves forward:
--   processing（等同事接手）→ accepted（同事按"接受"）→ resolved（同事按"处理完毕"）
--   processing (waiting for staff) → accepted (staff clicked accept) → resolved (staff marked it done)
-- 顺序由 handoff/handoffs.py 用代码检查。
-- The order is checked in code by handoff/handoffs.py.
-- channel 后来多允许 'telegram'，见 009_handoffs_telegram.sql。
-- channel later also allows 'telegram'; see 009_handoffs_telegram.sql.
-- ============================================================

create table public.handoffs (
  id               bigint generated always as identity primary key,
  ticket_code      text not null unique,          -- 给顾客的工单编号 / ticket code for the customer, e.g. HO-7K3M9Q
  channel          text not null check (channel in ('chat', 'email')),   -- 从哪里来 / where it came from
  reason           text not null check (reason in (
                     'complaint',      -- 投诉、不满意 / complaint
                     'medical',        -- 过敏、皮肤不适 / allergy or skin reaction
                     'refund',         -- 退款、配套、储值纠纷 / refunds, packages, prepaid credit
                     'request_human',  -- 顾客要求真人 / customer asked for a person
                     'cannot_answer',  -- 资料里没有、AI 答不了 / not in the handbook, AI cannot answer
                     'other')),
  summary          text not null,                  -- AI 写的摘要 / AI-written summary for staff
  customer_name    text,
  contact          text not null,                  -- 电话或电邮 / phone or email
  email_thread_id  text,                           -- 电邮渠道的 Gmail 对话（转人工后 AI 不再回）/ Gmail thread (AI stops replying after handoff)
  booking_code     text,                           -- 相关的预约 / related booking, if any
  conversation     jsonb not null default '[]'::jsonb,   -- 转人工前的完整对话 / full conversation before the handoff
  status           text not null default 'processing'
                     check (status in ('processing', 'accepted', 'resolved')),
  assigned_to      text,                           -- 哪位同事接手 / staff member handling it
  staff_note       text,                           -- 同事的处理记录 / staff notes
  created_at       timestamptz not null default now(),
  accepted_at      timestamptz,
  resolved_at      timestamptz
);

-- 顾客资料，一样只给后端读写
-- Customer data: backend only, same as the other tables
alter table public.handoffs enable row level security;

-- 后台列表：按状态、时间排
-- Staff list: sorted by status and time
create index handoffs_status_idx on public.handoffs (status, created_at);
-- 电邮渠道：查某个对话有没有未处理完的工单
-- Email channel: check whether a thread has an open ticket
create index handoffs_thread_idx on public.handoffs (email_thread_id) where email_thread_id is not null;
