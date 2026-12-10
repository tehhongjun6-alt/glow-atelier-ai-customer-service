-- ============================================================
-- 关键词检索（PGroonga）+ 混合检索（RRF）
-- Keyword search (PGroonga) + hybrid search (RRF)
-- 已经在 Supabase 执行过（migration：enable_pgroonga_keyword_index、create_keyword_and_hybrid_search、
--   keyword_search_filter_common_words、hybrid_search_ties_share_rank、keyword_search_english_stopwords）。
-- Already applied in Supabase (migrations: enable_pgroonga_keyword_index, create_keyword_and_hybrid_search,
--   keyword_search_filter_common_words, hybrid_search_ties_share_rank, keyword_search_english_stopwords).
-- 这份文件是最新的版本。要先执行 001_documents.sql。
-- This file is the latest version. Run 001_documents.sql first.
-- ============================================================


-- ---------- 关键词检索 ----------
-- ---------- Keyword search ----------

-- Postgres 自带的全文检索按"空格"分词，中文句子没有空格，所以搜不到。
-- Postgres' built-in full-text search splits on spaces, and Chinese has none, so it finds nothing.
-- PGroonga 支持中文：把中文按"两个字一组"（Bigram）切词，例如 星期一 → 星期、期一
-- PGroonga handles Chinese by cutting it into two-character pieces (bigrams), e.g. 星期一 → 星期, 期一
create extension if not exists pgroonga with schema extensions;

-- 在 content 栏位建 PGroonga 全文索引
-- PGroonga full-text index on content
create index documents_content_pgroonga_idx
  on public.documents using pgroonga (content extensions.pgroonga_text_full_text_search_ops_v2);

-- 关键词检索函数：把问题切成词，去掉太常见的词，找出包含最多这些词的块。
-- Keyword search: split the question into words, drop words that are too common, return the chunks with the most hits.
--
-- 为什么要去掉常见词？
-- Why drop common words?
--   "有没有 student discount？" 唯一命中的词是"没有"，它出现在 13 块里，
--   结果 13 块不相关的资料在 RRF 里把正确答案挤到第 6 名。所以用两种方法过滤：
--   For "有没有 student discount？" the only hit was "没有", found in 13 chunks,
--   and those 13 unrelated chunks pushed the right answer to 6th place in RRF. So two filters:
--   1. 停用词表：问句里常见、没有区分度的词（中文、英文、马来西亚口语语气词）
--      Stop words: common question words with no meaning on their own (Chinese, English, Malaysian particles)
--   2. 文档频率过滤：出现在超过 15% 的块里的词太常见，不拿来搜（和 BM25 的 IDF 同一个概念）
--      Document frequency: a word found in more than 15% of chunks is too common to search on (same idea as IDF in BM25)
--   英文停用词的例子："can I bring my baby along?" 里的 "no" 曾命中"缺席（No-show）"。
--   English example: in "can I bring my baby along? no one can jaga her", "no" used to match the No-show section.
-- 过滤后一个词都不剩，就返回空，混合检索会自动只看向量的结果。
-- If no words are left, it returns nothing and hybrid search falls back to the vector results.
create or replace function public.keyword_search (
  query_text    text,
  match_count   int   default 5,
  max_doc_ratio float default 0.15   -- 出现在超过这个比例的块里的词不拿来搜 / skip words in more than this share of chunks
)
returns table (
  id       bigint,
  category text,
  title    text,
  content  text,
  score    float   -- 命中几个词（越多越相关）/ number of matched words (more = more relevant)
)
language sql
stable
set search_path = public, extensions
set enable_seqscan = off   -- 强制使用 PGroonga 索引，pgroonga_score 才有分数 / force the index so pgroonga_score works
as $$
  -- 1. 把问题切成词。"can book 星期一吗？" → can, book, 星期, 期一, 一吗
  --    去掉单个字（例如"吗"）和标点，它们太常见，没有区分度
  -- 1. Split the question. "can book 星期一吗？" → can, book, 星期, 期一, 一吗
  --    Drop single characters (e.g. "吗") and punctuation: too common to mean anything
  with raw_terms as (
    select distinct t->>'value' as word
    from unnest(pgroonga_tokenize(query_text,
                                  'tokenizer', 'TokenBigram',
                                  'normalizer', 'NormalizerAuto')) t
    where char_length(t->>'value') >= 2
      and (t->>'value') ~ '[[:alnum:]]'
  ),
  -- 2. 去掉停用词，以及出现在太多块里的词（例如"星期"出现在 22 块，"期一"只有 8 块 → 留下"期一"）
  -- 2. Drop stop words and words found in too many chunks (e.g. "星期" is in 22 chunks, "期一" in 8 → keep "期一")
  terms as (
    select coalesce(array_agg(r.word), '{}') as words
    from raw_terms r
    where r.word <> all (array[
            -- 中文问句常用词 / common Chinese question words
            '什么','没有','有没','可以','怎么','怎样','多少','哪里','哪个','请问','应该','我们','你们','我想','是不','不是',
            -- 英文常用词（PGroonga 会先转成小写）/ common English words (PGroonga lower-cases first)
            'no','not','can','could','will','would','should','do','does','did','is','are','am','was','be','been',
            'the','an','and','or','but','if','so','to','of','in','on','at','for','with','from','by','about','as',
            'it','its','this','that','these','those','there','here','what','which','who','how','when','where','why',
            'me','my','you','your','we','our','us','he','she','her','him','his','they','them','their',
            'one','any','some','all','have','has','had','get','got','want','need','please','pls','ok','okay',
            'just','also','then','than','too','very','day',
            -- 马来西亚口语语气词 / Malaysian colloquial particles
            'ah','lah','leh','lor','meh'])
      and (select count(*) from documents d where d.content &@ r.word)
          <= (select count(*) from documents) * max_doc_ratio
  )
  -- 3. &@| = "包含其中任何一个词"；pgroonga_score = 命中了几个词
  -- 3. &@| = "contains any of these words"; pgroonga_score = how many words matched
  select d.id, d.category, d.title, d.content,
         pgroonga_score(d.tableoid, d.ctid)::float as score
  from documents d
  where d.content &@| (select words from terms)
  order by score desc, d.id
  limit match_count;
$$;


-- ---------- 混合检索（RRF）----------
-- ---------- Hybrid search (RRF) ----------

-- 向量和关键词各取前 candidate_count 名，用 RRF（Reciprocal Rank Fusion）合并：
-- Take the top candidate_count from vector and keyword search and merge with RRF (Reciprocal Rank Fusion):
--   RRF 分数 = 1/(rrf_k + 向量名次) + 1/(rrf_k + 关键词名次)
--   RRF score = 1/(rrf_k + vector rank) + 1/(rrf_k + keyword rank)
-- 只出现在一边的块，另一边算 0 分。
-- A chunk found by only one side gets 0 from the other.
create or replace function public.hybrid_search (
  query_text      text,
  query_embedding extensions.vector(768),
  match_count     int default 5,
  candidate_count int default 20,
  rrf_k           int default 60
)
returns table (
  id           bigint,
  category     text,
  title        text,
  content      text,
  vector_rank  bigint,   -- 向量检索排第几（null = 没进前几名）/ vector rank (null = not in the top list)
  keyword_rank bigint,   -- 关键词检索排第几 / keyword rank
  rrf_score    float
)
language sql
stable
set search_path = public, extensions
as $$
  with vector_results as (          -- 向量检索的前 N 名 / top N by vector
    select d.id,
           row_number() over (order by d.embedding <=> query_embedding) as rank
    from documents d
    order by d.embedding <=> query_embedding
    limit candidate_count
  ),
  keyword_results as (              -- 关键词检索的前 N 名 / top N by keyword
    -- 用 rank() 而不是 row_number()：同分的块名次相同，不会随便给其中一块加分。
    -- rank() instead of row_number(): tied chunks share a rank, so none gets a random boost.
    select k.id,
           rank() over (order by k.score desc) as rank
    from keyword_search(query_text, candidate_count) k
  ),
  fused as (                        -- 合并：full outer join 让只出现在一边的也保留 / merge, keeping one-sided hits
    select coalesce(v.id, k.id) as id,
           v.rank as vector_rank,
           k.rank as keyword_rank,
           coalesce(1.0 / (rrf_k + v.rank), 0)
             + coalesce(1.0 / (rrf_k + k.rank), 0) as rrf_score
    from vector_results v
    full outer join keyword_results k on v.id = k.id
  )
  select d.id, d.category, d.title, d.content,
         f.vector_rank, f.keyword_rank, f.rrf_score::float
  from fused f
  join documents d on d.id = f.id
  order by f.rrf_score desc, f.vector_rank nulls last   -- 同分时向量排名靠前的优先 / on ties, better vector rank first
  limit match_count;
$$;

-- 只让后端（service_role）调用
-- Only the backend (service_role) may call these
revoke execute on function public.keyword_search(text, int, float) from public, anon, authenticated;
revoke execute on function public.hybrid_search(text, extensions.vector, int, int, int) from public, anon, authenticated;
