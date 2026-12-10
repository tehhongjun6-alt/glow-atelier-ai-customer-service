-- ============================================================
-- 知识库的数据表和向量检索函数
-- Knowledge base table and vector search function
-- 已经在 Supabase 执行过（migration：create_documents_table、create_match_documents_function）。
-- Already applied in Supabase (migrations: create_documents_table, create_match_documents_function).
-- 换新的 Supabase 项目时，按编号顺序在 SQL Editor 执行 001 → 009 就能重建数据库。
-- On a new Supabase project, run 001 → 009 in order in the SQL Editor to rebuild the database.
-- ============================================================


-- ---------- 第 1 部分：开启向量功能 ----------
-- ---------- Part 1: turn on vectors ----------
-- Postgres 本身不认识"向量"，要装 pgvector 扩展才能存向量、算相似度。
-- Postgres does not know vectors by itself; the pgvector extension stores them and measures similarity.
create extension if not exists vector with schema extensions;


-- ---------- 第 2 部分：知识库表 ----------
-- ---------- Part 2: knowledge base table ----------
-- 每一行 = 知识库里的一块（一个 ## 标题）
-- Each row = one chunk of the handbook (one ## heading)
create table public.documents (
  id          bigint generated always as identity primary key,  -- 自动编号 / auto number
  source      text not null,                     -- 来自哪个文件 / source file, e.g. glow_atelier.md
  category    text,                              -- 大分类 / category, e.g. "脸部护理（Facial）"
  title       text not null,                     -- ## 标题 / ## heading
  content     text not null,                     -- 这一块的完整内容 / full text of the chunk
  embedding   extensions.vector(768) not null,   -- Gemini 生成的 768 维向量 / 768-dim Gemini embedding
  created_at  timestamptz not null default now() -- 建立时间 / created time
);

-- 开启 RLS（行级安全）但不加规则 = 前端的公开 key 读不到，只有后端的 Secret key 能读写。
-- RLS on with no policies = the public frontend key cannot read it; only the backend secret key can.
alter table public.documents enable row level security;

-- 向量索引（HNSW）：资料变多时，相似度搜索仍然很快；用"余弦距离"比较。
-- Vector index (HNSW): keeps similarity search fast as data grows; compares by cosine distance.
create index documents_embedding_idx
  on public.documents using hnsw (embedding extensions.vector_cosine_ops);

-- 重新导入时要"删掉某个文件的旧资料"，按 source 找会更快。
-- Re-importing deletes a file's old chunks first; this makes finding them by source fast.
create index documents_source_idx on public.documents (source);


-- ---------- 第 3 部分：向量检索函数 ----------
-- ---------- Part 3: vector search function ----------
-- 传入"问题的向量"，返回最相似的几块。Python 调用：supabase.rpc("match_documents", {...})
-- Takes the question's vector and returns the most similar chunks. Python: supabase.rpc("match_documents", {...})
create or replace function public.match_documents (
  query_embedding extensions.vector(768),  -- 问题的向量 / question vector
  match_count     int   default 5,         -- 最多返回几块 / max chunks returned
  min_similarity  float default 0.5        -- 低于这个相似度的不要 / drop chunks below this similarity
)
returns table (
  id         bigint,
  category   text,
  title      text,
  content    text,
  similarity float
)
language sql
stable                                   -- 只读不写 / read-only, lets Postgres optimise
set search_path = public, extensions     -- 固定搜索路径（安全建议）/ fixed search path (security advice)
as $$
  select
    d.id,
    d.category,
    d.title,
    d.content,
    -- <=> 是余弦"距离"（0 = 完全一样）；1 - 距离 = 相似度（1 = 完全一样）
    -- <=> is cosine distance (0 = identical); 1 - distance = similarity (1 = identical)
    1 - (d.embedding <=> query_embedding) as similarity
  from public.documents d
  where 1 - (d.embedding <=> query_embedding) >= min_similarity
  order by d.embedding <=> query_embedding   -- 距离越小越前面 / closest first
  limit match_count;
$$;

-- 只让后端（service_role）调用，前端和未登录的人都不能调用。
-- Only the backend (service_role) may call it; the frontend and anonymous users cannot.
revoke execute on function public.match_documents(extensions.vector, int, float)
  from public, anon, authenticated;
