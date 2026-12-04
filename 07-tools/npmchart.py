#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三个 npm 包：每日 + 累计下载量折线图（自包含 HTML，纯 SVG，无外部依赖）。

用法：python npmchart.py [--days 30] [--out 路径]
"""
import json, os, sys, math, argparse, urllib.request
from datetime import date, timedelta

sys.stdout.reconfigure(encoding="utf-8")

PKGS = [
    ("@un10086/dsh-env-doctor", "env-doctor", "#4C8DFF"),
    ("@un10086/dsh-vision", "vision", "#9B6BFF"),
    ("@un10086/dsh-chat-background", "chat-background", "#FF8A4C"),
]

W, H1, H2 = 1180, 300, 220
ML, MR, MT, MB = 70, 30, 40, 40
PLOT_W = W - ML - MR


def fetch(pkg, start, end):
    enc = pkg.replace("/", "%2F")
    url = f"https://api.npmjs.org/downloads/range/{start}:{end}/{enc}"
    with urllib.request.urlopen(url, timeout=45) as r:
        d = json.load(r)
    return {x["day"]: x["downloads"] for x in d.get("downloads", [])}


def nice_max(v, slack=1.0):
    v = v * slack
    if v <= 0:
        return 10
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def build(days):
    end = date.today()
    start = end - timedelta(days=days - 1)
    data, totals = {}, {}
    for pkg, short, color in PKGS:
        try:
            d = fetch(pkg, start, end)
        except Exception as e:
            print(f"[FAIL] {pkg}: {e}")
            d = {}
        data[short] = d
        totals[short] = sum(d.values())

    dates = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    n = len(dates)
    step = PLOT_W / max(1, n - 1)

    # 每日
    all_vals = [v for s in data.values() for v in s.values()]
    dmax = nice_max(max(all_vals or [1]), 1.12)

    # 基线：每个包各自一条，把该包最高的两天（发布日）剔掉，再按「有数据的天」求日均。
    # 两个必须按包分开算的理由：①三条折线是各自的量，画一条「合计日均」上去
    # 线和线根本对不上（第一次就是这么错的）；②三个包的基线本来就不同，
    # 合起来算会抹平差异。为什么分母用「有数据的天」而不是全部天数：
    # 发布前的 0 不是「没人用」，是「东西还没上线」，混进分母会把基线压低。
    baseline = {}
    for short in data:
        vals = [v for v in data[short].values()]
        with_data = [v for v in vals if v > 0]
        if len(with_data) > 2:
            base_vals = sorted(with_data, reverse=True)[2:]   # 剔掉最高的两天
            baseline[short] = sum(base_vals) / len(base_vals) if base_vals else 0.0
        else:
            baseline[short] = 0.0
    # 累计
    cum = {}
    for pkg, short, color in PKGS:
        acc, arr = 0, []
        for dt in dates:
            acc += data[short].get(dt, 0)
            arr.append(acc)
        cum[short] = arr
    cmax = nice_max(max([v for a in cum.values() for v in a] or [1]), 1.08)

    def xy(i, v, mx, h, top):
        return ML + i * step, top + h - (v / mx) * h

    def path(vals, mx, h, top):
        pts = [xy(i, v, mx, h, top) for i, v in enumerate(vals)]
        return "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in pts)

    def path_area(vals, mx, h, top):
        pts = [xy(i, v, mx, h, top) for i, v in enumerate(vals)]
        base = top + h
        return (f"M {pts[0][0]:.1f} {base} L " +
                " L ".join(f"{x:.1f} {y:.1f}" for x, y in pts) +
                f" L {pts[-1][0]:.1f} {base} Z")

    s = []
    # ===== 每日图 =====
    t1 = MT
    s.append(f'<text x="{ML}" y="{t1-12}" class="ttl">每日下载量</text>')
    for k in range(5):
        v = dmax * k / 4
        y = t1 + H1 - (v / dmax) * H1
        s.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML+PLOT_W}" y2="{y:.1f}" class="grid"/>')
        s.append(f'<text x="{ML-8}" y="{y+4:.1f}" class="axis" text-anchor="end">{v:.0f}</text>')
    label_y = None
    for pkg, short, color in PKGS:
        b = baseline.get(short, 0)
        if b <= 0:
            continue
        by = t1 + H1 - (b / dmax) * H1
        s.append(f'<line x1="{ML}" y1="{by:.1f}" x2="{ML+PLOT_W}" y2="{by:.1f}" '
                 f'class="baseline" stroke="{color}"/>')
        if label_y is None or by < label_y:
            label_y = by
    if label_y is not None:
        s.append(f'<text x="{ML+6}" y="{label_y-7:.1f}" class="blabel">'
                 f'虚线 = 各包的日均（剔除该包最高两天，含发版后余温）：'
                 + ' / '.join(f'{s2} {baseline[s2]:.0f}' for _, s2, _ in PKGS)
                 + ' 次/天</text>')
    for pkg, short, color in PKGS:
        vals = [data[short].get(dt, 0) for dt in dates]
        s.append(f'<path d="{path(vals, dmax, H1, t1)}" fill="none" stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>')
        for i, v in enumerate(vals):
            if v > 0:
                x, y = xy(i, v, dmax, H1, t1)
                s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.4" fill="{color}" class="dot" data-d="{dates[i]}" data-p="{short}" data-v="{v}"/>')
    # 竖线：发布日（11-13 首版 / 11-25 新版）
    for mark, label in (("2026-11-13", "11-13 首版"), ("2026-11-25", "11-25 新版")):
        if mark in dates:
            i = dates.index(mark)
            x = ML + i * step
            s.append(f'<line x1="{x:.1f}" y1="{t1}" x2="{x:.1f}" y2="{t1+H1}" class="vline"/>')
            s.append(f'<text x="{x:.1f}" y="{t1-6}" class="vlabel" text-anchor="middle">{label}</text>')

    # 日期标签
    for i, dt in enumerate(dates):
        if i % max(1, n // 10) == 0 or i == n - 1:
            x, _ = xy(i, 0, dmax, H1, t1)
            s.append(f'<text x="{x:.1f}" y="{t1+H1+20}" class="axis" text-anchor="middle">{dt[5:]}</text>')

    # ===== 累计图 =====
    t2 = t1 + H1 + MB + 46
    s.append(f'<text x="{ML}" y="{t2-12}" class="ttl">累计下载量</text>')
    for k in range(5):
        v = cmax * k / 4
        y = t2 + H2 - (v / cmax) * H2
        s.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML+PLOT_W}" y2="{y:.1f}" class="grid"/>')
        s.append(f'<text x="{ML-8}" y="{y+4:.1f}" class="axis" text-anchor="end">{v:.0f}</text>')
    for pkg, short, color in PKGS:
        s.append(f'<path d="{path_area(cum[short], cmax, H2, t2)}" fill="{color}" opacity="0.12"/>')
        s.append(f'<path d="{path(cum[short], cmax, H2, t2)}" fill="none" stroke="{color}" stroke-width="1.5"/>')
    for mark in ("2026-11-13", "2026-11-25"):
        if mark in dates:
            i = dates.index(mark)
            x = ML + i * step
            s.append(f'<line x1="{x:.1f}" y1="{t2}" x2="{x:.1f}" y2="{t2+H2}" class="vline"/>')
    for i, dt in enumerate(dates):
        if i % max(1, n // 10) == 0 or i == n - 1:
            x, _ = xy(i, 0, cmax, H2, t2)
            s.append(f'<text x="{x:.1f}" y="{t2+H2+20}" class="axis" text-anchor="middle">{dt[5:]}</text>')

    # 卡片
    cards = []
    for idx, (pkg, short, color) in enumerate(PKGS):
        x = ML + idx * 260
        cards.append(f'''<g>
          <rect x="{x}" y="0" width="240" height="64" rx="10" fill="#ffffff" opacity="0.05"/>
          <rect x="{x}" y="0" width="4" height="64" rx="2" fill="{color}"/>
          <text x="{x+18}" y="26" class="cname">{short}</text>
          <text x="{x+18}" y="52" class="cnum" fill="{color}">{totals[short]:,}</text>
        </g>''')

    total_all = sum(totals.values())
    svg_h = t2 + H2 + MB + 30

    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>npm 下载量 · {start} ~ {end}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; background:#14161b; color:#e6e8ee;
         font-family:-apple-system,"Segoe UI","Microsoft YaHei",system-ui,sans-serif; }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:28px 24px 40px; }}
  h1 {{ font-size:19px; font-weight:600; margin:0 0 4px; }}
  .sub {{ font-size:13px; color:#8b90a0; margin-bottom:22px; }}
  .cards {{ display:flex; gap:16px; align-items:center; margin-bottom:6px; flex-wrap:wrap; }}
  .card {{ background:#1b1e26; border-radius:10px; padding:12px 18px; min-width:170px;
           border-left:3px solid var(--c); }}
  .card .n {{ font-size:12px; color:#8b90a0; }}
  .card .v {{ font-size:26px; font-weight:650; color:var(--c); font-variant-numeric:tabular-nums; }}
  .total {{ background:#1b1e26; border-radius:10px; padding:12px 20px; }}
  .total .n {{ font-size:12px; color:#8b90a0; }}
  .total .v {{ font-size:26px; font-weight:650; font-variant-numeric:tabular-nums; }}
  svg {{ display:block; width:100%; height:auto; }}
  .grid {{ stroke:#2a2e39; stroke-width:1; }}
  .axis {{ fill:#787e8f; font-size:11px; }}
  .ttl {{ fill:#c9cdd8; font-size:13px; font-weight:600; }}
  .vline {{ stroke:#4a5060; stroke-width:1; stroke-dasharray:4 4; }}
  .baseline {{ stroke-width:1; stroke-dasharray:2 5; opacity:0.45; }}
  .blabel {{ fill:#9aa0b0; font-size:10.5px; }}
  .vlabel {{ fill:#8b90a0; font-size:11px; }}
  .dot {{ cursor:pointer; }}
  .dot:hover {{ r:4.5; }}
  #tip {{ position:fixed; pointer-events:none; background:#22262f; border:1px solid #363b48;
          border-radius:6px; padding:7px 10px; font-size:12px; opacity:0; transition:opacity .12s;
          white-space:nowrap; z-index:9; line-height:1.5; box-shadow:0 4px 14px #0008; }}
  #tip b {{ font-size:15px; font-variant-numeric:tabular-nums; }}
  .lgbar {{ display:flex; gap:20px; font-size:13px; color:#a8adbb; margin:10px 0 22px; }}
  .lg i {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px; }}
  .lg b {{ color:#e6e8ee; font-variant-numeric:tabular-nums; }}
  .note {{ font-size:12px; color:#6f7484; margin-top:18px; line-height:1.7; }}
</style></head><body><div class="wrap">
<h1>npm 下载量 · 三个自研插件</h1>
<div class="sub">{start} — {end}（{days} 天）· 数据源 api.npmjs.org · npm 按天下载数 T+1 更新</div>
<div class="cards">
  <div class="card" style="--c:{PKGS[0][2]}"><div class="n">{PKGS[0][1]}</div><div class="v">{totals[PKGS[0][1]]:,}</div></div>
  <div class="card" style="--c:{PKGS[1][2]}"><div class="n">{PKGS[1][1]}</div><div class="v">{totals[PKGS[1][1]]:,}</div></div>
  <div class="card" style="--c:{PKGS[2][2]}"><div class="n">{PKGS[2][1]}</div><div class="v">{totals[PKGS[2][1]]:,}</div></div>
  <div class="total"><div class="n">三包合计</div><div class="v">{total_all:,}</div></div>
</div>
<svg viewBox="0 0 {W} {svg_h}" xmlns="http://www.w3.org/2000/svg">
{"".join(s)}
</svg>
<div class="note">
  两条竖线：11-13 首版发布、11-25 三包同时发新版。峰值日与 npm registry 的 <code>time</code> 字段核对过。<br>
  npm 的下载数包含所有来源（CDN、镜像、市场页爬虫、我自己装验证的那几次），它回答「被拉取了多少次」，不回答「多少人在用」。<br>
  彩色虚线 = <b>非峰值日均</b>：剔除该包最高的两天（发布日）后，按有下载的天求日均。<b>它不等于「没人发新版本时的日常」</b>——这个数里含着发版后三天的余温，会明显高于两峰之间那段平线。想估「真正的日常」，看两峰之间那段线的最低处，不要看这条虚线。发布前那些 0 也不是「没人用」，是「还没上线」，所以不计入分母。
</div>
</div>
<div id="tip"></div>
<script>
var tip = document.getElementById('tip');
document.querySelectorAll('.dot').forEach(function(el){{
  el.addEventListener('mousemove', function(e){{
    tip.innerHTML = '<b>' + el.dataset.v + '</b> 次<br><span style="color:#8b90a0">'
                  + el.dataset.d + ' · ' + el.dataset.p + '</span>';
    tip.style.opacity = 1;
    var w = tip.offsetWidth, h = tip.offsetHeight, pad = 10;
    var x = e.clientX + 14;
    if (x + w > window.innerWidth - pad) x = e.clientX - w - 14;   // 右边放不下就翻到左边
    if (x < pad) x = pad;
    var y = e.clientY - h - 12;
    if (y < pad) y = e.clientY + 16;                                // 上边放不下就翻到下边
    tip.style.left = x + 'px';
    tip.style.top  = y + 'px';
  }});
  el.addEventListener('mouseleave', function(){{ tip.style.opacity = 0; }});
}});
</script>
</body></html>'''


def render(days: int = 30, out: str = None) -> str:
    """生成图表 HTML，返回输出路径。"""
    if out is None:
        out = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "自进化", "npm-downloads.html")
    html = build(days)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    print(f"[OK] {out}  ({len(html.encode('utf-8')):,} B)")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    render(a.days, a.out)


if __name__ == "__main__":
    main()
