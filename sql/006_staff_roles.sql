-- ============================================================
-- 把 Supabase Auth 帐号设成员工，才能登录员工后台（staff_auth.py 会检查 role）
-- Mark Supabase Auth accounts as staff so they can log in to the staff pages (staff_auth.py checks the role)
--
-- 步骤（在 Supabase 后台做）：
-- Steps (in the Supabase dashboard):
-- 1. Authentication → Users → Add user → Create new user
--    建员工帐号（例如前台 Amy、店长 Jessica），勾选 Auto Confirm User，密码自己设
--    Create the staff accounts (e.g. front desk Amy, manager Jessica), tick Auto Confirm User, set your own passwords
-- 2. Authentication → Sign In / Providers → 关掉「Allow new users to sign up」（不让陌生人自己注册）
--    Authentication → Sign In / Providers → turn off "Allow new users to sign up" (no self sign-up)
-- 3. 把下面的邮箱换成刚建的帐号，然后在 SQL Editor 执行
--    Replace the emails below with the accounts you created, then run this in the SQL Editor
--
-- 为什么用 app_metadata？用户自己改不了它（只有后台能改），所以不能把自己升级成员工。
-- Why app_metadata? Users cannot change it themselves (only the dashboard can), so nobody can promote themselves.
-- ============================================================

update auth.users
set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"role": "staff"}'::jsonb,
    raw_user_meta_data = coalesce(raw_user_meta_data, '{}'::jsonb) || '{"name": "前台 Amy"}'::jsonb
where email = 'amy@example.com';

update auth.users
set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"role": "admin"}'::jsonb,
    raw_user_meta_data = coalesce(raw_user_meta_data, '{}'::jsonb) || '{"name": "店长 Jessica"}'::jsonb
where email = 'jessica@example.com';

-- 检查：应该看到两行，role 是 staff / admin
-- Check: you should see two rows with role staff / admin
select email, raw_app_meta_data ->> 'role' as role, raw_user_meta_data ->> 'name' as name
from auth.users
where raw_app_meta_data ->> 'role' in ('staff', 'admin');
