function oneLine(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

export function renderPersona(data, maxChars, proactive, opts = {}) {
  const constitution = String(data?.constitution ?? "").trim();
  // 自我认知不进系统提示词：它每 20 轮会演化一次，一变就把这个会话整段历史的
  // prompt cache 打掉。改走 state 块的消息注入（哈希去重，只在真的变了才塞一条）。
  const selfModel = "";
  // 画像段由调用方决定：私聊别人 -> 那个人的手编画像；群聊/私聊主人/web -> 主人画像。
  // 不传就退回 data.user_profile（老行为）。
  const userProfile = opts.profileText !== undefined
    ? String(opts.profileText ?? "").trim()
    : (opts.skipOwner ? "" : String(data?.user_profile ?? "").trim());

  const rules = [];
  if (proactive) {
    if (proactive.autoScheduleEnabled && String(proactive.autoSchedulePrompt || "").trim()) {
      rules.push("[主动找他] " + String(proactive.autoSchedulePrompt).trim());
    }
    if (proactive.autoShareEnabled && String(proactive.autoSharePrompt || "").trim()) {
      rules.push("[主动分享] " + String(proactive.autoSharePrompt).trim());
    }
  }

  // 【工具速查】放在铁律里（永不变 → system prompt 缓存友好）
  rules.push("[工具速查] 发图：find_meme(emotion) → qq_send_image(sources=[完整路径])；"
    + "学图：learn_meme；派任务：create_task；写便签：write_note；改状态：set_my_activity；"
    + "约定：remember_agreement(约定)；"
    + "词库：lexicon_search 查词，learn_word 写新词；"
    + "刷 B 站：bili_feed / bili_watch(bv) / bili_comment(bv,msg) / bili_run(command,args)；"
    + "给自己找事：add_my_action；翻日记：read_diary；看活动：read_activities。");

  // 表情包 / 文字颜 / emoji 的频次：从 state 块搬过来的。
  // 它们原来是每轮往 user 消息里塞的配置，属于「这个人说话的习惯」，
  // 跟人设一个性质，所以归到【铁律】。
  if (proactive) {
    const pick = (raw, dflt) => {
      const n = Number(raw);
      return Number.isFinite(n) ? Math.max(0, Math.min(1, n)) : dflt;
    };
    const freq = (r) => Math.max(1, Math.round(1 / r));
    const pct = (r) => Math.round(r * 100);

    const memeRate = pick(proactive.memeRate, 0.2);
    if (memeRate <= 0) {
      rules.push("表情包：现在设成不发了，别用 find_meme / qq_send_image 发表情。");
    } else {
      rules.push(
        `表情包：大约每 ${freq(memeRate)} 句配一张（${pct(memeRate)}%）。`
        + "气氛对上了就 find_meme 找一张、用 qq_send_image 发出去；"
        + "不是每句都要发，没合适的就只说话，别硬凑。",
      );
    }

    if (proactive.textStyleEnabled === true) {
      const kRate = pick(proactive.kaomojiRate, 0.2);
      if (kRate <= 0) {
        rules.push("文字颜：现在不用，别加 (￣▽￣) 这类颜文字。");
      } else {
        rules.push(
          `文字颜：大约每 ${freq(kRate)} 句带一个（${pct(kRate)}%）。`
          + "放在句尾当表情，一次一个，别堆好几个。"
          + `手感参考：${pickExamples(KAOMOJI_POOL, 3).join("  ")}。`
          + "颜文字是自己按情绪组合出来的，不是只有这些 —— 别老用同一个，也别照抄。",
        );
      }

      const eRate = pick(proactive.emojiRate, 0.2);
      if (eRate <= 0) {
        rules.push("emoji：现在不用，别加 😊 这类 Unicode 表情。");
      } else {
        rules.push(
          `emoji：大约每 ${freq(eRate)} 句带一个（${pct(eRate)}%）。一句最多一个，别连串。`
          + `参考：${pickExamples(EMOJI_POOL, 5).join("")}。`
          + "按当时情绪自己挑，不是只有这些能用 —— 别总用同样的几个。",
        );
      }
    }
  }

  const lines = ['<dsh-remembers source="persona">'];
  // 人格文本由服务端渲染好（/persona 的 text）；拿不到就自己拼。
  // 【L3:123】 是给面板和复盘用的溯源标记，模型看不到 ——
  // 让它看见只会诱发「你那次说过……」这类逐句复述。
  if (opts.rendered) {
    lines.push(String(opts.rendered).replace(/\s*【L3:\d+】/g, ""));
  } else {
    if (userProfile) {
      lines.push(opts.profileHeader || "以下是主人是谁（他的画像，你该知道的基本信息）：");
      lines.push("");
      lines.push(userProfile);
      lines.push("");
    }
    if (constitution) {
      lines.push("以下是你固定的身份与约定。按它来：不要反驳，不要重新确认，也不要说「我记得你告诉过我」。");
      lines.push("");
      lines.push(constitution.replace(/\s*【L3:\d+】/g, ""));
    }
  }
  if (rules.length) {
    lines.push("");
    lines.push("【铁律】");
    for (const rule of rules) lines.push("· " + rule);
  }
  // ---------- 情绪 / 身体：每轮自报 ----------
  // 不进 state 块（那块只放「此刻」的事实：在干嘛、身体档位），
  // 因为情绪是她自己的输出，写进正文后就在会话历史里，下一轮自然看得到。
  // 这里只给「怎么写」的协议，属于稳定规则，放 system 不破前缀缓存。
  lines.push("");
  lines.push("【每轮最后两行】");
  lines.push("说完话以后，在最后单独写一到两行标记（不进正文、不分气泡）：");
  lines.push("");
  lines.push("[[mood:实际情绪|我打算怎么表现]]");
  lines.push("[[state:困有点]]");
  lines.push("");
  lines.push("第一行每轮都写，不得省略。两段用 | 分开：");
  lines.push("· 前面是实际情绪 —— 你此刻真实的感受，不是你觉得该有的。");
  lines.push("· 后面是怎么表现 —— 你会不会露出来。可以照实说、压着、反着来、只给一半、放大。");
  lines.push("  因为这两件常常不一样：心里堵了一下，脸上还装作没事；或者心里其实没什么，");
  lines.push("  但故意闹他一句。分开写是为了让你有得选，不是要求你照着情绪演。");
  lines.push("· 确实没什么情绪，就写 [[mood:没什么情绪|照常说话]]。");
  lines.push("  这是很常见的答案，不是填不出来时的占位。别为了有内容给自己加戏。");
  lines.push("· 两段里都不要写 | 这个符号。");
  lines.push("");
  lines.push("第二行只在身体状态真的变了时才写，用下面这些词，逗号隔开：");
  lines.push("· 困：精神↑ / 有点困 / 很困 / 撑不住");
  lines.push("· 欲望：没什么 / 有点上来 / 明显上来");
  lines.push("  无聊、坐久了、聊得没劲 → 往「困」那边报；看到什么、被勾起 → 往「欲望」那边报。");
  lines.push("  身体本来就会自己累积（这些我知道），你只需要报「因为刚才发生的事，多了一点或少了一点」。");
  lines.push("  没变化就不写这一行。");

  if (opts.footer) {
    lines.push("");
    lines.push(String(opts.footer));
  }
  lines.push("</dsh-remembers>");

  const text = lines.join("\n");
  if (text.length <= maxChars) return text;
  return text.slice(0, Math.max(0, maxChars - 24)) + "\n…（人格段超长已截断）";
}

const TIER_LABEL = {
  L4: "核心记忆",
  L3: "记得的事",
  L2: "我的判断",
  L1: "上次聊到的",
  L0: "原话",
};

export function renderProfile(items) {  const lines = items.map((item) => {
    const label = TIER_LABEL[item.tier] || item.tier;
    return `[${label}] ${oneLine(item.summary || item.text)}`;
  });
  return [
    '<dsh-remembers source="profile">',
    "这些是你和这个人之间已经确定的设定与约定，按它来，不要反驳也不要重新确认：",
    ...lines,
    "</dsh-remembers>",
  ].join("\n");
}

const KAOMOJI_POOL = [
  "╰(*°▽°*)╯", "(´-ω-`)", "(￣▽￣)", "(｡•́︿•̀｡)", "(￣ω￣)",
  "(・_・;)", "(⊙_⊙)", "(๑•̀ㅂ•́)و✧", "(￣ー￣)", "(*´∀`)~♥",
  "(´；ω；`)", "( ˘ω˘ )", "(๑>ᴗ<๑)", "(¬‿¬)", "(°ロ°)",
  "(￣^￣)ゞ", "(´・ω・`)", "^_^;", "ヽ(°〇°)ﾉ", "(｡ŏ_ŏ)",
  "(=ﾟωﾟ)ﾉ", "(´,,•ω•,,)", "(・∀・)", "(￣ε￣)", "(๑¯ω¯๑)",
];

const EMOJI_POOL = [
  "😆", "😂", "🎉", "✨", "🥳", "😊", "😴", "🥱", "💤", "😪",
  "😑", "🙃", "💀", "🤷", "🥰", "😳", "🫶", "❤️", "😤", "😠",
  "🙄", "😾", "😲", "😱", "🤯", "🐟", "🌙", "☕", "🍚", "🐋",
  "🫠", "😮‍💨", "🥲", "😏", "🫥", "😵‍💫", "🤔", "👀", "🔥", "💧",
];

/** 从池子里随机抽 n 个。 */
function pickExamples(pool, n) {
  const a = pool.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a.slice(0, n);
}

/** 渲染「当前这个人是谁」——只在对方面前注入，别人的画像绝不出现。 */
export function renderOtherProfile(p, opts = {}) {
  if (!p) return "";
  const uid = String(p.user_id || "").trim();
  // 优先用消息里带的昵称：profiles.name 可能还没落库（老数据全是空）
  let name = String(opts.nickname || p.name || "").trim();
  // QQ 有时把号码当昵称发下来，那样会渲染成「123（QQ 123）」，很蠢
  if (name && name === uid) name = "";
  const prof = String(p.profile || "").trim();
  const cnt = Number(p.msg_count) || 0;
  if (!uid) return "";
  const who = name ? `${name}（QQ ${uid}）` : `QQ ${uid}`;
  const lines = [`正在跟你说话的是 ${who}${cnt > 1 ? `，这是你们第 ${cnt} 次说话` : ""}。`];
  if (opts.notOwner) {
    lines.push("这个人不是主人。别把他当成主人，也别把主人说过的事安到他头上。");
  }
  if (prof) {
    lines.push("你对他的印象：");
    for (const ln of prof.split("\n").filter(Boolean).slice(0, 12)) {
      lines.push("· " + ln);
    }
  } else {
    lines.push("（你对这个人还没有印象）");
  }
  return '<dsh-remembers source="person">' + "\n" + lines.join("\n") + "\n</dsh-remembers>";
}

/**
 * 群聊里主人说话时补的画像块。
 * 系统提示词在群聊里故意不带主人画像（怕泄露），这一块就是那个补丁。
 */
export function renderOwnerProfile(p, ownerProfile) {
  const uid = String(p?.user_id || "").trim();
  if (!uid) return "";
  const name = String(p?.name || "").trim();
  const who = name ? `${name}（QQ ${uid}）` : `QQ ${uid}`;
  const lines = [`正在跟你说话的是 ${who} —— 这是你的主人。`];
  const prof = String(ownerProfile || "").trim();
  if (prof) {
    lines.push("他的基本情况：");
    for (const ln of prof.split("\n").filter(Boolean).slice(0, 20)) lines.push("· " + ln);
  }
  return '<dsh-remembers source="person">' + "\n" + lines.join("\n") + "\n</dsh-remembers>";
}

/**
 * 群聊里说明「这一轮是谁在说话」。
 * 画像已经在系统提示词里了，这里只补身份和次数，不重复画像。
 */
export function renderSpeakerNote(p, note) {
  const uid = String(p?.user_id || "").trim();
  if (!uid) return "";
  let name = String(p?.name || "").trim();
  if (name && name === uid) name = "";
  const cnt = Number(p?.msg_count) || 0;
  const who = name ? `${name}（QQ ${uid}）` : `QQ ${uid}`;
  const lines = [`正在跟你说话的是 ${who} —— ${note}。`];
  if (cnt > 1) lines.push(`这是你们第 ${cnt} 次说话。`);
  return '<dsh-remembers source="person">' + "\n" + lines.join("\n") + "\n</dsh-remembers>";
}

// ---------------------------------------------------------------------------
// 工具
// ---------------------------------------------------------------------------

function message(content, form) {
  // 用 dsh 自己的构造器：消息 identity、规范化、以及未来的不变量都来自宿主
  return createUserMessage({
    content: [{ type: "text", text: content }],
    source: { kind: PLUGIN_KIND, plugin: PLUGIN_SOURCE, form },
  });
}

/**
 * 从这一步的消息里认出「现在是谁在说话」。
 * 取最后一条 <user_message qq="..." nickname="...">——多轮拼接时最新的在最后。
 */
function speakerOf(messages) {
  let found = null;
  for (const m of messages || []) {
    const parts = Array.isArray(m?.content) ? m.content : [];
    for (const part of parts) {
      const text = String(part?.text ?? "");
      const re = /<user_message\s+qq="(\d+)"\s+nickname="([^"]*)"/g;
      let mm;
      while ((mm = re.exec(text)) !== null) found = { qq: mm[1], nickname: mm[2] };
    }
  }
  return found;
}
