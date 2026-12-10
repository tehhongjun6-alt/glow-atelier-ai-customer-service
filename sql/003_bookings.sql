-- ============================================================
-- 预约记录表
-- Bookings table
-- 已经在 Supabase 执行过（migration：create_bookings_table）。
-- Already applied in Supabase (migration: create_bookings_table).
--
-- 为什么 Google Calendar 之外还要一张表？
-- Why a table as well as Google Calendar?
-- - 日历给人看：门市同事打开日历就看得到当天的预约
--   The calendar is for people: store staff see the day's bookings
-- - 数据库给程序用：查顾客的预约、核对电话、算时段还剩几个位、给员工后台使用
--   The database is for the program: find a customer's bookings, check phone numbers, count free places, feed the staff pages
-- 两边用 google_event_id 对应。
-- The two are linked by google_event_id.
-- ============================================================

create table public.bookings (
  id               bigint generated always as identity primary key,
  booking_code     text not null unique,         -- 给顾客的预约编号 / booking code for the customer, e.g. GA-7K3M9Q
  customer_name    text not null,
  phone            text not null,                -- 只存数字 / digits only, e.g. 0123456789
  email            text not null,                -- 用来寄确认信 / used for the confirmation email
  service          text not null,                -- 服务名称（booking/services.py）/ service name (booking/services.py)
  beautician       text,                         -- 美容师 / beautician
  notes            text,                         -- 备注，例如过敏、怀孕周数 / notes, e.g. allergies, weeks pregnant
  start_at         timestamptz not null,
  end_at           timestamptz not null,
  status           text not null default 'confirmed' check (status in ('confirmed', 'cancelled')),
  google_event_id  text,                         -- 对应的 Google Calendar 活动 / matching Google Calendar event
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  check (end_at > start_at)
);

-- 和 documents 一样：开 RLS 不加规则，只有后端的 Secret key 能读写（顾客资料更要保护）
-- Same as documents: RLS with no policies, only the backend secret key can read or write (customer data)
alter table public.bookings enable row level security;

-- 查"某个时段有几个预约"（只看有效的预约）
-- Count bookings in a time slot (active bookings only)
create index bookings_time_idx on public.bookings (start_at, end_at) where status = 'confirmed';
-- 用电话找顾客的预约
-- Find a customer's bookings by phone
create index bookings_phone_idx on public.bookings (phone);
