"""切块（Chunking）
Chunking

把一份 Markdown 知识库切成很多小块：
Splits a Markdown knowledge base into many small chunks:
- 每个 `## 标题` 是一块
- Each `## heading` is one chunk
- 每块记下自己属于哪个 `# 大分类`
- Each chunk records which `# category` it belongs to
- 分隔线 `---` 不算内容
- Divider lines `---` are not content
"""

import re
from pathlib import Path

# 用来去掉大分类前面的中文编号："一、公司介绍" → "公司介绍"
# Removes the Chinese numbering before a category: "一、公司介绍" → "公司介绍"
CATEGORY_NUMBER = re.compile(r"^[一二三四五六七八九十]+、\s*")


def chunk_markdown(text, source):
    chunks = []      # 存所有切好的块 / all finished chunks
    category = ""    # 目前的大分类（# 标题） / current category (# heading)
    title = ""       # 目前这一块的标题（## 标题） / current chunk title (## heading)
    lines = []       # 目前这一块的内容 / current chunk's lines

    def save_current():
        """把手上这一块存进 chunks（手上没有块就什么都不做）。
        Save the current chunk into chunks (does nothing if there is no current chunk).
        """
        if title:
            chunks.append({
                "source": source,
                "category": category,
                "title": title,
                "content": "\n".join(lines).strip(),
            })

    for line in text.splitlines():

        if line.startswith("## "):
            # 遇到新的 ## 标题：先存上一块，再开始新的一块
            # A new ## heading: save the previous chunk, then start a new one
            save_current()
            title = line[3:].strip()
            lines = [line]

        elif line.startswith("# "):
            # 遇到新的 # 大分类：也要先存上一块！
            # A new # category: the previous chunk must be saved first too!
            # 不然上一块会被算进新的分类，还会把后面的内容接进去
            # Otherwise the previous chunk would be counted under the new category and swallow the following content
            save_current()
            title = ""
            lines = []
            category = CATEGORY_NUMBER.sub("", line[2:].strip())

        elif line.strip() == "---":
            # 分隔线只是排版用的，不是内容
            # Dividers are only for layout, not content
            continue

        elif title:
            lines.append(line)

    # 文件读完了，最后一块还在手上，要存起来
    # End of file: the last chunk is still pending, so save it
    save_current()

    return chunks


def chunk_file(path):
    """读一个 .md 文件并切块。
    Read a .md file and split it into chunks.
    """
    path = Path(path)
    return chunk_markdown(path.read_text(encoding="utf-8"), path.name)


# ---------- 测试：直接运行这个文件时才会执行 / test: runs only when this file is run directly ----------
if __name__ == "__main__":
    project_dir = Path(__file__).resolve().parent.parent.parent
    path = project_dir / "knowledge_base" / "glow_atelier.md"

    chunks = chunk_file(path)
    lengths = [len(c["content"]) for c in chunks]

    print(f"📄 {path.name}")
    print(f"切成 {len(chunks)} 块，每块 {min(lengths)}–{max(lengths)} 字，平均 {sum(lengths) // len(lengths)} 字\n")
    for i, c in enumerate(chunks, 1):
        print(f"{i:>2}. [{c['category']}] {c['title']}（{len(c['content'])} 字）")

    # 把切块结果存成 JSON，方便在 VS Code 里打开检查
    # Save the chunks as JSON so they are easy to inspect in VS Code
    import json
    output_path = project_dir / "backend" / "output" / "chunks.json"
    # 没有 output 资料夹就建一个
    # Create the output folder if it does not exist
    output_path.parent.mkdir(exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False, indent=2)
    print(f"\n已存到 {output_path}")
