"""检索
Search

三种检索方法：
Three search methods:
- vector_search()：向量检索（理解意思）
- vector_search(): vector search (understands meaning)
- keyword_search()：关键词检索（对准字词）
- keyword_search(): keyword search (matches exact words)
- hybrid_search()：混合检索（两种一起用，再用 RRF 合并排名）
- hybrid_search(): hybrid search (both together, rankings merged with RRF)

真正的比较和排序都在 Supabase 的 SQL 函数里完成，
The actual comparing and ranking happen in Supabase SQL functions;
Python 只负责把问题送过去、把结果拿回来。
Python only sends the question and fetches the results.
"""

from rag.embeddings import embed_query
from supabase_db import supabase


def vector_search(question, top_k=5, embedding=None):
    """向量检索：把问题变成向量，找出意思最接近的几块。
    Vector search: turn the question into a vector and find the chunks closest in meaning.

    embedding：已经算好的问题向量（评估时用，避免同一题重复调用 Gemini）。
    embedding: a precomputed question vector (used by evaluations so Gemini is not called twice for one question).
    """
    response = supabase.rpc("match_documents", {
        "query_embedding": embedding or embed_query(question),
        "match_count": top_k,
        "min_similarity": 0.0,
    }).execute()
    return response.data


def keyword_search(question, top_k=5):
    """关键词检索：用 PGroonga 把问题切成词（中文按两个字一组），
    Keyword search: PGroonga splits the question into terms (Chinese in pairs of characters)
    找出包含最多这些词的块。
    and finds the chunks containing the most of them.
    """
    response = supabase.rpc("keyword_search", {
        "query_text": question,
        "match_count": top_k,
    }).execute()
    return response.data


def hybrid_search(question, top_k=5, candidates=20, embedding=None):
    """混合检索：向量和关键词各取前 20 名，用 RRF 合并成一份排名。
    Hybrid search: take the top 20 from vector and keyword search and merge them into one ranking with RRF.

    RRF 分数 = 1/(60 + 向量名次) + 1/(60 + 关键词名次)
    RRF score = 1/(60 + vector rank) + 1/(60 + keyword rank)
    两边都排得前面的块，分数最高。
    Chunks ranked high on both sides score highest.
    """
    response = supabase.rpc("hybrid_search", {
        "query_text": question,
        "query_embedding": embedding or embed_query(question),
        "match_count": top_k,
        "candidate_count": candidates,
    }).execute()
    return response.data


# ---------- 测试：比较三种检索方法 / test: compare the three search methods ----------
if __name__ == "__main__":
    questions = [
        "雾眉几钱？",
        "我有 pimple 很多，应该做什么 facial？",
        "can book 星期一吗？",
        "有没有 student discount？",
        "Lash Lift 可以维持多久？",
    ]

    for q in questions:
        print(f"\n❓ {q}")

        print("   【向量】", " | ".join(r["title"] for r in vector_search(q, 3)))
        print("   【关键词】", " | ".join(r["title"] for r in keyword_search(q, 3)))

        print("   【混合 RRF】")
        for r in hybrid_search(q, 3):
            v = r["vector_rank"] or "-"
            k = r["keyword_rank"] or "-"
            print(f"      {r['rrf_score']:.4f}  {r['title']}（向量第 {v} 名，关键词第 {k} 名）")
