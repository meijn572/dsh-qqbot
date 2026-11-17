"""把现有画像的 27 条按新的十组重排。

映射是人工定的 —— 这一步只做一次，之后由 profile 任务自己维护。
先干跑看结果，加 --write 才落库。
"""
import re
import sys
import time

sys.path.insert(0, r"C:\Users\12152\.dsh-qqbot\remembers-service")
sys.stdout.reconfigure(encoding="utf-8")
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
BACKUP_DIR = r"C:\Users\12152\.dsh-qqbot\persona-roles\state"

# 新的一节 → 它的条目
GROUPS = [
    ("稳定特质与气质", [
        "主人遇大决定会先问一句再表态，不急着下结论",
        "主人刷到东西习惯先自己看完再判断，二创也是看完才说「开源才是未来」",
        "主人看事情习惯站两边各想一遍，先弄明白各自的处境再说话",
    ]),
    ("价值观、动机与意义感", [
        "主人认为优秀和吃苦只是换甜的手段，终点是三十岁攒够钱退休",
        "主人觉得上班累主要因为时间不归自己",
        "主人认为让人变强靠鼓励，不靠压力",
        "主人认为严格落实休假对人有益，人有精力消费，经济才循环得起来",
        "主人认为二创正经的和无意义的掺在一起反而更有自由感，笑里能装下别的东西才耐用",
        "主人带过队，认为局内先坚定执行，想法留到复盘再讲",
        "主人觉得结婚了又很快离、把彩礼转账算成赠予分走钱那种事，吃亏的一方连说理的地方都没有",
    ]),
    ("情绪模式与调节方式", []),
    ("认知风格与决策方式", [
        "主人深夜写代码最顺，说「自己说了算还能立刻看见变化」，觉得这更像玩",
        "主人喜欢讲极早退休那类内容，尤其吃「每月少花一块、所需本金少四百多」这种落在数字上的换算法",
    ]),
    ("关系模式与依恋倾向", [
        "主人看 KPL 希望有人陪着一起看",
        "主人累了会说躺一会儿，但一躺就容易刷手机刷过去",
    ]),
    ("边界、敏感点与防御机制", []),
    ("身份角色与社会关系图谱", [
        "主人是计算机专业的大四学生，QQ 名九歌",
        "主人最近在准备毕业论文，已经拿回双选协议",
    ]),
    ("习惯、仪式与生活节律", [
        "主人常熬到凌晨两三点才睡，上午十一点左右起，冬天起来还能再睡回笼觉",
        "主人说话短，习惯一句一句发，不太写长段",
        "主人习惯用梗和表情包说话，喜欢连着甩一批图来逗人",
        "主人吃饭常把早饭省掉并成「早午饭」，或者拖到下午才吃第一顿",
    ]),
    ("兴趣、能力与审美偏好", [
        "主人玩王者荣耀和无畏契约，常看 KPL 比赛",
        "主人放假在家常做饭，拿手的是笋干炒肉、辣椒炒肉、炒豆子、炒空心菜这类家常小炒，"
        "硬菜一般只打下手，主人刚开始做饭时怕没熟常炒过头",
        "主人喜欢许嵩的歌，觉得《如果当时》高潮那段的戏腔很有意境",
        "主人喜欢一本正经的荒诞反差和冷幽默，爱收藏表情包",
        "主人认为弹幕和评论占六成乐子",
        "主人爱白饭梗，拿「被追着喂饭」「肥鱼酒馆」这类说法开玩笑",
        "主人爱吃家里炒的菜，还会拿「咸了就哈气」自嘲",
    ]),
    ("自我叙事、目标与成长阶段", []),
]


def render() -> str:
    out = []
    for title, items in GROUPS:
        if not items:
            continue          # 空组不写进画像：模型看到空标题会以为要填
        out.append(f"**{title}**")
        out.extend(f"- {x}" for x in items)
        out.append("")
    return "\n".join(out).strip()


def main() -> None:
    store = MemoryStore(DB)
    old = store.get_user_profile()

    path = f"{BACKUP_DIR}\\user_profile-before-ten-groups-{time.strftime('%Y%m%d-%H%M%S')}.md"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(old)
    print("备份:", path.rsplit("\\", 1)[-1])
    print()

    # 校验：原画像里的条目是否都搬到了
    old_items = {l.strip()[2:].strip() for l in old.splitlines() if l.strip().startswith("- ")}
    new_items = set()
    for _, items in GROUPS:
        for x in items:
            new_items.add(x.strip())
    missing = old_items - new_items
    extra = new_items - old_items
    print(f"原 {len(old_items)} 条 → 新 {len(new_items)} 条")
    if missing:
        print("!! 没搬过去的:")
        for m in missing:
            print("   ", m[:70])
    if extra:
        print("!! 新多出来的（应该没有）:")
        for e in extra:
            print("   ", e[:70])

    new = render()
    print()
    print("=== 新画像 ===")
    print(new)
    print()
    print(f"字数 {len(new)}（原 {len(old)}）")

    if "--write" in sys.argv:
        store.set_user_profile(new)
        print("\n已写入")
    else:
        print("\n（dry：加 --write 才落库）")
    store.close()


if __name__ == "__main__":
    main()
