"""Local, post-run only. No scripts, remote images, markdown interpretation or online evaluator."""
import json
from html import escape
from prepare import PRIVATE, digest, load, check


def render(root):
    split = root/"split"
    meta = load(split/"manifest.json")
    for name in ("questions.json","reference.json"):
        check(digest(split/name)==meta["sha256"][name], "Frozen input changed")
    questions = load(split/"questions.json")
    reference = load(split/"reference.json")
    run = load(root/"observations.json")
    turns = run["turns"]
    check(0<len(turns)<=len(questions)==len(reference), "No comparable turns")
    page = ['''<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Companion · 本机对照</title>
<style>body{max-width:1100px;margin:3em auto;padding:0 2%;font:16px/1.65 system-ui;color:#203136}
section{border-top:1px solid #b6c4bf;padding:1em 0}pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}
div{display:grid;gap:1em;grid-template-columns:repeat(auto-fit,minmax(min(350px,100%),1fr))}
article{background:#eef5f3;padding:0 1em;border-radius:.6em}article+article{background:#f7f4ec}
summary{cursor:pointer}b{color:#844216}</style>
<h1>Companion · 本机对照</h1><p>原版模型、记忆状态和系统提示未核实。请结合语境差异阅读。</p>''']

    def info(obj):
        return "<pre>"+escape(json.dumps(obj,ensure_ascii=False,indent=2))+"</pre>"
    page.append(info(run["summary"]))
    for i,t in enumerate(turns):
        check(t["mid"]==questions[i]["mid"],"Wrong holdout alignment")
        answer = "\n\n".join(a["text"] for a in reference[i])
        page.append(f'<section><h2>Q{i+1}</h2><pre>{escape(questions[i]["text"])}</pre>'
                    f'<div><article><h3>GPT 当时回答</h3><pre>{escape(answer)}</pre></article>'
                    f'<article><h3>Companion 实际回答</h3><pre>{escape(t["reply"])}</pre></article></div>'
                    f'<b>{"上下文分岔" if t["diverged"] else ""}</b><pre>{escape(t["notes"])}</pre>'
                    f'<details><summary>召回、交付、工具、耗时和用量</summary>{info(t["trace"])}</details></section>')
    with (root/"comparison.html").open("x",encoding="utf8") as f:
        f.write("".join(page))


if __name__=="__main__":
    render(PRIVATE)
