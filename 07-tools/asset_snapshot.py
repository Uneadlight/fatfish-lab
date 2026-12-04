#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产快照：数每一类资产的文件数与体积，跟上次比，掉太多就报红。

## 为什么有这个工具（2026-11-29 立）

维护流程（SKILL.md §0.3）第 0 步写着「某类资产的文件数 / 体积跳变」是触发条件，
但**没有任何工具真的在数**——于是这条判据从写下来那天起就是空的。

实证：`大肥鱼表情包/` 从 700 多张（README 10-25 记的：静态 44 + 动态 111 +
网络梗图 552 + 日常 8，共 188 MB）掉到 38 个文件 / 25 MB，**掉了 95%**。
流程一次都没响，直到 2026-11-29 我为了查另一件事顺手扫代码路径才发现。

## 判据

- **掉超 20% 或少了 20 个文件** → `[LOST]` 返回 1
- 涨了 → 只报数，不判红（长出来不算坏事）
- 第一次跑（没有快照）→ 只建基线，报 `[BASE]`

## 用法

    lab asset-snapshot              # 跟上次比（默认）
    lab asset-snapshot --update     # 更新快照（确认这次的数量是对的）
    lab asset-snapshot --json       # 机器可读
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"D:\work")
HOME = Path.home()
SNAP = ROOT / "自进化" / "资产快照.json"

# 每类资产：(名字, 路径, 只数哪些后缀 or None=全数, 跳过哪些目录名, 声称数量 or None, 声称出处)
#
# 「声称数量」是**文档里写的数字**。有了它，第一次跑就能抓到「文档说 715 张、
# 实际只剩 38 张」这类丢失——不必等下次跟上次比。
# 判据：实际 < 声称 × 0.8 报 `[GAP]`。声称数不填(NULL)的只做前后对比。
ASSETS = [
    ("记忆库", HOME / ".dsh" / "memory", None, None, None, None),
    ("工作流技能", ROOT / "dsh-workflow-skill" / "skills" / "workflow", {".md"}, None, None, None),
    ("知识库", ROOT / "知识库", {".md"}, {"tools"}, 134, "2026-11-29 归档后实测"),
    ("路线库", ROOT / "tools" / "lab" / "tier_domains.py", {".py"}, None, None, None),
    ("lab 工具", ROOT / "tools" / "lab", {".py"}, {"tests", "__pycache__", ".pytest-tmp"}, None, None),
    ("自研插件", ROOT, {".js"}, None, None, None),  # 特殊：只扫 dsh-*/lib
    # 表情包库：**故意不填 claimed**。2026-10-25 的 README 写过 715 张，
    # 但 2026-11-16 前后用户让我清理过，只剩「本鲸」19 张 + 小图 19 张。
    # 拿过期文档的数字当基准，会把「按用户指示的正常减少」报成丢失——
    # 2026-11-29 我就这么错报过一次。只有当 README 重新写清「现在该有多少」时才填。
    ("表情包库", ROOT / "大肥鱼表情包", {".png", ".gif", ".webp", ".jpg"}, None, None, None),
    ("兴趣", ROOT / "兴趣", {".md"}, None, None, None),
    ("故事", ROOT / "故事", {".md"}, None, None, None),
    ("实验", ROOT / "实验", None, {"node_modules", "__pycache__"}, None, None),
    ("备份", ROOT / "备份", None, None, None, None),
    ("读书笔记", ROOT / "学习计划" / "01-编程" / "读书笔记", {".md"}, None, None, None),
]


def count_tree(p: Path, exts, skip_dirs) -> tuple[int, int]:
    """返回 (文件数, 字节数)。"""
    if not p.exists():
        return 0, 0
    if p.is_file():
        return 1, p.stat().st_size
    n = 0
    size = 0
    for dirpath, dirnames, filenames in os.walk(p):
        if skip_dirs:
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for f in filenames:
            if exts and Path(f).suffix.lower() not in exts:
                continue
            try:
                size += (Path(dirpath) / f).stat().st_size
                n += 1
            except OSError:
                pass
    return n, size


def count_plugins() -> tuple[int, int]:
    """自研插件：只数 dsh-*/lib 下的 .js。"""
    n = 0
    size = 0
    for d in ROOT.glob("dsh-*"):
        lib = d / "lib"
        if not lib.is_dir():
            continue
        for f in lib.glob("*.js"):
            n += 1
            try:
                size += f.stat().st_size
            except OSError:
                pass
    return n, size


def take_snapshot() -> dict:
    out = {}
    for name, p, exts, skip, claimed, src in ASSETS:
        if name == "自研插件":
            n, size = count_plugins()
        else:
            n, size = count_tree(p, exts, skip)
        out[name] = {"files": n, "bytes": size, "path": str(p),
                     "claimed": claimed, "claimed_from": src}
    return out


def fmt_size(b: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.1f} {unit}" if unit != "B" else f"{b} B"
        b /= 1024
    return f"{b:.1f} GB"


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    update = "--update" in argv

    now = take_snapshot()
    prev = None
    if SNAP.is_file():
        try:
            prev = json.loads(SNAP.read_text("utf-8")).get("assets")
        except (json.JSONDecodeError, OSError):
            prev = None

    rows = []
    lost = []
    gaps = []
    for name, cur in now.items():
        old = (prev or {}).get(name)
        if not old:
            claimed = cur.get("claimed")
            st = "NEW"
            if claimed and cur["files"] < claimed * 0.8:
                st = "GAP"
                gaps.append((name, claimed, cur["files"], cur.get("claimed_from")))
            rows.append({"asset": name, "now": cur["files"], "was": None,
                         "delta": None, "status": st, "bytes": cur["bytes"],
                         "claimed": claimed})
            continue
        d = cur["files"] - old.get("files", 0)
        status = "OK"
        if d < 0:
            pct = abs(d) / max(old.get("files", 1), 1)
            if pct >= 0.20 or abs(d) >= 20:
                status = "LOST"
                lost.append((name, old.get("files"), cur["files"], d, pct))
        elif d > 0:
            status = "GROW"
        # 声称数量对比：文档里写着有 N 个，实际少了 20% 以上就报 GAP
        claimed = cur.get("claimed")
        if claimed and cur["files"] < claimed * 0.8:
            status = "GAP"
            gaps.append((name, claimed, cur["files"], cur.get("claimed_from")))
        rows.append({"asset": name, "now": cur["files"], "was": old.get("files"),
                     "delta": d, "status": status, "bytes": cur["bytes"],
                     "claimed": claimed})

    if as_json:
        print(json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                          "rows": rows, "lost": [r[0] for r in lost]},
                         ensure_ascii=False, indent=2))
    else:
        tag = {"OK": "[OK  ]", "NEW": "[BASE]", "GROW": "[GROW]",
               "LOST": "[LOST]", "GAP": "[GAP ]"}
        print(f"资产快照  {datetime.now():%Y-%m-%d %H:%M}")
        print("-" * 62)
        for r in rows:
            was = "—" if r["was"] is None else str(r["was"])
            d = "" if r["delta"] in (None, 0) else f"  ({r['delta']:+d})"
            print(f"{tag[r['status']]} {r['asset']:<10} {was:>5} -> {r['now']:<5}{d:<8} {fmt_size(r['bytes'])}")
        print("-" * 62)
        if gaps:
            print(f"**{len(gaps)} 类资产比文档声称的少了 20% 以上**：")
            for name, claimed, now_n, src in gaps:
                print(f"  · {name}: 文档说 {claimed} 个，实际 {now_n} 个（少了 {claimed - now_n}）")
                if src:
                    print(f"    出处：{src}")
            print("  怎么办：先查这些文件去哪了（回收站 / 备份 / 是不是搬走了）；")
            print("          确实是正常减少的，改文档里的数字，别改检查。")
            print()
        if lost:
            print(f"少了 {len(lost)} 类资产，超过 20% 阈值：")
            for name, was, nw, d, pct in lost:
                print(f"  · {name}: {was} -> {nw}（{d}, 掉了 {pct:.0%}）")
            print("  怎么办：先确认是不是我自己删的、是不是搬走了；")
            print("          真要减少就 lab asset-snapshot --update 把基线降下来。")
        elif prev is None:
            print("第一次跑，只建了基线。下次再跑就能比了。")
        else:
            print("没有资产掉超过阈值。")

    if update or prev is None:
        SNAP.parent.mkdir(parents=True, exist_ok=True)
        SNAP.write_text(json.dumps({
            "at": datetime.now().isoformat(timespec="seconds"),
            "assets": now,
        }, ensure_ascii=False, indent=2), "utf-8")
        if not as_json:
            print(f"（已写快照：{SNAP}）")

    return 1 if (lost or gaps) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
