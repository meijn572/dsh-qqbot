"""画像提示词里的组 key 从四个旧的换成十个新的。"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")
TARGET = r"D:\QQBot\dshbot\service\prompts\profile.py"

PAIRS = [
    (
        '''stable_facts  他计算机专业大四，在准备毕业论文
appearance    他说话短，习惯一句一句发
preferences   他玩王者荣耀和 KPL，常看比赛
values        他说陪伴和约定比告白更重，这个退不了''',
        '''身份角色与社会关系图谱   他计算机专业大四，在准备毕业论文
习惯、仪式与生活节律     他说话短，习惯一句一句发
兴趣、能力与审美偏好     他玩王者荣耀和 KPL，常看比赛
价值观、动机与意义感     他说陪伴和约定比告白更重，这个退不了''',
    ),
    (
        'add    {"op":"add","group":"preferences","text":"他宿舍有把从家里带来的吉他，最近在练《晴天》前奏"}',
        'add    {"op":"add","group":"interest","text":"他宿舍有把从家里带来的吉他，最近在练《晴天》前奏"}',
    ),
    (
        '  {"op":"add","group":"stable_facts","text":"..."},',
        '  {"op":"add","group":"identity","text":"..."},',
    ),
    (
        "group 只能是 stable_facts / appearance / preferences / values 之一。",
        "group 只能是这十个之一：\n"
        "  stable_traits  values    emotion   cognition  relationship\n"
        "  boundary       identity  rhythm    interest   narrative",
    ),
]

src = io.open(TARGET, encoding="utf-8-sig").read()
for old, new in PAIRS:
    n = src.count(old)
    if n != 1:
        print(f"次数不对（{n}）：{old.splitlines()[0][:50]}")
        continue
    src = src.replace(old, new)
    print("改了:", old.splitlines()[0][:46])

io.open(TARGET, "w", encoding="utf-8").write(src)
print("已写回")
