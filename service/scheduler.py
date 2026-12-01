"""内置调度：把原来 cron 的「主动唤醒 + B 站浏览」搬进服务端。

原来靠 proactive-inject.sh + cron 做：
  1. 主动唤醒（到间隔就注入一条提示，让模型自己醒）
  2. B 站浏览（独立节奏）

现在放到服务端进程里跑（独立线程），Windows/Linux 通用。
状态存 JSON 文件（跨平台），不依赖 cron/systemd。

设计原则：
  - 线程崩了不影响 HTTP 服务（顶层 try/except）
  - 状态持久化（重启不丢）
  - 没有 QQ 注入路径时降级为「只记日志，不注入」
  - 环境变量 CMEM_SCHEDULER=0 可关闭

游戏/日记/演化仍在 server.py 的 HTTP 接口里（/game/play、/diary/write、/evolve），
由 cron 或外部触发；这个调度器只管唤醒和 B 站。
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
import datetime


def _moved_in_main(task: str) -> bool:
    """这个复盘是不是已经搬到主对话里了。

    搬过去之后「跑」由 bridge 在主聊天会话里做，这边再叫一次
    就是白起一个子进程 —— 两边还会抢同一个 last_run。
    所以搬一个，这边就静一个。开关在 config 的 schedule.<node>.in_main。
    """
    try:
        import task_config
        return task_config.in_main(task)
    except Exception:  # noqa: BLE001
        return False


def _log(msg: str) -> None:
    print(f"[scheduler] {msg}", flush=True)


class Scheduler:
    """服务端内置调度器。"""

    def __init__(self, store, data_dir: str):
        self.store = store
        self.data_dir = data_dir
        self.state_file = os.path.join(data_dir, "scheduler-state.json")
        self.enabled = os.environ.get("CMEM_SCHEDULER", "1") not in ("0", "false", "False")
        self.inject_path = os.environ.get("CMEM_INJECT_PATH", "")

    # ---------- 状态 ----------
    def _load_state(self) -> dict:
        try:
            with open(self.state_file, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_state(self, st: dict) -> None:
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.state_file)
        except Exception as e:
            _log(f"save state failed: {e}")

    # ---------- 启动 ----------
    def start(self) -> bool:
        if not self.enabled:
            _log("disabled (CMEM_SCHEDULER=0)")
            return False
        t = threading.Thread(target=self._loop, name="dsh-scheduler", daemon=True)
        t.start()
        _log(f"started (thread={t.name})")
        return True

    def _loop(self) -> None:
        time.sleep(10)
        while True:
            try:
                self._tick()
            except Exception as e:
                _log(f"tick error: {e}")
            time.sleep(30)

    def _tick(self) -> None:
        """每秒跑一次，把下面所有 tick 过一遍。

        ## 设计：闹钟密，节流在任务自己那边

        每个 _tick_xxx 都只是**闹钟** —— 到点就叫一声
        `POST /<端点>`，跑不跑由端点自己判断（读 meta 里的 last_run）。

        所以这里的频率和实际周期**不是一回事**：

            tick 频率        实际周期
            _tick_profile       1 小时    →  72 小时
            _tick_style         6 小时    →  3 天
            _tick_relationship  2 小时    →  72 小时
            _tick_review        6 小时    →  5 天
            _tick_core_review   1 小时    →  3 天
            _tick_batch         5 分钟    →  5 分钟（真的是这个周期）
            _tick_l3_digest     每天 6 点后 → 每天一次
            _tick_backup        每天 3 点  → 每天一次
            _tick_l3_review     1 天      →  7 天

        为什么不直接把频率设成实际周期：

            一、后端重启会丢计时器。写「3 天」的话，重启后从 0 重新等，
               实际可能拖到 6 天。节流数字存在 meta 里，重启不影响。
            二、密一点失败了能早点重试。
            三、空探很便宜 —— 就读一行 meta，不查库不调模型。

        代价是日志会多。所以别把频率设得过分密：1 小时左右就够，
        没必要像以前那样某个 tick 每 10 分钟探一次。
        """
        now = time.time()
        st = self._load_state()
        changed = False

        today = datetime.date.today().isoformat()
        if st.get("date") != today:
            st["date"] = today
            st["bili_count"] = 0
            changed = True

        if self._tick_wake(st, now):
            changed = True
        if self._tick_l3_review(st, now):
            changed = True
        if self._tick_l3_digest(st, now):
            changed = True
        if self._tick_batch(st, now):
            changed = True
        if self._tick_core_review(st, now):
            changed = True
        if self._tick_profile(st, now):
            changed = True
        if self._tick_style(st, now):
            changed = True
        if self._tick_relationship(st, now):
            changed = True
        if self._tick_backup(st, now):
            changed = True
        if self._tick_review(st, now):
            changed = True

        if changed:
            self._save_state(st)

    def _post(self, path: str, body: dict, timeout: int = 300) -> None:
        """调自己的 HTTP 端点。任务里有 LLM 调用，超时给足。"""
        import json as _json
        import urllib.request as _ur
        port = os.environ.get("CMEM_PORT", "8081")
        req = _ur.Request(
            f"http://127.0.0.1:{port}{path}",
            data=_json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with _ur.urlopen(req, timeout=timeout) as resp:
                data = _json.loads(resp.read().decode("utf-8") or "{}")
            _log(f"{path}: {data}")
        except Exception as exc:  # noqa: BLE001
            _log(f"{path} failed: {exc}")

    def _tick_l3_digest(self, st: dict, now: float) -> bool:
        """闹钟：每天在锚点时刻之后叫一次。

        **实际周期每天一次** —— 这是少数几个闹钟周期和实际周期一致的。
        让 /l3/digest 自己判断今天跑过没有。

        间隔和上次跑到哪都在服务端的 meta 里，两边别各记一份。
        这里只保证「每天至少醒一次，而且是在 hour 点之后」——
        底层记忆不能比日记（7 点）慢，否则日记会先于 L3 出来。
        """
        hour = int(self._schedule_cfg("l3_digest", "hour", 4) or 4)
        if time.localtime(now).tm_hour < hour:
            return False
        last = float(st.get("l3_digest_poke") or 0)
        # 当天已经叫过就不再叫；跨过锚点才重置
        anchor = time.mktime(
            (time.localtime(now).tm_year, time.localtime(now).tm_mon,
             time.localtime(now).tm_mday, hour, 0, 0, 0, 0, -1)
        )
        if last >= anchor and now - last < 6 * 3600:
            return False
        st["l3_digest_poke"] = now
        threading.Thread(target=self._post, args=("/l3/digest", {}),
                         name="dsh-l3-digest", daemon=True).start()
        _log("l3: digest poke")
        return True

    def _tick_profile(self, st: dict, now: float) -> bool:
        """闹钟：每小时叫一次 /task/profile。

        **实际周期 72 小时**（schedule.profile_refresh）。真正的节流在那边，
        按 meta 里的 last_run + hours 判断。

        以前这个闹钟在桥接里（profile_refresh_loop 每 30 分钟一次）。
        画像的执行早就搬到后端了，闹钟留着就意味着桥接还在替一个不归它管的任务计时。
        空探很便宜：那边读一下 meta 就返回 too-soon，不调模型。
        """
        last = float(st.get("profile_poke") or 0)
        if now - last < 3600:
            return False
        if _moved_in_main("profile"):
            return False
        st["profile_poke"] = now
        threading.Thread(target=self._post, args=("/task/profile", {}),
                         name="dsh-profile", daemon=True).start()
        _log("profile: poke")
        return True

    def _tick_style(self, st: dict, now: float) -> bool:
        """闹钟：每 6 小时叫一次 /task/style。

        **实际周期 3 天**（schedule.style_review.days），节流在那边。

        和 profile 一样的形状：这边是闹钟，跑不跑由任务自己判。
        探测频率比 3 天的周期密得多，是为了失败之后能早点重试 ——
        空探只读一下 meta，不调模型。
        """
        last = float(st.get("style_poke") or 0)
        if now - last < 6 * 3600:
            return False
        if _moved_in_main("style"):
            return False
        st["style_poke"] = now
        threading.Thread(target=self._post, args=("/task/style", {}),
                         name="dsh-style", daemon=True).start()
        _log("style: poke")
        return True

    def _tick_relationship(self, st: dict, now: float) -> bool:
        """闹钟：每 2 小时叫一次 /task/relationship。

        **实际周期 72 小时**（schedule.relationship.hours），节流在那边。

        它要重写「最近关系」那节，而那一节决定她此刻用什么姿态接话 ——
        所以探测频率比 profile/style 密一点，状态旧了能早点换。
        空探很便宜，只读 meta。
        """
        last = float(st.get("relationship_poke") or 0)
        if now - last < 2 * 3600:
            return False
        if _moved_in_main("relationship"):
            return False
        st["relationship_poke"] = now
        threading.Thread(target=self._post, args=("/task/relationship", {}),
                         name="dsh-relationship", daemon=True).start()
        _log("relationship: poke")
        return True

    def _tick_backup(self, st: dict, now: float) -> bool:
        """每天备份一次记忆库，只留最近 7 份。

        为什么要有：11-20 想找一条事件在之前某天的正文，翻遍备份、
        task_session、日志都没有 —— 备份停在 11-06，中间的全丢了。
        有了每日备份，至少能回答「三天前这条事件长什么样」。
        """
        hour = int(self._schedule_cfg("backup", "hour", 3) or 3)
        last = float(st.get("backup_at") or 0)
        if time.localtime(now).tm_hour < hour:
            return False
        if last and (now - last) < 20 * 3600:
            return False
        threading.Thread(target=self._do_backup, name="dsh-backup",
                         daemon=True).start()
        st["backup_at"] = now
        return True

    def _do_backup(self) -> None:
        try:
            import glob as _glob
            import sqlite3 as _sqlite3
            data_dir = os.environ.get("CMEM_DATA_DIR") or ""
            if not data_dir:
                _log("backup: 没有 CMEM_DATA_DIR，跳过")
                return
            src = os.path.join(data_dir, "memories.db")
            if not os.path.exists(src):
                _log("backup: 找不到 memories.db")
                return
            out_dir = os.path.join(data_dir, "backups")
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, time.strftime("memories-%Y%m%d.db"))
            if os.path.exists(dst):
                _log(f"backup: 今天已经备过 {os.path.basename(dst)}")
                return
            # 用 sqlite 自己的 backup API，别直接 copy（写到一半的库会不一致）
            with _sqlite3.connect(src) as a, _sqlite3.connect(dst) as b:
                a.backup(b)
            keep = sorted(_glob.glob(os.path.join(out_dir, "memories-*.db")))
            for old_path in keep[:-7]:
                try:
                    os.remove(old_path)
                except Exception:  # noqa: BLE001
                    pass
            _log(f"backup: {os.path.basename(dst)}（留最近 7 份）")
        except Exception as exc:  # noqa: BLE001
            _log(f"backup 失败：{exc}")

    def _tick_batch(self, st: dict, now: float) -> bool:
        """闹钟：叫 /batch/run，把 L0 提炼成 L1 便签。

        **实际周期就是 5 分钟**（schedule.memory_batch.every_minutes）——
        这是少数几个闹钟周期等于真实周期的，因为蒸馏本来就该勤。
        没有「等 3 天」那层节流；服务端只判「有没有新 L0」，
        没有就返回 waiting，不调模型。

        以前这个闹钟在桥接里（memory_batch_loop）。它只调后端接口，
        不碰 QQ 也不碰 DSH，放在桥接里等于让 QQ 那侧替后端计时 ——
        桥接重启一次，积压就晚 5 分钟才被蒸馏。

        服务端自己也会判：没有新 L0 就返回 waiting，不调模型。
        """
        every = max(1, int(self._schedule_cfg("memory_batch",
                                              "every_minutes", 5) or 5))
        last = float(st.get("batch_poke") or 0)
        if now - last < every * 60:
            return False
        st["batch_poke"] = now
        threading.Thread(target=self._post, args=("/batch/run", {}),
                         name="dsh-batch", daemon=True).start()
        _log("batch: poke")
        return True

    def _tick_core_review(self, st: dict, now: float) -> bool:
        """闹钟：叫 /core/review 一次。

        **实际周期不是这里决定的。** 这里每 1 小时问一次
        「该跑了没」，真正的节流在 /core/review 里读
        schedule.core_review.days（默认 3 天）。

        所以 L4 核心记忆是 3 天复盘一次，不是 1 小时一次 ——
        没到日子的时候，这个调用只读一行 meta 就返回 not-due，
        不查库、不调模型。

        同样是从桥接挪过来的（core_review_loop）。
        """
        last = float(st.get("core_review_poke") or 0)
        if now - last < 3600:
            return False
        st["core_review_poke"] = now
        threading.Thread(target=self._post, args=("/core/review", {}),
                         name="dsh-core-review", daemon=True).start()
        _log("core_review: poke")
        return True

    def _tick_review(self, st: dict, now: float) -> bool:
        """闹钟：每 6 小时叫一次 /task/review。

        **实际周期 5 天**（schedule.persona_review.days），节流在那边。

        人格复盘 5 天才该跑一次，探测密一点是为了失败能早重试。
        它只产候选，不写人格 —— 空探就是读个 meta，很便宜。
        """
        last = float(st.get("review_poke") or 0)
        if now - last < 6 * 3600:
            return False
        if _moved_in_main("review"):
            return False
        st["review_poke"] = now
        threading.Thread(target=self._post, args=("/task/review", {}),
                         name="dsh-review", daemon=True).start()
        _log("review: poke")
        return True

    # ---------- 读配置 ----------
    def _schedule_cfg(self, name: str, key: str, default=None):
        """读 config.json 的 schedule.<name>.<key>（主配置只读）。"""
        import json as _json
        import os as _os
        path = _os.environ.get("CMEM_MAIN_CONFIG") or ""
        if not path:
            return default
        try:
            with open(path, encoding="utf-8") as f:
                data = _json.load(f)
        except Exception:  # noqa: BLE001
            return default
        node = ((data or {}).get("schedule") or {}).get(name) or {}
        return node.get(key, default)

    def _proactive_cfg(self) -> dict:
        """读 proactive.json（前端"主动消息"页配置的那个文件）。

        之前用 self.store._load_proactive()，但 memory_core 里根本没这个方法，
        hasattr 返回 False → 永远返回 {} → 所有配置（时间窗/间隔/静默/预设）全部失效，
        一直用硬编码默认值。2026-10-26 修。
        """
        import json as _json
        import os as _os
        try:
            # CMEM_DATA_DIR 优先（systemd 环境变量），否则用实例的 data_dir
            data_dir = _os.environ.get("CMEM_DATA_DIR") or self.data_dir
            p = _os.path.join(data_dir, "proactive.json")
            with open(p, encoding="utf-8") as f:
                cfg = _json.load(f)
            return cfg if isinstance(cfg, dict) else {}
        except Exception as e:
            _log(f"proactive_cfg: read failed ({e})")
            return {}

    # ---------- 1. 唤醒 ----------
    def _tick_wake(self, st: dict, now: float) -> bool:
        cfg = self._proactive_cfg()
        if not cfg.get("enabled", True):
            return False

        start = int(cfg.get("startHour", 8))
        end = int(cfg.get("endHour", 23))
        hour = datetime.datetime.now().hour
        if start <= end:
            active = start <= hour < end
        else:
            active = hour >= start or hour < end
        if not active:
            return False

        min_gap = max(5, int(cfg.get("minGapMinutes", 30)))
        max_gap = max(min_gap, int(cfg.get("maxGapMinutes", 180)))

        last = float(st.get("last_wake", 0))
        interval = float(st.get("wake_interval", 0))
        if interval <= 0:
            interval = (min_gap + random.randint(0, max_gap - min_gap)) * 60
            st["wake_interval"] = interval
            _log(f"wake: next interval {int(interval // 60)} min")
            return True
        if now - last < interval:
            return False

        min_chat = int(cfg.get("minChatBeforeWake", 5))
        try:
            chat_n = int(self.store.get_state().get("chat_since_wake", 0) or 0)
        except Exception:
            chat_n = 0
        if chat_n < min_chat:
            _log(f"wake: gate_chat chat={chat_n} < {min_chat}, skip")
            return False

        st["last_wake"] = now
        st["wake_interval"] = 0

        silent_ratio = int(cfg.get("silentRatio", 40))
        talk_enabled = bool(cfg.get("talkEnabled", True))
        silent = (not talk_enabled) or random.randint(1, 100) <= silent_ratio
        count = int(cfg.get("wakeActionCount", 3) or 1)
        actions = self._pick_actions("silent" if silent else "talk", count)
        action = actions[0] if actions else "随便待会儿"
        if len(actions) > 1:
            menu = "\n".join(f"{i+1}. {a}" for i, a in enumerate(actions))
            pick = f"抽到这几件事，想做几件做几件，也可以一件都不做：\n{menu}"
        else:
            pick = f"抽到：{action}"
        if silent:
            msg = f"（你自己待着，现在是 {hour} 点。{pick}。这只是你自己的时间，不用回消息。）"
        else:
            msg = f"（系统提醒：你醒着，现在是 {hour} 点。{pick}。看看主人在不在，想找他就发一句；不想也行。）"

        self._inject(msg, silent=silent)
        self._log_activity("proactive", f"被叫醒（{hour}点，{'静默' if silent else '可发言'}）：{action}")
        try:
            try:
                self.store.conn.execute('UPDATE state SET chat_since_wake = 0')
                self.store.conn.commit()
            except Exception:
                pass
        except Exception:
            pass
        _log(f"wake: injected (hour={hour} silent={silent} action={action})")
        return True

    # 刷 B 站只走 autonomy 的独立节奏 —— 唤醒动作里再抽一次就是重复刷
    #（API 读取翻倍、可能撞 B站 412），而且它没有 seen 防重复。
    #
    # 2026-11-28：原来只认 "bili_feed" 一个字符串，9 条 B 站相关动作只滤掉 1 条，
    # 于是静默唤醒轮和 autonomy 同时在刷。改成按**工具名**判：
    # 动作里出现任何 bili_* 工具就滤掉。
    #
    # ⚠️ 不能连「想分享刚刷到的东西（B 站视频）」一起滤 —— 那是**分享**的入口，
    #   不是刷的动作，唤醒轮要靠它把 autonomy 的成果说出来。
    #   所以判据只看工具名，不看「B 站」这个词。
    BILI_TOOLS = (
        "bili_feed", "bili_run", "bili_watch", "bili_comment", "bili_comments",
        "bili_frames", "bili_subtitle", "bili_search", "bili_transcribe",
        "bili_cover", "bili_sheet", "bili_recommend",
    )
    # 没有工具名、但明显是「去刷一轮」的中文说法。只挡这两个具体动作，
    # 不用「B 站」泛匹配（会把分享入口一起挡掉）。
    BILI_ACTION_PHRASES = ("自己上网逛逛", "刷会儿 B 站")

    def _is_scroll_action(self, text: str) -> bool:
        """这条动作是不是「去刷 B 站」。"""
        t = str(text or "")
        if not t:
            return True                      # 空动作直接当无效
        low = t.lower()
        if any(tool in low for tool in self.BILI_TOOLS):
            return True
        return any(ph in t for ph in self.BILI_ACTION_PHRASES)

    def _pick_actions(self, mode: str, n: int = 1) -> list:
        """从配置里抽 n 条动作（不重复）。

        刷 B 站的动作会滤掉 —— 那条路只留给 autonomy。
        """
        try:
            cfg = self._proactive_cfg()
            pool = cfg.get("silentActions" if mode == "silent" else "talkActions") or []
            if not pool:
                pool = cfg.get("silentActions") or ["随便待会儿"]
            # 动作可以是字符串（= 启用），也可以是 {text, enabled} 对象
            texts = []
            for a in pool:
                if isinstance(a, dict):
                    if a.get("enabled", True):
                        txt = str(a.get("text") or "").strip()
                        if txt and not self._is_scroll_action(txt):
                            texts.append(txt)
                elif isinstance(a, str) and a.strip() and not self._is_scroll_action(a):
                    texts.append(a)
            if not texts:
                return ["随便待会儿"]
            k = max(1, min(int(n or 1), len(texts)))
            if k == 1:
                return [random.choice(texts)]
            return random.sample(texts, k)
        except Exception:
            return ["随便待会儿"]

    # ---------- 2. B 站 ----------
    # ---------- 3. 日记（23 点）----------
    def _tick_l3_review(self, st: dict, now: float) -> bool:
        days = float(self._schedule_cfg("l3_review", "days", 7) or 7)
        last = float(st.get("l3_review_at") or 0)
        if now - last < max(1.0, days) * 86400:
            return False
        st["l3_review_at"] = now
        threading.Thread(target=self._run_l3_review, name="dsh-l3-review", daemon=True).start()
        _log("l3: scheduled weekly lifecycle review")
        return True

    def _run_l3_review(self) -> None:
        import urllib.request
        port = os.environ.get("CMEM_PORT", "8081")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/l3/review",
            data=json.dumps({}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
            _log(f"l3 review: {data}")
        except Exception as exc:  # noqa: BLE001
            _log(f"l3 review failed: {exc}")

    def _owner_qq(self) -> int:
        """主人的 QQ 号。

        必须是真实号：原来 _inject() 里写死 user_id: 0，唤醒跑完、话也生成了，
        但 onebot 回复时发给「QQ 号 0」，QQ 直接拒：
            final send failed: OneBot action failed (retcode 1400): user_id: must be >= 1
        结果所有服务内唤醒的回复一条都没发出去。
        """
        cfg_home = os.environ.get("HOME", "/home/ubuntu")
        if cfg_home.rstrip("/") == "/home/ubuntu":
            cfg = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            cfg = os.path.join(cfg_home, "profiles/qq2/cordis.patch.yml")
        try:
            import yaml
            for item in (yaml.safe_load(open(cfg, encoding="utf-8")) or []):
                if isinstance(item, dict) and item.get("id") == "dsh-onebot":
                    for u in ((item.get("config") or {}).get("adminUsers") or []):
                        s = str(u).strip()
                        if s.isdigit() and len(s) >= 5:
                            return int(s)
        except Exception:
            pass
        env = os.environ.get("CMEM_OWNER_QQ", "").strip()
        if env.isdigit() and len(env) >= 5:
            return int(env)
        return 3169341724

    def _inject(self, msg: str, silent: bool = False) -> None:
        path = self.inject_path
        if not path:
            _log("inject: no CMEM_INJECT_PATH, skip (no QQ channel)")
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # 用真实 QQ 号！0 会让回复发不出去（retcode 1400）
            uid = self._owner_qq()
            ev = {
                "post_type": "message",
                "message_type": "private",
                "sub_type": "friend",
                "message_id": int(time.time() * 1000) % 1000000000,
                "user_id": uid,
                "message": msg,
                "raw_message": msg,
                "time": int(time.time()),
                "self_id": 0,
                "silent": silent,
                # synthetic：这条是系统自己醒的，不是主人发的。onebot 会据此把
                # source.kind 标成 system:nudge，dsh-remembers 就不会当成用户原话。
                "synthetic": True,
                # 昵称留空：写「系统」会被 _touch_profile 存进 profiles.name，
                # 把主人真实的画像名字覆盖掉（2026-10-27 线上实测踩过）。
                "sender": {"user_id": uid, "nickname": ""},
            }
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except Exception as e:
            _log(f"inject failed: {e}")

    def _log_activity(self, kind: str, detail: str, thought: str = "") -> None:
        try:
            self.store.log_activity(kind, detail, thought)
        except Exception:
            pass

    # ---------- 调试 ----------
    def run_once(self) -> dict:
        before = self._load_state()
        self._tick()
        after = self._load_state()
        diff = {k: v for k, v in after.items() if before.get(k) != v}
        return {"ok": True, "changed": diff}
