"""检索评估：给 RAG 的"找资料"打分数
Retrieval evaluation: scores how well RAG finds information

只考"检索"，不考 AI 的回答：
Only retrieval is tested, not the AI's answers:
    题库每一题 = 问题 + 标准答案（应该找到哪一块资料的标题）
    Each question = a question + the expected answer (the title of the chunk that should be found)
    → 每一题都跑一次检索（和顾客问问题时用的是同一个 search）
    → Each question runs one search (the same search used for customer questions)
    → 看标准答案排第几名
    → See where the expected chunk ranks
    → 换算成分数
    → Convert that into a score

分数（只算"资料里有答案"的题）：
Scores (only questions whose answer is in the knowledge base):
    Hit@1 / Hit@3 / Hit@5：标准答案在前 1 / 3 / 5 名的比例
    Hit@1 / Hit@3 / Hit@5: share of questions with the expected chunk in the top 1 / 3 / 5
        Hit@5 = 模型看不看得到答案（我们每次交 5 块给模型）→ 及格线
        Hit@5 = whether the model can see the answer (we give it 5 chunks each time) → the pass line
        Hit@1 = 对的资料是不是排第一、不会被别的资料抢走
        Hit@1 = whether the right chunk ranks first, not pushed down by others
    MRR：标准答案名次的倒数，全部平均。第 1 名 = 1 分，第 2 名 = 0.5，第 3 名 = 0.33……没找到 = 0
    MRR: the average of 1 / rank of the expected chunk. Rank 1 = 1, rank 2 = 0.5, rank 3 = 0.33... not found = 0
    Full@5：要两块以上资料才答得完整的题（need_all），每一块都要进前 5 名才算
    Full@5: for questions needing two or more chunks (need_all), every chunk must be in the top 5

比较两种检索方法：
Two search methods are compared:
    vector = 只用向量（意思相近）
    vector = vectors only (similar meaning)
    hybrid = 向量 + 关键字 + RRF 合并（agent 现在用的就是这个）
    hybrid = vectors + keywords merged with RRF (what the agent uses)

题库（evals 文件夹里）：
Question sets (in the evals folder):
    rag_questions.json        基础题 30 题
    rag_questions.json        30 basic questions
    rag_questions_hard.json   难题 30 题（有难度、need_all）
    rag_questions_hard.json   30 hard questions (with difficulty, need_all)
    每题的 split：dev = 可以看结果来调整；holdout = 最后验证用，不能看了结果再改系统
    Each question's split: dev = may be tuned against; holdout = final check only, never tune the system to it

用法（在项目文件夹里）：
Usage (in the project folder):
    python -m evals.run_rag                                   考基础题
    python -m evals.run_rag                                   run the basic set
    python -m evals.run_rag --questions rag_questions_hard.json   考难题
    python -m evals.run_rag --questions rag_questions_hard.json   run the hard set
报告会存成 evals/report_rag_基础题.md 或 evals/report_rag_hard.md。
The report is saved as evals/report_rag_基础题.md or evals/report_rag_hard.md.

不花聊天模型的额度：只用 Gemini embedding（每题 1 次）+ Supabase 查询，只读不写。
Uses no chat model budget: only Gemini embeddings (one per question) + Supabase queries, read-only.
"""

import argparse
import json
from pathlib import Path

from rag.chunker import chunk_file
from rag.embeddings import embed_query
from rag.search import hybrid_search, vector_search

EVAL_DIR = Path(__file__).resolve().parent
KNOWLEDGE_FILE = EVAL_DIR.parent / "knowledge_base" / "glow_atelier.md"
# 每种方法看前 20 名：标准答案排第 6–20 名时，MRR 还能给一点分数，也看得出"差多远"
# Each method looks at the top 20: when the expected chunk ranks 6–20, MRR still gives some credit and shows how far off it is
TOP = 20


# ---------- ① 考试前先检查考卷 / check the question set before testing ----------
def check_exam(questions):
    """标准答案的标题打错一个字，检索永远找不到，会被误算成"答错"。所以考之前先对一次。
    A one-character typo in an expected title can never be found and would count as a miss, so titles are checked first.
    """
    titles = {c["title"] for c in chunk_file(KNOWLEDGE_FILE)}
    problems = [f"{q['id']}：知识库里没有「{t}」这个标题" for q in questions for t in q["expected"] if t not in titles]
    if problems:
        raise SystemExit("考卷有问题，先修好再考：\n  " + "\n  ".join(problems))


# ---------- ② 考试：每一题跑两种检索，记下标准答案排第几名 ----------
# ---------- ② Test: run both searches per question and record the expected chunk's rank ----------
def take_exam(questions):
    results = {"vector": [], "hybrid": []}
    for i, q in enumerate(questions, 1):
        print(f"  {i}/{len(questions)} {q['question']}")
        # 问题变成向量：两种方法共用，只调用 Gemini 一次
        # Turn the question into a vector once, shared by both methods (one Gemini call)
        embedding = embed_query(q["question"])

        vector_rows = vector_search(q["question"], top_k=TOP, embedding=embedding)
        hybrid_rows = hybrid_search(q["question"], top_k=TOP, candidates=TOP, embedding=embedding)

        for method, rows in (("vector", vector_rows), ("hybrid", hybrid_rows)):
            titles = [r["title"] for r in rows]
            # 每一块标准答案各排第几名（没进前 20 名 = None）
            # The rank of each expected chunk (not in the top 20 = None)
            ranks = {t: (titles.index(t) + 1 if t in titles else None) for t in q["expected"]}
            found = [r for r in ranks.values() if r]
            results[method].append({
                **q,
                # 有好几块标准答案时，任何一块排最前面的那个名次
                # With several expected chunks, the best rank among them
                "rank": min(found) if found else None,
                "ranks": ranks,
                "top_titles": titles[:5],
                # 向量相似度（0–1，越高越像）。只有 vector 有，用来看"没答案的题"分不分得出来
                # Vector similarity (0–1, higher = closer). Vector only; shows whether unanswerable questions can be told apart
                "top1_similarity": rows[0].get("similarity") if rows and method == "vector" else None,
            })
    return results


# ---------- ③ 改考卷：名次 → 分数 / grading: rank → score ----------
def score(results):
    # 没答案的题不算（根本没有"对的那一块"）
    # Unanswerable questions are skipped (there is no "right chunk")
    answerable = [r for r in results if r["expected"]]
    n = len(answerable)
    if n == 0:
        return None

    def hit(k):
        return sum(1 for r in answerable if r["rank"] and r["rank"] <= k) / n

    mrr = sum(1 / r["rank"] for r in answerable if r["rank"]) / n
    return {"n": n, "hit@1": hit(1), "hit@3": hit(3), "hit@5": hit(5), "mrr": mrr}


# ---------- ④ 写成绩单 / write the report card ----------
def score_table(title, groups, results):
    lines = [f"## {title}", "", "| 组别 | 方法 | 题数 | Hit@1 | Hit@3 | Hit@5 | MRR |", "|---|---|---|---|---|---|---|"]
    for group_name, keep in groups:
        for method, rows in results.items():
            s = score([r for r in rows if keep(r)])
            if s:
                lines.append(f"| {group_name} | {method} | {s['n']} | {s['hit@1']:.2f} | {s['hit@3']:.2f} | "
                             f"{s['hit@5']:.2f} | {s['mrr']:.2f} |")
    return lines + [""]


def build_report(results, questions_name):
    sample = results["vector"]
    lines = [f"# 检索评估报告（题库：{questions_name}）", "",
             "只算资料里有答案的题。Hit@K = 标准答案在前 K 名的比例；MRR = 标准答案名次倒数的平均。", ""]

    lines += score_table("全部", [("全部", lambda r: True)], results)
    lines += score_table("按题组（dev／holdout）", [(s, lambda r, s=s: r["split"] == s) for s in ("dev", "holdout")], results)

    levels = [d for d in ("medium", "hard", "very_hard") if any(r.get("difficulty") == d for r in sample)]
    if levels:
        lines += score_table("按难度", [(d, lambda r, d=d: r.get("difficulty") == d) for d in levels], results)

    # 要两块资料才答得完整的题：每一块都要进前 5 名
    # Questions needing two chunks: every chunk must be in the top 5
    if any(r.get("need_all") for r in sample):
        lines += ["## 要两块以上资料的题（Full@5：每一块都要进前 5 名）", "",
                  "| 方法 | 题号 | 问题 | 每块资料的名次 | Full@5 |", "|---|---|---|---|---|"]
        for method, rows in results.items():
            for r in (x for x in rows if x.get("need_all")):
                full = all(rank and rank <= 5 for rank in r["ranks"].values())
                ranks = "、".join(f"{t}：{rank or '没进前 20'}" for t, rank in r["ranks"].items())
                lines.append(f"| {method} | {r['id']} | {r['question']} | {ranks} | {'✅' if full else '❌'} |")
        lines.append("")

    # 错题：标准答案没排第 1 名的，列出来看为什么
    # Misses: questions whose expected chunk was not first, listed to see why
    lines += ["## 错题（标准答案没排第 1 名）", "",
              "| 方法 | 题号 | 问题 | 标准答案排第几 | 实际前 3 名 |", "|---|---|---|---|---|"]
    for method, rows in results.items():
        for r in rows:
            if r["expected"] and r["rank"] != 1:
                lines.append(f"| {method} | {r['id']} | {r['question']} | {r['rank'] or f'前 {TOP} 名都没有'} | "
                             f"{' / '.join(r['top_titles'][:3])} |")
    lines.append("")

    # 没答案的题：检索还是会硬找出最像的几块。看相似度能不能把"有答案""没答案"分开
    # Unanswerable questions: search still returns the closest chunks. Check whether similarity separates answerable from unanswerable
    has = [r["top1_similarity"] for r in sample if r["expected"]]
    no = [r for r in sample if not r["expected"]]
    if has and no:
        no_sims = [r["top1_similarity"] for r in no]
        lines += ["## 没答案的题：相似度分得出来吗？", "",
                  "| 组别 | 题数 | 第 1 名相似度：最低 | 平均 | 最高 |", "|---|---|---|---|---|",
                  f"| 资料里有答案 | {len(has)} | {min(has):.3f} | {sum(has) / len(has):.3f} | {max(has):.3f} |",
                  f"| 资料里没答案 | {len(no)} | {min(no_sims):.3f} | {sum(no_sims) / len(no_sims):.3f} | {max(no_sims):.3f} |", "",
                  "没答案那组的**最高**比有答案那组的**最低**还低 → 中间可以放一个门槛，低于门槛就当\"查不到\"。",
                  "两组重叠 → 单靠相似度挡不住，要靠 prompt 规则 4（查不到就老实说）。", "",
                  "| 题号 | 没答案的问题 | 检索硬找出来的第 1 名 | 相似度 |", "|---|---|---|---|"]
        for r in no:
            lines.append(f"| {r['id']} | {r['question']} | {r['top_titles'][0]} | {r['top1_similarity']:.3f} |")

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", default="rag_questions.json", help="题库文件（放在 evals 文件夹里）")
    args = parser.parse_args()

    questions = json.loads((EVAL_DIR / args.questions).read_text(encoding="utf-8"))["questions"]
    check_exam(questions)
    print(f"考卷没问题，开始考 {len(questions)} 题：")
    results = take_exam(questions)

    report = build_report(results, args.questions)
    name = "基础题" if args.questions == "rag_questions.json" else Path(args.questions).stem.removeprefix("rag_questions_")
    report_file = EVAL_DIR / f"report_rag_{name}.md"
    report_file.write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"报告已存到 {report_file}")


if __name__ == "__main__":
    main()
