"""部署校验：运行目录的核心文件和仓库是否一致。

## 为什么需要

上次 STYLE 常量那个 bug（panel_readers.py 缺了三个常量定义，
引用还在）查了很久，原因是「实际跑的代码」和「git 里看到的」不是一回事：
运行目录有自己的一份拷贝，早就和仓库漂移了。

现在启动脚本已经改成直接跑仓库代码（start-dshbot.ps1:98-99），
运行目录只剩 .venv-win 和一批历史文件。但那些历史文件留着，
下次有人以为「跑的是运行目录那份」，就会重蹈覆辙。

## 校验什么

一、仓库有、运行目录也有的文件 → 内容必须一致
二、仓库有、运行目录没有的     → 提示（可能是新增的）
三、运行目录有、仓库没有的     → 提示（可能是垃圾，也可能漏提交）

## 怎么用

  python scripts/check_deploy.py          # 只看报告
  python scripts/check_deploy.py --fix    # 把不一致的从仓库覆盖过去
"""
from __future__ import annotations

import io
import os
import shutil
import sys

REPO_ROOT = r"D:\QQBot\dshbot"
REPO_SVC = os.path.join(REPO_ROOT, "service")
LIVE_SVC = os.path.join(os.path.expanduser("~"), ".dsh-qqbot",
                        "remembers-service")

# 子目录里也要比对的
SUBDIRS = ("api", "tasks", "persona", "prompts", "memory")


def files_in(root: str, rel: str = "") -> dict[str, str]:
    """root 下所有 .py 的相对路径 → 绝对路径。"""
    out: dict[str, str] = {}
    base = os.path.join(root, rel) if rel else root
    if not os.path.isdir(base):
        return out
    for name in os.listdir(base):
        p = os.path.join(base, name)
        relp = os.path.join(rel, name) if rel else name
        if os.path.isdir(p):
            if name.startswith("_") or name in ("__pycache__", ".venv-win",
                                                "archive", "scripts"):
                continue
            if not rel and name not in SUBDIRS:
                continue
            out.update(files_in(root, relp))
        elif name.endswith(".py"):
            out[relp] = p
    return out


def read(p: str) -> str:
    try:
        return io.open(p, encoding="utf-8", errors="replace").read()
    except Exception:  # noqa: BLE001
        return ""


def main() -> int:
    fix = "--fix" in sys.argv

    repo = files_in(REPO_SVC)
    live = files_in(LIVE_SVC)

    same, differ, only_repo, only_live = [], [], [], []
    for rel, rp in sorted(repo.items()):
        lp = live.get(rel)
        if not lp:
            only_repo.append(rel)
        elif read(rp) == read(lp):
            same.append(rel)
        else:
            differ.append(rel)

    for rel in sorted(live):
        if rel not in repo:
            only_live.append(rel)

    print(f"仓库 {REPO_SVC}")
    print(f"运行 {LIVE_SVC}")
    print(f"\n仓库 {len(repo)} 个 .py，运行目录 {len(live)} 个\n")

    print(f"  一致          {len(same):>3} 个")
    print(f"  内容不同      {len(differ):>3} 个" + ("   ← 危险" if differ else ""))
    print(f"  只在仓库有    {len(only_repo):>3} 个")
    print(f"  只在运行有    {len(only_live):>3} 个")

    if differ:
        print("\n内容不同的文件：")
        for rel in differ:
            rp = repo[rel]
            lp = live[rel]
            a, b = read(rp), read(lp)
            print(f"  {rel}")
            print(f"    仓库 {len(a):>7,} 字 / 运行 {len(b):>7,} 字 "
                  f"（差 {len(b) - len(a):+,}）")

    if only_repo:
        print("\n只在仓库有（运行目录缺）：")
        for rel in only_repo:
            print(f"  {rel}")

    if only_live:
        print("\n只在运行目录有（仓库没有）：")
        shown = 0
        for rel in only_live:
            if shown >= 25:
                print(f"  … 还有 {len(only_live) - shown} 个")
                break
            print(f"  {rel}")
            shown += 1

    # 结论
    print()
    if differ:
        print("✗ 运行目录和仓库不一致 —— 实际跑的是仓库那份，"
              "但两边不一致说明有人改过运行目录，或者同步漏了。")
        if fix:
            print("  正在用仓库覆盖…")
            for rel in differ:
                dst = live[rel]
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(repo[rel], dst)
                print(f"    覆盖 {rel}")
            print("  完成。重启服务后生效。")
        else:
            print("  加 --fix 用仓库覆盖。")
        return 1
    if only_repo:
        print("△ 仓库有而运行目录没有（新文件）。")
        if fix:
            print("  正在补过去…")
            for rel in only_repo:
                dst = os.path.join(LIVE_SVC, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(repo[rel], dst)
                print(f"    新增 {rel}")
            print("  完成。重启服务后生效。")
            return 0
        print("  加 --fix 补过去。跑起来的其实是仓库那份，不影响运行。")
        return 0
    print("✓ 一致。运行目录的核心文件和仓库完全相同。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
