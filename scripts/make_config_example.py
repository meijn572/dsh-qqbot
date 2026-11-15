"""从线上 config.json 生成 config.example.json。

示例文件很久没跟上了：还留着 split_min_chars / persona_reflect /
profile_refresh_days 这些早就删掉的键，也完全没有 schedule / budget /
segment / delivery 这几段。照着它部署会一路走默认值。

这个脚本把机器相关的值换成占位符，其余（含 _doc 说明）原样保留。
跑法：python scripts/make_config_example.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "config.json"
OUT = ROOT / "config.example.json"

# 跟这台机器绑定的，示例里换成占位符
PLACEHOLDERS = {
    "onebot_http": "http://127.0.0.1:3001",
    "onebot_ws": "ws://127.0.0.1:3001",
    "dsh_base": "http://127.0.0.1:60773",
    "cmem_base": "http://127.0.0.1:8081",
    "cwd": "C:/path/to/dshbot",
    "dsh_home": "C:/Users/you/.dsh-qqbot",
    "state_file": "C:/Users/you/.dsh-qqbot/state.json",
    "log_dir": "C:/path/to/dshbot/logs",
    "runtime_dir": "C:/path/to/dshbot/runtime",
    "bridge_python": "C:/path/to/python.exe",
    "panel_python": "C:/path/to/python.exe",
    "dsh_exe": "C:/path/to/dsh.exe",
    "qq_exe": "C:/Program Files/Tencent/QQNT/QQ.exe",
    "snowluma_dir": "C:/path/to/SnowLuma",
    "deepseek_key_file": "C:/path/to/secret/deepseek.key",
    "siliconflow_key_file": "C:/path/to/secret/siliconflow.key",
    "onebot_token_file": "C:/path/to/secret/onebot.token",
    "dsh_token_file": "C:/path/to/secret/dsh.token",
    "bot_qq": 10000000,
    "allowed_users": [10000000],
    "allowed_groups": [100000001],
}


def scrub(node):
    """把任何字符串里剩下的私人路径换掉（嵌套段落里也有）。"""
    if isinstance(node, str):
        for bad, good in (("12152", "you"), ("C:\\\\Users", "C:/Users")):
            node = node.replace(bad, good)
        return node.replace("\\", "/") if node.startswith("C:") else node
    if isinstance(node, list):
        return [scrub(x) for x in node]
    if isinstance(node, dict):
        return {k: scrub(v) for k, v in node.items()}
    return node


def main() -> None:
    cfg = json.loads(LIVE.read_text(encoding="utf-8"))
    for key, value in PLACEHOLDERS.items():
        if key in cfg:
            cfg[key] = value
    cfg = scrub(cfg)

    old = {}
    if OUT.exists():
        old = json.loads(OUT.read_text(encoding="utf-8"))
    dropped = sorted(set(old) - set(cfg))
    if dropped:
        print("示例里删掉这些已经废弃的键：", ", ".join(dropped))

    OUT.write_text(json.dumps(cfg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写出 {OUT.name}：{len(cfg)} 个键")


if __name__ == "__main__":
    main()
