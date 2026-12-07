"""数据库连线（supabase_db.py）：整个项目只在这里连一次 Supabase

谁要用数据库，就 from supabase_db import supabase：
- rag/store.py、rag/search.py：知识库（documents 表）
- booking/bookings.py：预约（bookings 表）

为什么要独立一个文件？（单一职责：一个文件只负责一件事）
原本的项目把连线写在 rag/store.py 里，预约功能只好去"借" RAG 的文件，
结果预约明明跟 RAG 无关，却要依赖它。抽出来以后，大家都只依赖这个文件。

为什么不直接叫 supabase.py？会和安装的 supabase 套件同名，
下面的 from supabase import create_client 就会找到这个文件自己，程序跑不起来。
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

# 读取 .env 里的 SUPABASE_URL 和 SUPABASE_SECRET_KEY
load_dotenv(Path(__file__).resolve().parent / ".env")

# Secret key 可以绕过数据库的权限检查（RLS），所以只能在后端使用，绝对不能放进前端
supabase = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SECRET_KEY"))
