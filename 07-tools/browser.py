#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lab browser — 本机浏览器的统一入口（启动 / 实例管理 / 取正文 / 等元素 / 填表 / 点击）。

为什么有这个：`lab cdp` 已经能跟「已经开着的浏览器」说话，但「怎么把它开起来、
用哪个 profile（登录态）、怎么取一段正文」这些事散在七八条手写命令里，每次都要
重新拼参数。这里把它们收成一组命令。

    lab browser open github              # 起 Edge，带 GitHub 登录态，CDP 9222
    lab browser open plain --url <URL>   # 起 Edge，干净 profile
    lab browser open douyin --url <URL>  # 起 Chrome，抖音专用
    lab browser list                     # 现在开着哪些
    lab browser text                     # 当前页正文
    lab browser text --selector "#main"  # 只取某块
    lab browser wait "#app_totp" --timeout 20
    lab browser fill "#login_field" "user"
    lab browser click "#submit"
    lab browser close github             # 或 close all
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# 2026-11-26：Windows 下 stdout 重定向到管道时默认用 locale(cp936)，中文会乱码，
# 调用方（lab.py / 测试）按 UTF-8 解码就得到「\ufffd」。和 lab.py 一样先强制 UTF-8。
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from cdp import WS, list_pages, pick_page, do_eval  # noqa: E402

STATE_DIR = Path(os.environ.get('DSH_BROWSER_DIR', r'~/.dsh\browsers'))
STATE = STATE_DIR / 'instances.json'

PROFILES = {
    'github': {'exe': 'edge', 'dir': str(STATE_DIR / 'github'), 'port': 9222},
    'douyin': {'exe': 'chrome', 'dir': str(STATE_DIR / 'douyin'), 'port': 9333},
    'plain': {'exe': 'edge', 'dir': str(STATE_DIR / 'plain'), 'port': 9444},
}

EXES = {
    'edge': [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
             r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'],
    'chrome': [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
               r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'],
}


def find_exe(name):
    for p in EXES.get(name, []):
        if Path(p).is_file():
            return p
    return None


def port_alive(port, timeout=1.5):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8', 'replace'))
    except Exception:
        return None


def load_state():
    try:
        return json.loads(STATE.read_text(encoding='utf-8'))
    except Exception:
        return {}


def save_state(d):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')


def resolve_port(a):
    if getattr(a, 'port', None):
        return a.port
    prof = getattr(a, 'profile', None)
    if prof in PROFILES:
        return PROFILES[prof]['port']
    # 都没指定：用最近启动、且端口还活着的那个实例（不然默认 9222 会连到空气上）
    st = load_state()
    for info in sorted(st.values(), key=lambda v: v.get('at', ''), reverse=True):
        port = info.get('port')
        if port and port_alive(port):
            return port
    return 9222


def close_ws(ws):
    try:
        ws.sock.close()
    except Exception:
        pass


INTERNAL = ('edge://', 'chrome://', 'devtools://', 'about:')


def pages_public(port):
    """只留真实网页：跳过 edge://sync-confirmation-dialog 这类浏览器内部页。"""
    return [t for t in list_pages(port)
            if not (t.get('url') or '').startswith(INTERNAL)]


def pick_public(port, index):
    pages = pages_public(port)
    if not pages:
        raise SystemExit('[FAIL] 没有可操作的真实页面（当前只有浏览器内部页）')
    if index < 0 or index >= len(pages):
        raise SystemExit(f'[FAIL] --tab {index} 越界，当前有 {len(pages)} 个真实页面')
    return pages[index]


def cmd_open(a):
    prof = PROFILES.get(a.profile)
    if not prof:
        print(f'[FAIL] 未知 profile {a.profile!r}，可选：{", ".join(PROFILES)}')
        return 2
    if port_alive(prof['port']):
        print(f'[OK] {a.profile} 已经在跑（端口 {prof["port"]}），直接复用')
        return 0
    exe = find_exe(prof['exe'])
    if not exe:
        print(f'[FAIL] 找不到 {prof["exe"]}，检查安装路径')
        return 2
    Path(prof['dir']).mkdir(parents=True, exist_ok=True)
    args = [exe, f'--remote-debugging-port={prof["port"]}',
            f'--user-data-dir={prof["dir"]}',
            '--no-first-run', '--no-default-browser-check']
    if a.headless:
        args.append('--headless=new')
    args.append(a.url or 'about:blank')
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) if os.name == 'nt' else 0
    proc = subprocess.Popen(args, close_fds=True, creationflags=flags)
    deadline = time.time() + (a.timeout or 25)
    while time.time() < deadline:
        if port_alive(prof['port']):
            st = load_state()
            st[a.profile] = {'pid': proc.pid, 'port': prof['port'],
                             'dir': prof['dir'], 'at': time.strftime('%Y-%m-%d %H:%M:%S')}
            save_state(st)
            print(f'[OK] {a.profile} 已启动 pid={proc.pid} 端口={prof["port"]}')
            return 0
        time.sleep(0.4)
    print(f'[FAIL] 启动后 {a.timeout or 25}s 内端口 {prof["port"]} 没有就绪')
    return 2


def cmd_list(a):
    st = load_state()
    if not st:
        print('没有记录。用 lab browser open <profile> 起一个。')
        return 0
    for name, info in st.items():
        port = info.get('port')
        alive = bool(port_alive(port)) if port else False
        mark = '运行中' if alive else '已关闭'
        print(f'{name:8s} 端口 {port} pid {info.get("pid")} {mark}')
    return 0


def cmd_close(a):
    st = load_state()
    targets = list(st) if (a.profile in (None, 'all')) else [a.profile]
    for name in targets:
        info = st.get(name)
        if not info:
            print(f'[WARN] {name} 没有记录')
            continue
        pid = info.get('pid')
        if pid:
            try:
                subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                               capture_output=True, timeout=20)
                print(f'[OK] 关闭 {name} (pid {pid})')
            except Exception as exc:
                print(f'[WARN] 关闭 {name} 失败：{exc}')
        st.pop(name, None)
    save_state(st)
    return 0


def cmd_text(a):
    port = resolve_port(a)
    page = pick_public(port, a.tab)
    ws = WS(page['webSocketDebuggerUrl'])
    try:
        if a.selector:
            expr = ('(function(){var e=document.querySelector('
                    + json.dumps(a.selector) + ');return e?e.innerText:"";})()')
        else:
            expr = '(document.body ? document.body.innerText : "")'
        txt = do_eval(ws, expr) or ''
    finally:
        close_ws(ws)
    if a.max_chars and len(txt) > a.max_chars:
        txt = txt[:a.max_chars] + f'\n...[截断，原文共 {len(txt)} 字符]'
    print(txt)
    return 0


def cmd_wait(a):
    port = resolve_port(a)
    deadline = time.time() + (a.timeout or 20)
    expr = f'!!document.querySelector({json.dumps(a.selector)})'
    last_err = None
    while time.time() < deadline:
        try:
            page = pick_public(port, a.tab)
            ws = WS(page['webSocketDebuggerUrl'])
            try:
                if do_eval(ws, expr):
                    print(f'[OK] 元素出现：{a.selector}')
                    return 0
            finally:
                close_ws(ws)
        except Exception as exc:
            last_err = exc
        time.sleep(0.5)
    msg = f'[FAIL] {a.timeout or 20}s 内没等到 {a.selector}'
    if last_err:
        msg += f'（最后一次错误：{type(last_err).__name__}: {str(last_err)[:120]}）'
    print(msg)
    return 2


def cmd_fill(a):
    port = resolve_port(a)
    page = pick_public(port, a.tab)
    ws = WS(page['webSocketDebuggerUrl'])
    try:
        expr = ('(function(){var e=document.querySelector(' + json.dumps(a.selector) + ');'
                'if(!e)return "NOT_FOUND";e.focus();e.value=' + json.dumps(a.value) + ';'
                'e.dispatchEvent(new Event("input",{bubbles:true}));'
                'e.dispatchEvent(new Event("change",{bubbles:true}));return "OK";})()')
        r = do_eval(ws, expr)
    finally:
        close_ws(ws)
    if r == 'OK':
        print(f'[OK] 已填入 {a.selector}')
        return 0
    print(f'[FAIL] 找不到元素 {a.selector}')
    return 2


def cmd_click(a):
    port = resolve_port(a)
    page = pick_public(port, a.tab)
    ws = WS(page['webSocketDebuggerUrl'])
    try:
        expr = ('(function(){var e=document.querySelector(' + json.dumps(a.selector) + ');'
                'if(!e)return "NOT_FOUND";e.scrollIntoView({block:"center"});'
                'e.click();return "OK";})()')
        r = do_eval(ws, expr)
    finally:
        close_ws(ws)
    if r == 'OK':
        print(f'[OK] 已点击 {a.selector}')
        if a.wait_ms:
            time.sleep(a.wait_ms / 1000)
        return 0
    print(f'[FAIL] 找不到元素 {a.selector}')
    return 2


def cmd_tabs(a):
    port = resolve_port(a)
    pages = pages_public(port)
    if not pages:
        print(f'[FAIL] 127.0.0.1:{port} 上没有 page 标签')
        return 2
    for i, t in enumerate(pages):
        print(f'[{i}] {t.get("title", "")[:60]}')
        print(f'     {t.get("url", "")[:120]}')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog='lab browser', description='本机浏览器统一入口')
    sub = ap.add_subparsers(dest='action', required=True)

    op = sub.add_parser('open', help='启动浏览器（带 CDP）')
    op.add_argument('profile', choices=list(PROFILES))
    op.add_argument('--url', default=None)
    op.add_argument('--headless', action='store_true')
    op.add_argument('--timeout', type=int, default=25)
    op.set_defaults(func=cmd_open)

    lp = sub.add_parser('list', help='列出已记录的实例')
    lp.set_defaults(func=cmd_list)

    cp = sub.add_parser('close', help='关掉实例')
    cp.add_argument('profile', nargs='?', default='all')
    cp.set_defaults(func=cmd_close)

    for name, fn, helptext, needs_sel in [
        ('text', cmd_text, '取页面正文', False),
        ('wait', cmd_wait, '等元素出现', True),
        ('click', cmd_click, '点击元素', True),
    ]:
        p = sub.add_parser(name, help=helptext)
        p.add_argument('selector', nargs='?' if not needs_sel else None)
        p.add_argument('--profile', default=None)
        p.add_argument('--port', type=int, default=None)
        p.add_argument('--tab', type=int, default=0)
        p.add_argument('--timeout', type=int, default=20)
        p.add_argument('--wait-ms', type=int, default=0)
        p.add_argument('--max-chars', type=int, default=0)
        p.set_defaults(func=fn)

    fp = sub.add_parser('fill', help='填表单')
    fp.add_argument('selector')
    fp.add_argument('value')
    fp.add_argument('--profile', default=None)
    fp.add_argument('--port', type=int, default=None)
    fp.add_argument('--tab', type=int, default=0)
    fp.set_defaults(func=cmd_fill)

    tp = sub.add_parser('tabs', help='列出标签页')
    tp.add_argument('--profile', default=None)
    tp.add_argument('--port', type=int, default=None)
    tp.set_defaults(func=cmd_tabs)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == '__main__':
    sys.exit(main())
