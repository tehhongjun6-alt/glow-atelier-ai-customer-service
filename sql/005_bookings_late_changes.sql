-- ============================================================
-- 24 小时内改期的次数
-- Number of reschedules made within 24 hours of the appointment
-- 已经在 Supabase 执行过（migration：bookings_late_changes）。
-- Already applied in Supabase (migration: bookings_late_changes).
--
-- 店规：24 小时内每个预约可以免费改一次；第二次会被当作取消。
-- Store rule: within 24 hours a booking can be changed once for free; a second change counts as a cancellation.
-- booking/bookings.py 用这个栏位检查，第二次就挡下并请顾客联系门市。
-- booking/bookings.py checks this column and blocks the second change, asking the customer to contact the store.
-- ============================================================

alter table public.bookings add column if not exists late_changes int not null default 0;
