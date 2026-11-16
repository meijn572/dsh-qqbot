"""体检 + 批量修复：一次扫描，边扫边修，进度可见。

--check  只体检
--fix    边体检边修（改前的原文件先备份）
"""
import glob
import io
import json
import os
import shutil
import sys
import time

import zstandard as zstd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = r"C:\Users\12152\.dsh-qqbot\sessions\--D-QQBot-dshbot-workspace--"
BACKUP = os.path.join(ROOT, ".corrupt-backup")


def split_frames(raw: bytes):
    frames = []
    offsets = []
    rest = raw
    pos = 0
    while rest:
        obj = zstd.ZstdDecompressor().decompressobj()
        try:
            out = obj.decompress(rest)
        except Exception:
            break
        if not obj.eof:
            break
        consumed = len(rest) - len(obj.unused_data)
        frames.append(out)
        offsets.append((pos, pos + consumed))
        pos += consumed
        rest = obj.unused_data
    return frames, offsets


def scan(text: str):
    """返回 (总 user/message 数, 坏行列表[(seq, role)])。"""
    total = 0
    bad = []
    for line in text.split("\n"):
        s = line.strip()
        if not s or '"user/message"' not in s:
            continue
        try:
            ev = json.loads(s)
        except Exception:
            continue
        if ev.get("type") != "user/message":
            continue
        total += 1
        data = ev.get("data") or {}
        if data.get("role") != "user":
            bad.append((int(ev.get("seq") or 0), data.get("role")))
    return total, bad


def fix_body(text: str):
    fixed = 0
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if s and '"user/message"' in s:
            try:
                ev = json.loads(s)
            except Exception:
                out.append(line)
                continue
            data = ev.get("data") or {}
            if ev.get("type") == "user/message" and data.get("role") != "user":
                data["role"] = "user"
                ev["data"] = data
                out.append(json.dumps(ev, ensure_ascii=False))
                fixed += 1
                continue
        out.append(line)
    return "\n".join(out), fixed


def main() -> None:
    mode = "--check" if "--check" in sys.argv else "--fix"
    os.makedirs(BACKUP, exist_ok=True)

    dirs = sorted(glob.glob(os.path.join(ROOT, "session-*")))
    print(f"共 {len(dirs)} 个会话，模式 {mode}", flush=True)

    n_ok = 0
    n_bad = 0
    n_corrupt = 0
    n_fixed = 0
    t0 = time.time()

    for i, d in enumerate(dirs, 1):
        files = glob.glob(os.path.join(d, "*.jsonl*"))
        if not files:
            continue
        path = files[0]
        name = os.path.basename(d)
        try:
            raw = io.open(path, "rb").read()
        except OSError:
            continue

        frames, offsets = split_frames(raw)
        if not frames:
            n_corrupt += 1
            print(f"  [{i}/{len(dirs)}] {name[:26]}  解不开", flush=True)
            continue

        bad_any = False
        bodies = [f.decode("utf-8", errors="replace") for f in frames]
        for idx, body in enumerate(bodies):
            if idx == 0:
                continue
            _, bad = scan(body)
            if not bad:
                continue
            bad_any = True
            if mode == "--fix":
                fixed_text, n = fix_body(body)
                if n:
                    bodies[idx] = fixed_text
                    n_fixed += n
            else:
                n_bad += 1

        if mode == "--fix" and bad_any:
            backup = os.path.join(BACKUP, name + ".zstd")
            if not os.path.exists(backup):
                shutil.copy2(path, backup)
            blobs = []
            for idx, body in enumerate(bodies):
                if body == frames[idx].decode("utf-8", errors="replace"):
                    start, end = offsets[idx]
                    blobs.append(raw[start:end])
                else:
                    blobs.append(zstd.ZstdCompressor(level=3).compress(body.encode("utf-8")))
            io.open(path, "wb").write(b"".join(blobs))
            print(f"  [{i}/{len(dirs)}] {name[:26]}  修好（{time.time()-t0:.0f}s）", flush=True)
        elif bad_any:
            n_bad += 1
            print(f"  [{i}/{len(dirs)}] {name[:26]}  坏", flush=True)
        else:
            n_ok += 1

    print(f"\n完成：健康 {n_ok}，有坏记录 {n_bad}，解不开 {n_corrupt}，共修 {n_fixed} 条", flush=True)


if __name__ == "__main__":
    main()
