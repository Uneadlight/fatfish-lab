"""lab fetch —— 用 Scrapling 抓网页（比 web_fetch 更可控）。

什么时候用它（触发信号写在这，省得每次想）：
  - `web_fetch` 超时 / 返回 403 / 被反爬拦
  - 要**精确取正文**（`--css article` / `--xpath //div[@id="main"]`）
  - 要**转 markdown**（`--md`，省 token，比原始 HTML 小一个数量级）
  - 要**控制超时/重试**（Scrapling 自带 3 次重试 + TLS 指纹伪造）

什么时候不用它：
  - 普通一次 GET 就能拿到的 → 直接用宿主 `web_fetch`，少一层进程
  - 需要**登录态**的站 → 用 `lab cdp` 走真实浏览器
  - 客户端渲染（SPA）且有反爬 → 加 `--stealth`（走 Playwright，慢但能过交互挑战）

实测（2026-11-20）：
  - `raw.githubusercontent.com` README：200 / 0.50s
  - `python.org`：200 / 49,260 chars HTML，`markdown()` 转出 12,238 chars
  - `r.text` **是空的**（`Response` 继承 Selector，text 是元素文本），要 `html_content` / `body` / `get_all_text()`
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

WORKER = Path(__file__).with_name("_scrapling_worker.py")
VENV_PY = Path(r"D:\work\tools\scrapling-venv\Scripts\python.exe")


def _run(url: str, mode: str, css: str | None, xpath: str | None,
         timeout: int, stealth: bool, max_chars: int) -> dict:
    if not VENV_PY.exists():
        return {"ok": False, "error": f"找不到 scrapling 的 venv：{VENV_PY}",
                "error_type": "MissingVenv"}
    cmd = [str(VENV_PY), str(WORKER),
           "--url", url, "--mode", mode, "--timeout", str(timeout), "--quiet"]
    if css:
        cmd += ["--css", css]
    if xpath:
        cmd += ["--xpath", xpath]
    if stealth:
        cmd += ["--stealth"]
    if max_chars:
        cmd += ["--max-chars", str(max_chars)]

    # Playwright 要往 %TEMP% 里 mkdtemp（playwright-artifacts-*），而 `pwsh` 工具的沙箱
    # 不允许写 C:\Users\...\AppData\Local\Temp\，会报 `EPERM: operation not permitted, mkdtemp`。
    # 把子进程的 TEMP/TMP 指到工作区内（`ops_bash`/`pwsh` 都能写），--stealth 才跑得通。
    env = dict(os.environ)
    tmpdir = Path(r"D:\work\.tmp")
    if tmpdir.exists():
        env["TEMP"] = str(tmpdir)
        env["TMP"] = str(tmpdir)
        env["TMPDIR"] = str(tmpdir)

    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout + 30, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"worker 超时（>{timeout + 30}s）", "error_type": "TimeoutExpired"}

    out = (p.stdout or "").strip()
    if not out:
        return {"ok": False,
                "error": (p.stderr or "").strip()[:500] or "worker 没有输出",
                "error_type": "EmptyOutput"}
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": out[:500], "error_type": "BadJSON"}


def fetch(url: str, mode: str = "html", css: str | None = None,
          xpath: str | None = None, timeout: int = 40, stealth: bool = False,
          max_chars: int = 0, out: str | None = None) -> dict:
    """抓一篇网页。返回 worker 的 dict（含 ok / status / content / error）。"""
    r = _run(url, mode, css, xpath, timeout, stealth, max_chars)
    if r.get("ok") and out:
        Path(out).write_text(r.get("content", ""), encoding="utf-8")
        r["saved_to"] = out
        r["content"] = ""
    return r


def register(sub):
    p = sub.add_parser(
        "fetch",
        help="用 Scrapling 抓网页（web_fetch 超时/被拦/要精确取正文时用它）",
    )
    p.add_argument("url", help="要抓的 URL")
    p.add_argument("--css", help="CSS 选择器，只取匹配元素的文本（如 'article' / 'main'）")
    p.add_argument("--xpath", help="XPath 选择器")
    p.add_argument("--md", action="store_true", help="转 markdown（省 token）")
    p.add_argument("--text", action="store_true", help="只要纯文本")
    p.add_argument("--body", action="store_true", help="要原始 bytes 解出来的 HTML")
    p.add_argument("--timeout", type=int, default=40, help="单次请求超时秒数（默认 40）")
    p.add_argument("--stealth", action="store_true",
                   help="走 StealthyFetcher（Playwright，能过 Cloudflare 交互挑战，慢）")
    p.add_argument("--max-chars", type=int, default=0, dest="max_chars",
                   help="截断到 N 字符（0=不截）")
    p.add_argument("--out", help="把内容写到这个文件（不打印正文）")
    p.add_argument("--json", action="store_true", help="输出 JSON（含 content）")

    def _run_cmd(a):
        mode = "md" if a.md else "text" if a.text else "body" if a.body else "html"
        r = fetch(a.url, mode=mode, css=a.css, xpath=a.xpath, timeout=a.timeout,
                  stealth=a.stealth, max_chars=a.max_chars, out=a.out)

        if a.json:
            print(json.dumps(r, ensure_ascii=False))
            return 0 if r.get("ok") else 1

        if not r.get("ok"):
            print(f"[FAIL] {r.get('error_type')}: {r.get('error')}")
            print("  提示：SPA/交互挑战可以加 --stealth；普通超时加大 --timeout")
            return 1

        head = f"[OK] status={r.get('status')} mode={r.get('mode')} length={r.get('length')}"
        if r.get("saved_to"):
            print(f"{head} -> {r['saved_to']}")
            return 0
        print(head)
        print("-" * 60)
        print(r.get("content", ""))
        return 0

    p.set_defaults(func=lambda a: sys.exit(_run_cmd(a)))
