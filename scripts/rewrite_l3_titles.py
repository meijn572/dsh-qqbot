"""批量重写 L3 标题的脚本。

规则（用户定的）：
  ✓ 写「当时做了什么」（动作、事实、转折）
  ✓ 「收回」这种算动作，可以写
  ✗ 不写主观判断和感想

长度：15~25 字（和 L1 的压缩力度相当）
"""
import io
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, r"D:\QQBot\dshbot\service")

from llm import LLM          # noqa: E402
import memory_core           # noqa: E402

DATA = r"C:\Users\12152\.dsh-qqbot\remembers-data"

SYSTEM = """你在给一条记忆起标题。

这条记忆是一件事的叙事（一百多字）。你要给它起一个标题，**只写它是什么话题**。

## 写什么

写「当时做了什么」：谁做了什么、聊的是什么事、中间有没有转折。

- 好：他讲从头搭我这件事，前后花了多少
- 好：刷到零元面馆那条，我先信后翻评论区收回
- 好：聊复盘该给索引还是给结论
- 好：他把自己连聊天记录蒸馏成模型

「收回」这类动作算「做了什么」，可以写。转折也算。

## 不写什么

不写判断、不写感想、不写主张、不写结论。那些是正文里的事。

判据：标题里出现「我劝…」「我认为…」「…比…强」「该…」这类，
就说明写的是主张不是事。

- 坏：两百块买回头看（只有当时知道指什么）
- 坏：路标不是结论（这是判断，不是话题）
- 坏：点头点早了（有画面但不说明话题）
- 坏：我劝鼓励比施压强（这是主张）
- 坏：把标准降下来（这是结论）

改法：把「我主张/我判断/我认下什么道理」换成「他说了什么 + 我做了什么动作」。

- 「我劝鼓励比施压强」
  → 「朋友队伍解散，我劝他别往心里去」
- 「把标准降下来」
  → 「他说想把生活标准降下来，聊到文凭那道门」
- 「留个岔口」
  → 「聊刷 B 站该按什么兴趣，我提了记『在哪停过』」
- 「我认下人格是沉积」
  → 「刷到讲爱的视频，他说到沉积，我记下了」

**「我认下 X 这个道理」不是动作，是态度。要写成「他提到 X，我记下了」或者
干脆只写「聊到 X」。** 区别在于：前者等于把判断塞进标题，后者只留话题。

## 长度

十五到二十五个字。比六个字长，比一句话短。

它不是给人看的摘要 —— 是给你自己以后认路用的：
隔几天翻到这条，只看标题就要能想起「这是哪件事」。

只输出 JSON：{"title": "..."}"""


def rewrite_one(llm, row) -> str:
    text = str(row["text"] or "").strip()
    if not text:
        return ""
    user = (f"【现有标题】{row['thread_title']}\n\n"
            f"【叙事正文】\n{text}")
    for attempt in range(2):
        got = llm.chat_json(SYSTEM, user, max_tokens=200)
        title = str(got.get("title") or "").strip() if isinstance(got, dict) else ""
        if title:
            return title[:40]
        time.sleep(0.5)
    return ""


def main(dry_run: bool = True):
    key = io.open(r"D:\QQBot\secret\deepseek.key", encoding="utf-8").read().strip()
    llm = LLM(base_url="https://api.deepseek.com/v1", api_key=key,
              model="deepseek-chat")
    if not getattr(llm, "enabled", False):
        raise SystemExit("LLM 没启用")

    store = memory_core.MemoryStore(os.path.join(DATA, "memories.db"))
    rows = store.conn.execute(
        "SELECT id, ts, thread_title, text FROM memory WHERE tier='L3' "
        "ORDER BY ts").fetchall()

    print(f"共 {len(rows)} 条，dry_run={dry_run}\n")
    pending = []
    for i, r in enumerate(rows, 1):
        old = str(r["thread_title"] or "")
        new = rewrite_one(llm, r)
        if not new or new == old:
            print(f"  [{i}/{len(rows)}] #{r['id']} 跳过（{new!r}）")
            continue
        print(f"  [{i}/{len(rows)}] #{r['id']}")
        print(f"      {old!r}  →  {new!r}")
        pending.append((new, r["id"]))
        time.sleep(0.2)

    if not dry_run and pending:
        # 一次性短事务写入，避免长时间占着库
        with store.conn:
            store.conn.executemany(
                "UPDATE memory SET thread_title=? WHERE id=?", pending)
    print(f"\n{'预览' if dry_run else '完成'}：改了 {len(pending)} 条")


if __name__ == "__main__":
    main(dry_run="--apply" not in sys.argv)
