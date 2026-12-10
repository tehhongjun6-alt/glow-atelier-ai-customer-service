-- ============================================================
-- 日历补做用的栏位
-- Columns for retrying Google Calendar writes
-- 已经在 Supabase 执行过（migration：calendar_retry）。
-- Already applied in Supabase (migration: calendar_retry).
--
-- 数据库是真正的资料，日历只是给门市同事看的副本。
-- The database is the real data; the calendar is only a copy for store staff.
-- 日历写失败时，预约照样成功。这些栏位用来记下"日历还没跟上"，
-- 留给以后的自动补做功能（每分钟找出待补做的预约，照数据库补到日历）。
-- If the calendar write fails the booking still succeeds. These columns record that the calendar is behind,
-- ready for an automatic retry job (find pending bookings every minute and copy them to the calendar).
-- 目前的代码还没有用到它们（见 booking/bookings.py 开头的说明）。
-- The current code does not use them yet (see the notes at the top of booking/bookings.py).
-- ============================================================

alter table public.bookings
  add column if not exists calendar_pending  boolean not null default false,   -- 日历还没跟上 / calendar not synced yet
  add column if not exists calendar_attempts int     not null default 0,       -- 补做失败几次 / failed retry count
  add column if not exists calendar_error    text;                             -- 最后一次失败的原因 / last error message

-- 平常几乎都是 false，用部分索引只记 true 的那几笔
-- Almost always false, so a partial index stores only the true rows
create index if not exists bookings_calendar_pending_idx
  on public.bookings (id) where calendar_pending;
