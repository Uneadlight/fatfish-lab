"""lab find：强制在四层里同时找一个名字，把「不存在」从判断变成有证据的断言。

起因：2026-11-28 我连续两次把「我在某一层没搜到」当成「不存在」——
上午说「清单里 11 个目录我一个都没有」（其实在 repos/dafeiyu-lab 里），
下午说「仓库没有 CI」（其实在 .github/workflows/tests.yml 里）。
两次都是只搜了一层就下结论。

机制：这套搜索每次必须扫完四层并逐层表态；
只有四层全空，才允许打印「可以说不存在」。
"""
from __future__ import annotations

import os
from pathlib import Path

WORKSPACE = Path(r"D:\work")
DSH_HOME = Path(r"~/.dsh")

# 这些目录进去只会拖慢，且不可能藏「我需要找的项目文件」
HEAVY = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".tmp",
    ".pytest_cache", "models", "backup", "backups", "dist", "build",
    ".mypy_cache", ".ruff_cache", "htmlcov", "site-packages",
}
# profile 目录里更狠：会话/附件/存储都是几十万文件
DSH_HEAVY = HEAVY | {
    "sessions", "storages", "attachments", "bundles", "logs", "cache",
    "browsers", "skills", "plugins", ".browser", "profiles",
}


def _walk(root: Path, max_depth: int, skip: set[str], include_hidden: bool):
    """按深度剪枝地遍历，产出 Path。不跟软链接。"""
    if not root.exists():
        return
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        p = Path(dirpath)
        depth = len(p.parts) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
        # 逐层剪枝
        keep = []
        for d in dirnames:
            if d in skip:
                continue
            if not include_hidden and d.startswith("."):
                continue
            keep.append(d)
        dirnames[:] = keep
        for name in dirnames:
            yield p / name
        for name in filenames:
            if not include_hidden and name.startswith("."):
                continue
            yield p / name


def _hit(path: Path, needle: str) -> bool:
    # Windows 上路径用反斜杠，用户习惯写正斜杠——两边都归一化再比
    s = str(path).lower().replace("\\", "/")
    n = needle.lower().replace("\\", "/")
    return n in s


def _search(root: Path, needle: str, max_depth: int, skip: set[str],
            include_hidden: bool, limit: int) -> list[Path]:
    out: list[Path] = []
    for p in _walk(root, max_depth, skip, include_hidden):
        if _hit(p, needle):
            out.append(p)
            if len(out) >= limit:
                break
    return out


def _has_hidden_segment(path: Path, base: Path) -> bool:
    """路径里是否含以 . 开头的目录段（相对 base 之后的部分）。"""
    try:
        rel = path.relative_to(base)
    except ValueError:
        return False
    return any(part.startswith(".") and part not in (".", "..") for part in rel.parts)


def _fmt(paths: list[Path], workspace_label: Path | None = None) -> list[str]:
    lines = []
    for p in paths:
        try:
            rel = p.relative_to(workspace_label) if workspace_label else p
        except ValueError:
            rel = p
        lines.append(f"      {rel}")
    return lines


def find(name: str, limit: int = 8, quiet: bool = False) -> int:
    needle = name.lower()
    # 第 1 层排除 repos：它由第 2 层专门管，否则两层报同一批东西、看不出「我漏了哪层」
    layer1_skip = HEAVY | {"repos"}
    layers: list[tuple[str, Path, int, set[str], bool]] = [
        ("1 工作区根（不含 repos，不跳隐藏）", WORKSPACE, 3, layer1_skip, False),
        ("2 repos 下的 git 克隆", WORKSPACE / "repos", 5, HEAVY, False),
        ("3 工作区含隐藏目录（.github / .dsh 这类）", WORKSPACE, 5, HEAVY, True),
        ("4 DSH profile", DSH_HOME, 3, DSH_HEAVY, False),
    ]

    results: list[tuple[str, list[Path], int]] = []
    for label, root, depth, skip, hidden in layers:
        if not root.exists():
            results.append((label, [], 0))
            continue
        hits = _search(root, needle, depth, skip, hidden, limit)
        if hidden:
            # 第 3 层只报「靠隐藏目录才找到的」，否则和前两层重复
            hits = [h for h in hits if _has_hidden_segment(h, root)]
        total = len(hits)
        if total >= limit:
            total = limit
        results.append((label, hits, total))

    hit_layers = [r for r in results if r[1]]

    if not quiet:
        print(f"查找: {name}（子串匹配，不区分大小写）")
        print("─" * 62)
        for label, hits, total in results:
            if hits:
                more = " …" if total >= limit else ""
                print(f"[{label}]  {len(hits)} 命中{more}")
                for line in _fmt(hits, WORKSPACE):
                    print(line)
            else:
                print(f"[{label}]  0 命中")
        print("─" * 62)
        if hit_layers:
            print(f"结论：4 层中 {len(hit_layers)} 层命中 → **不许说「不存在」**")
        else:
            print("结论：四层全空 → 可以下「不存在」的结论（但记得顺口说扫了哪四层）")

    return 0 if hit_layers else 1
