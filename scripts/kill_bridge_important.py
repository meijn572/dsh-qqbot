"""删桥接里 important 那套：关系复盘已经搬到后端。

    important_check_loop / important_file_loop / growth_important import / create_task
    外加六个只定义没用的 IMPORTANT_* 常量
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")
TARGET = r"D:\QQBot\dshbot\bridge.py"

KILLS = [
    '''async def important_check_loop(dsh: Dsh) -> None:
    await growth_important.loop(
        lambda prompt: maintenance_turn(dsh, OWNER_CHAT_KEY, prompt, task="important"),
        sched("important_check") or {},
    )


''',
    '''async def important_file_loop(dsh: Dsh) -> None:
    await growth_important.file_loop()


''',
    "from qqbot.domains.growth import important as growth_important\n",
    "    asyncio.create_task(important_check_loop(dsh))\n",
    "    asyncio.create_task(important_file_loop(dsh))\n",
    '''IMPORTANT_BEGIN = "<!-- persona-important:begin -->"
IMPORTANT_END = "<!-- persona-important:end -->"
IMPORTANT_USER_BEGIN = "<!-- user-important:begin -->"
IMPORTANT_USER_END = "<!-- user-important:end -->"
IMPORTANT_STORE = DSH_HOME / "persona-roles" / "state" / "important.json"
IMPORTANT_MAX = 8
''',
]

src = io.open(TARGET, encoding="utf-8-sig").read()
for block in KILLS:
    n = src.count(block)
    if n != 1:
        print(f"次数不对（{n}）：{block.splitlines()[0][:56]}")
        continue
    src = src.replace(block, "")
    print("删了:", block.splitlines()[0].strip()[:52])

io.open(TARGET, "w", encoding="utf-8").write(src)
print("已写回")
