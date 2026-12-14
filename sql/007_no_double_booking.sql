-- ============================================================
-- 防重复预约：由数据库保证"同一位美容师、同一段时间，只能有一笔有效预约"
-- No double booking: the database guarantees one active booking per beautician per time slot
-- 已经在 Supabase 执行过（migration：no_double_booking）。
-- Already applied in Supabase (migration: no_double_booking).
--
-- 为什么不只靠程序检查？
-- Why not rely on the code check alone?
-- - 两位顾客同一瞬间订同一位美容师，两边的检查都会通过、都写进去 → 重复预约
--   Two customers booking the same beautician at the same moment both pass the check and both get saved
-- - 开多台服务器时更明显。数据库只有一个，规则写在数据库，谁都绕不过去
--   Worse with several servers. There is only one database, so a rule there cannot be bypassed
--
-- 为什么只管美容师就够了？
-- Why is checking beauticians enough?
-- - 每笔预约一定会分配一位美容师（booking/bookings.py 的 _pick_beautician）
--   Every booking gets a beautician (_pick_beautician in booking/bookings.py)
-- - 店里 6 位美容师 < 同时最多 8 位顾客，所以美容师不重复 = 名额一定不会超过
--   6 beauticians < 8 customers at once, so no overlapping beautician means capacity is never exceeded
-- - 淋浴间 2 间，身体去角质只有 2 位美容师会做，所以也不会超过
--   2 shower rooms, and only 2 beauticians do body scrubs, so showers never overflow either
-- ============================================================

-- exclude 约束要一起比较"等于（=）"和"时间重叠（&&）"，需要这个扩展
-- The exclude constraint compares "equal" (=) and "overlaps" (&&) together, which needs this extension
create extension if not exists btree_gist;

alter table public.bookings
  add constraint bookings_no_double_booking
  exclude using gist (
    beautician with =,                              -- 同一位美容师 / same beautician
    tstzrange(start_at, end_at, '[)') with &&       -- 时间重叠；[) = 15:00 结束和 15:00 开始不算重叠 / overlap; [) means 15:00 end and 15:00 start do not overlap
  )
  where (status = 'confirmed');                     -- 只看有效的预约 / active bookings only

-- 撞到这条规则时 Postgres 回传错误代码 23P01，
-- booking/bookings.py 看到这个代码就告诉顾客"刚刚有人订走了这个时段"。
-- When this rule is hit Postgres returns error code 23P01,
-- and booking/bookings.py tells the customer the slot was just taken.
