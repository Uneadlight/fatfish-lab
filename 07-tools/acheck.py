"""A 层痕迹检查：从会话原文里找「我违反了 A 层」的可疑点。

为什么要这个：A 层 14 条常驻在 identity.md 里，每轮注入。但注入不等于读、
更不等于遵守——2026-12-04 一整天里，空转、编造指令、把「昨天」当日期说，
这些条款当时就写在我面前却没起作用。**两套编号别混**：本文件用 A 层
（identity.md 的 14 条）编号，括号里给 §0.1 的 31 条编号对照。

所以这个工具不检查「我读没读」（读没读不可观测），它检查**条款治的那些
错有没有发生过**——会话日志是客观的，写下来的字改不了。

只做能机械判定的两条，其余条款要么不可观测，要么已有闸（第 6 条→wrap⑩
claims、第 7 条→wrap①选路、第 8 条记忆侧→wrap⑨ quoteaudit）。

  第 9 条 钟点必须抄（= §0.1 第 30 条）：「昨天/前天/上周/上个月」这类词，除非能指出
          数据来源（System 注入 / lab now / git log / 文件 mtime）。
          出现即列为可疑——是不是引号里转述，我看一眼就知道。
  第 8 条 引用分三档（= §0.1 第 25 条）：「用户说/他说/原话是」后面没有 mNNNNN 的。
          这条容易误报（「他说」可能指非用户），所以只标 WARN。

用法：
    py tools/lab/acheck.py [--days 1] [--json]
"""
import io
import json
import re
import sys
import time
import zstandard as zstd
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from session_grep import message_text  # noqa: E402

SESS_ROOT = Path.home() / '.dsh' / 'sessions'

# 第 9 条：这些词出现，除非当场能指出日期来源，否则就是编的
TIME_WORDS = ['昨天', '前天', '上周', '上星期', '上个月', '几个月前',
              '上上月', '去年', '年初', '前一阵', '前段时间']
# 固定说法，不算时间陈述（用户定义的对照系）
TIME_EXEMPT = ['昨天的自己']
QUOTE_CHARS = '「」"“”‘’'

# 第 8 条：说了「用户说」却没有消息号
QUOTE_WORDS = ['用户说', '他说', '原话是', '用户的原话', '用户问过', '用户提过']
# 讨论「这条规则本身」时会引用这些词，不是引用声明
RULE_TALK = ['不许写', '三个字', '示例', '声称词', '正则', '抓不到', '误报',
             '禁用', '时间词', '这条规则']
# 时间词出现在「规则讨论」上下文里不算陈述
TIME_TALK = ['禁用', '不许', '规则', '判据', '除非', '数据来源', '原文', '引用']
MSG_ID = re.compile(r'm\d{5}')


def _unzstd(path: Path):
    with open(path, 'rb') as fh:
        r = zstd.ZstdDecompressor().stream_reader(fh, read_across_frames=True)
        yield from io.TextIOWrapper(r, encoding='utf-8', errors='replace')


def _in_quote(txt: str, i: int) -> bool:
    """i 这个位置是不是落在某一对引号里面。

    判据从「附近有没有引号」改成「在不在引号对内」——2026-12-04 实测：
    用户原话「每一个都是我。昨天的我。前天的我」被整段引号包着，但「昨天」
    离引号有 5 个字，span=2 的邻近判断漏了它，误报成我在编日期。
    """
    opens = [txt.rfind(c, 0, i) for c in '「"“']
    before = max(opens)
    if before < 0:
        return False
    closes = [p for p in (txt.find('」', i), txt.find('"', i), txt.find('”', i)) if p >= 0]
    return bool(closes) and min(closes) > before


def scan(days: float = 1.0) -> list[dict]:
    cutoff = time.time() - days * 86400
    hits = []
    for p in sorted(SESS_ROOT.glob('*/session-*/session*.jsonl.zstd')):
        try:
            if p.stat().st_mtime < cutoff:
                continue
        except Exception:
            continue
        sid = p.parent.name.replace('session-', '')[:8]
        for line in _unzstd(p):
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get('type') != 'assistant/message':
                continue
            t = rec.get('time') or 0
            if t > 1e11:
                t = t / 1000.0
            if not t or t < cutoff:
                continue
            txt = (message_text(rec) or '')
            if not txt:
                continue
            # 第 9 条：时间词
            for w in TIME_WORDS:
                start = 0
                while True:
                    m = txt.find(w, start)
                    if m < 0:
                        break
                    start = m + len(w)
                    if any(e in txt[max(0, m - 4): m + len(w) + 6] for e in TIME_EXEMPT):
                        continue
                    if any(t in txt[max(0, m - 30): m + len(w) + 30] for t in TIME_TALK):
                        continue
                    if _in_quote(txt, m):
                        continue
                    hits.append({'t': t, 'sid': sid, 'rule': '第9条 钟点',
                                 'word': w, 'level': 'FAIL',
                                 'ctx': txt[max(0, m - 30): m + 40].replace('\n', ' ')})
            # 第 8 条：引用声明（只认「用户说：」后跟引号的真引用形式）
            for w in QUOTE_WORDS:
                start = 0
                while True:
                    m = txt.find(w, start)
                    if m < 0:
                        break
                    start = m + len(w)
                    seg = txt[max(0, m - 25): m + 70]
                    if any(r in seg for r in RULE_TALK):
                        continue
                    after = txt[m + len(w): m + len(w) + 6]
                    if not any(c in after for c in QUOTE_CHARS + '：:'):
                        continue
                    if MSG_ID.search(txt[m: m + 120]):
                        continue
                    hits.append({'t': t, 'sid': sid, 'rule': '第8条 引用',
                                 'word': w, 'level': 'WARN',
                                 'ctx': txt[max(0, m - 25): m + 55].replace('\n', ' ')})
    hits.sort(key=lambda h: h['t'])
    return hits


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=float, default=1.0)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--selftest', action='store_true', help='只跑内置用例：违规要红、引用要绿')
    a = ap.parse_args()
    if a.selftest:
        return _selftest()
    hits = scan(a.days)
    if a.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1))
        return 0
    if not hits:
        print('[OK  ] A 层痕迹：近 %.1f 天没发现可疑点' % a.days)
        return 0
    fail = [h for h in hits if h['level'] == 'FAIL']
    warn = [h for h in hits if h['level'] == 'WARN']
    print('[WARN] A 层痕迹：%d 处可疑（%d FAIL / %d WARN）' % (len(hits), len(fail), len(warn)))
    seen = set()
    for h in hits:
        key = (h['rule'], h['word'], h['ctx'][:25])
        if key in seen:
            continue
        seen.add(key)
        ts = time.strftime('%H:%M', time.localtime(h['t']))
        print('  [%s] %s %s「%s」 %s' % (h['level'], h['rule'], h['sid'], h['word'], ts))
        print('         ...%s...' % h['ctx'][:90])
    print()
    print('  怎么看：第9条=出现时间词却没指出日期来源；第8条=说了「用户说」却没有 mNNNNN。')
    print('  误报处理：引号里转述用户原话、或当场给了来源，就是合理的，不用改。')
    return 1 if fail else 0


SELFTEST = [
    ('必须红 时间词裸奔', '我昨天把那个东西改好了，没记来源。', 1),
    ('必须绿 引号内转述', '用户当场纠正：「每一个都是我。昨天的我。前天的我」', 0),
    ('必须绿 讨论规则', '这条规则禁用「昨天 / 前天 / 上周」，除非能指出数据来源。', 0),
    ('必须红 时间词带事件', '前天排查的时候我发现这个 bug。', 1),
]


def _selftest() -> int:
    bad = 0
    for name, text, want in SELFTEST:
        got = 0
        for w in TIME_WORDS:
            start = 0
            while True:
                m = text.find(w, start)
                if m < 0:
                    break
                start = m + len(w)
                if any(e in text[max(0, m - 4): m + len(w) + 6] for e in TIME_EXEMPT):
                    continue
                if any(t in text[max(0, m - 30): m + len(w) + 30] for t in TIME_TALK):
                    continue
                if _in_quote(text, m):
                    continue
                got += 1
        flag = 'OK  ' if got == want else 'FAIL'
        if got != want:
            bad += 1
        print('[%s] %s：期望 %d 处，实际 %d 处' % (flag, name, want, got))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
