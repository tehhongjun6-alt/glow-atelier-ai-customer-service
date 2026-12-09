"""数据库连线（supabase_db.py）：整个项目只在这里连一次 Supabase
Database connection (supabase_db.py): the whole project connects to Supabase only here

谁要用数据库，就 from supabase_db import supabase：
Anything that needs the database uses from supabase_db import supabase:
- rag/store.py、rag/search.py：知识库（documents 表）
- rag/store.py, rag/search.py: the knowledge base (documents table)
- booking/bookings.py：预约（bookings 表）
- booking/bookings.py: bookings (bookings table)

为什么要独立一个文件？（单一职责：一个文件只负责一件事）
Why a separate file? (single responsibility: one file, one job)
如果把连线写在 rag/store.py 里，预约功能就只好去"借" RAG 的文件，
If the connection lived in rag/store.py, the booking code would have to borrow the RAG file,
预约明明跟 RAG 无关，却要依赖它。抽出来以后，大家都只依赖这个文件。
depending on RAG even though it has nothing to do with it. With this file, everything depends only on it.

为什么不直接叫 supabase.py？会和安装的 supabase 套件同名，
Why not call it supabase.py? It would share its name with the installed supabase package,
下面的 from supabase import create_client 就会找到这个文件自己，程序跑不起来。
so from supabase import create_client would find this file itself and the program would fail.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

# 读取 .env 里的 SUPABASE_URL 和 SUPABASE_SECRET_KEY
# Read SUPABASE_URL and SUPABASE_SECRET_KEY from .env
load_dotenv(Path(__file__).resolve().parent / ".env")

# Secret key 可以绕过数据库的权限检查（RLS），所以只能在后端使用，绝对不能放进前端
# The secret key bypasses database permission checks (RLS), so it is backend-only and must never reach the frontend
supabase = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SECRET_KEY"))
