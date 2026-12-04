"""`lab quoteaudit` —— 审计「我声称是用户原话、但原始消息里找不到」的引用。

为什么只查记忆库、不查我的回复
------------------------------
先做过回复侧的原型（`.tmp/probe_quoteaudit.py`），结论是**结构上抓不到**：
我今天犯的那次错是「用户说：他去重启，让我去干自己的事。**重启后他会开新对话
跟我说，那样我就忘了**」——那段推理**没有引号**，而「不带引号的转述」在自然
语言里到处都是，正则区分不了哪句是编的。

记忆库不一样：
- 它是**长期**的，错了会污染之后每一个会话
- 里面写「用户原话：「X」」的时候，X 是明确引用，可以和原始消息逐字比
- 所以这里报出来的，是**已经被固化下来的**声称，值得误差小

判据：每一处「声称词 + 引号」的引用，都应该能在某个会话的用户消息里找到（去空白
标点后做子串匹配）。找不到 → 要么当时是转述被写成了引号，要么就是编的。两种都该看。

2026-12-03 扩了三个口子（对应七种编造形态里的五种）
--------------------------------------------------
1. **声称词 5 → 10**。旧版只认「用户原话/你说过/你原话/用户说过/他原话」，抓不到
   「用户说：…」「你让我…」「用户让我…」「User said (m…)」。12-02 那次捏造指令
   「你把安装包再跑一遍，我看看」就是前面那种形态——而且我真的起进程去跑了。
2. **扫描范围 1 → 3**。`--scope` 可选 memory / decision / knowledge / all。默认仍是
   memory：`lab wrap` 第⑨项依赖它快速返回，全库是手动审计（一次几秒到十几秒）。
3. **新增归属检查**。引文在**我的** assistant 消息里能找到、在用户消息里找不到
   → 报「挂错人」。这是唯一能抓「句子是真的、说话人错了」的办法——
   2026-12-03 那次的「你昨晚澄清了重启会话≠重启 DSH」，那句其实**是我说的**，
   却被当成他的澄清、还据以做了决策。代价是多扫一遍 assistant 消息，
   `--no-role` 可关。

用法
----
    lab quoteaudit                          # 默认：只扫记忆（快）
    lab quoteaudit --days 60                # 只看最近 60 天的会话
    lab quoteaudit --scope all              # 记忆 + 决策日志 + 知识库（慢，手动）
    lab quoteaudit --scope knowledge        # 只扫知识库
    lab quoteaudit --limit 20               # 最多列 20 条
    lab quoteaudit --no-role                # 跳过归属检查（不扫 assistant 消息）
退出码：有可疑 → 1；全干净 → 0
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, r"D:\work\tools\lab")
import session_grep as sg  # noqa: E402

ROOT = Path(r"D:\work")
MEM = Path(os.environ.get("QUOTEAUDIT_MEM") or r"~/.dsh\memory\memories.json")
DECISION = ROOT / "自进化" / "决策日志.md"
KNOWLEDGE = ROOT / "知识库"
DIRTY = Path.home() / ".dsh" / "memory" / "quote-dirty"

# 声称词分两档（2026-12-03 分，因为一刀切误报高到没人会看）：
#   强声称 = 我在拿这句话当证据（「用户原话：X」「用户让我 X」「你说过 X」）→ 冒号可省
#   弱声称 = 可能是描述、也可能是举证（「用户说 X」「你说的 X」）→ **必须紧跟冒号**才算
# 弱档加冒号约束的实证：不加时「用户说『这句是我说的』时」「用户说的『维护/整理/盘点』」
# 这类**规则举例**全被当成引用声明，一次报出十几条假的，检查会立刻失去可信度。
STRONG_WORDS = ("用户原话", "用户说过", "用户让我", "用户要我", "你原话", "你说过", "你让我", "他原话")
WEAK_WORDS = ("用户说", "用户问", "你说的", "你问", "User said")
CLAIM = re.compile("|".join(STRONG_WORDS + WEAK_WORDS), re.IGNORECASE)
_QUOTE_CHARS = r"[「『“\"']"
_QUOTE_CLOSE = r"[」『”\"']"
# 第一版按整条记忆取所有引号，误报 131 处——记忆里的引号大多是我自己的话，
# 不是用户原话。抓「贴着声称词的那个」才对得上举证责任。
CLAIM_NEAR_STRONG = re.compile(
    "(?:%s)(?:\\s*\\(m\\d{5}\\))?[：:，,]?\\s*%s([^%s]{6,200})%s"
    % ("|".join(STRONG_WORDS), _QUOTE_CHARS, _QUOTE_CLOSE[1:-1], _QUOTE_CLOSE),
    re.IGNORECASE,
)
CLAIM_NEAR_WEAK = re.compile(
    "(?:%s)(?:\\s*\\(m\\d{5}\\))?[：:]\\s*%s([^%s]{6,200})%s"
    % ("|".join(WEAK_WORDS), _QUOTE_CHARS, _QUOTE_CLOSE[1:-1], _QUOTE_CLOSE),
    re.IGNORECASE,
)


def find_claims(text: str) -> list[str]:
    """一段文本里所有「声称词 + 引号」的引文（强弱两档合并去重保序）。"""
    out: list[str] = []
    for rx in (CLAIM_NEAR_STRONG, CLAIM_NEAR_WEAK):
        for q in rx.findall(text):
            if q not in out:
                out.append(q)
    return out
# 标点表里必须带 markdown 符号（*#_>`| 等）：原文常写成 `**加粗**`，不去掉星号时
# 「整句引用」永远匹配不上（2026-12-03 实测：`**我理解的任务是**给…` 归一化后仍带 `*`，
# 导致合成的「挂错人」样本永远判成「找不到」）。
PUNCT = re.compile(r"[\s，。！？、；：,.!?;:\"'“”‘’「」『』（）()\[\]【】\-—…~`|*#_>]+")


def norm(s: str) -> str:
    return PUNCT.sub("", s)


def _claims_from_text(path: Path, label: str) -> list[tuple[str, str, str]]:
    """从一篇 markdown 里抓「声称词 + 引号」，返回 (位置标识, 引文, 标签)。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[tuple[str, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for q in find_claims(line):
            if len(norm(q)) >= 6:
                out.append((f"{label}:{lineno}", q, ""))
    return out


def _claims_from_memories() -> list[tuple[str, str, str]]:
    """(记忆 id, 引号原文, 记忆标签)"""
    db = json.loads(MEM.read_text(encoding="utf-8"))
    ms = db.get("memories", db if isinstance(db, list) else [])
    out: list[tuple[str, str, str]] = []
    for m in ms:
        if m.get("deprecated"):
            continue
        body = m.get("content", "") or ""
        hits = find_claims(body)
        if not hits:
            continue
        title = (m.get("tags") or [""])[0]
        for q in hits:
            if len(norm(q)) >= 6:
                out.append((m.get("id", "?"), q, title))
    return out


def load_claims(scope: str = "memory") -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    if scope in ("memory", "all"):
        out += _claims_from_memories()
    if scope in ("decision", "all"):
        out += _claims_from_text(DECISION, "决策日志")
    if scope in ("knowledge", "all"):
        for p in sorted(KNOWLEDGE.rglob("*.md")):
            out += _claims_from_text(p, str(p.relative_to(ROOT)))
    return out


def _blob(days: float, want_assistant: bool) -> tuple[str, int]:
    """拼会话消息文本。want_assistant=False 只取真实用户消息，True 只取我的回复。"""
    cutoff = time.time() - days * 86400 if days > 0 else 0
    parts: list[str] = []
    n = 0
    for path in sg.session_files():
        try:
            if days > 0 and path.stat().st_mtime < cutoff:
                continue
        except OSError:
            continue
        for rec in sg.iter_records(path):
            if want_assistant:
                if rec.get("type") != "assistant/message":
                    continue
            elif not sg.is_real_user_message(rec):
                continue
            t = sg.message_text(rec)
            if t:
                parts.append(norm(t))
                n += 1
    return "\n".join(parts), n


def main(argv: list[str]) -> int:
    days = 0.0
    limit = 40
    scope = "memory"
    check_role = True
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--days" and i + 1 < len(argv):
            days = float(argv[i + 1]); i += 2
        elif a == "--limit" and i + 1 < len(argv):
            limit = int(argv[i + 1]); i += 2
        elif a == "--scope" and i + 1 < len(argv):
            scope = argv[i + 1]; i += 2
        elif a == "--no-role":
            check_role = False; i += 1
        else:
            i += 1

    t0 = time.time()
    claims = load_claims(scope)
    blob, nuser = _blob(days, want_assistant=False)
    span = f"最近 {days:g} 天" if days > 0 else "全部"
    print(f"引用声明：{len(claims)} 处（来自 {len({c[0] for c in claims})} 个来源，scope={scope}）")
    print(f"会话里的真实用户消息：{nuser} 条（{span}）")

    bad: list[tuple[str, str, str]] = []
    for mid, quote, tag in claims:
        nq = norm(quote)
        if not nq or nq in blob:
            continue
        head, tail = nq[:10], nq[-10:]
        if (len(head) >= 6 and head in blob) or (len(tail) >= 6 and tail in blob):
            continue
        bad.append((mid, quote, tag))

    # 归属检查：用户消息里找不到、但**我的回复**里能找到 → 句子是真的，人挂错了。
    wrong_role: list[tuple[str, str, str]] = []
    never_found: list[tuple[str, str, str]] = []
    if bad and check_role:
        ablb, nasst = _blob(days, want_assistant=True)
        print(f"会话里的我的回复：{nasst} 条（归属检查，--no-role 可关）")
        for item in bad:
            if norm(item[1]) in ablb:
                wrong_role.append(item)
            else:
                never_found.append(item)
    else:
        never_found = bad

    print(f"\n找不到原文：{len(bad)} / {len(claims)}")
    if wrong_role:
        print(f"\n逐字只在我的回复里找到（可能是挂错人，也可能是我转述时改写过）：{len(wrong_role)} 条")
        for mid, quote, tag in wrong_role[:limit]:
            print(f"  [{mid}] 「{quote}」")
            if tag:
                print(f"      ({tag})")
    if never_found:
        print(f"\n两边都找不到（可能是转述被写了引号，或原文在更早会话）：{len(never_found)} 条")
        for mid, quote, tag in never_found[:limit]:
            print(f"  [{mid}] 「{quote}」")
            if tag:
                print(f"      ({tag})")
    if len(bad) > limit * 2:
        print(f"\n  … 还有未列出（--limit 调大看全）")

    print(f"\n用时 {time.time() - t0:.1f} 秒")
    if bad:
        print("\n注意：找不到不等于一定是编的——也可能是当时就写成转述、或原文在更早的会话里。")
        print("      但这批是「已固化下来」的声称，值得逐条回原文核对。")
        print("      挂错人那组更值得看一眼：内容真、说话人反，往往是我把自己推的话当成了你的要求。")
    # 核干净了才清标记（2026-11-29）：还有找不到的就不清，让 lab wrap 继续提醒。
    # 判据：清标记等于说「这批核过了」，所以只有 bad 为空才配清。
    if not bad:
        try:
            if DIRTY.is_file():
                DIRTY.unlink()
                print('\n（已清掉 quote-dirty 标记，下次 lab wrap 不再提示）')
        except OSError as e:
            print(f'\n（清标记失败：{e}，下次 wrap 还会提示）')
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
