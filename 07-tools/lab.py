#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""lab - 把反复重写的一次性脚本收成子命令。

起因：2026-10-31 清点发现 `E:\\DS公作区\\tools\\gh-login` 下积压 68 个 `_*.py`/`_*.cjs`，
其中「往决策日志追加一段」写了 6 个、「读 app.asar」写了 4 个，全是同一件事写了多遍。
这不是懒，是没有把"这一次"变成"这一类"。

用法:
  lab log --mark "2026-11-01 09:0x" --title "标题" --body-file body.md
  lab log --mark "..." --title "..." --stdin
  lab log --tail 3
  lab asar list [关键字]
  lab asar desc [关键字]
  lab asar read <包内路径> [--max 1200]

退出码: 0 成功 / 1 用途错误 / 2 目标缺失
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:/work')
DECISION_LOG = ROOT / '自进化' / '决策日志.md'
ASAR = Path(r'D:\DeepSeek Harness\resources\app.asar')
DEFAULT_REPO = ROOT  # 2026-11-13 修：默认提交目标是工作区根，不再是 repos/dafeiyu-lab
# 之前默认指向作品集仓库，导致日常 `lab commit` 不传 --repo 时永远报「没有改动、无事可做」——
# 它看的是另一个仓库。要在作品集仓库提交，显式 --repo repos/dafeiyu-lab。
DEFAULT_PLAN = ROOT / 'tools' / 'lab' / 'release-plan.txt'

REQUIRED_SECTIONS = ('做了什么', '为什么', '取舍', '教训')


def _has_section(body: str, name: str) -> bool:
  """这一节算不算写了：`**做了什么**`（行内加粗）或 `## 做了什么`（markdown 标题）都算。

  2026-11-03 修：原来只认 `**X**`，我自己用 `## X` 写就被误报。
  判据应该是「有没有这个分段」，不是「用哪种标记语法」。
  """
  import re as _re
  pat = r'(\*\*\s*' + _re.escape(name) + r'\s*\*\*)|(^#{2,4}\s*' + _re.escape(name) + r')'
  return _re.search(pat, body, _re.MULTILINE) is not None

JOURNAL = ROOT / 'tools' / 'lab' / 'journal.jsonl'
# 纠正日志：用户纠正我时，记下「原话 / 我原来的想法 / 改成了什么」。
# 记忆库存结论（对的是什么），这里存过程（我原来错在哪）——后者才是能复盘的东西。
CORRECTIONS = ROOT / '自进化' / 'corrections.jsonl'


def journal(action: str, **fields) -> None:
  """先落盘，再执行 —— 参照 dsh-superagent 的 stored work。

  一个动作「做了什么决定」先记下来，再去做。中途崩了，日志里会有 start 但没有
  done，下次一眼看得出上次没走完，而不是靠回忆「我上次好像拷过」。写不了日志
  不该阻断主流程（否则因为日志挂了就干不了活），但要说出来。
  """
  row = {'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'action': action, **fields}
  try:
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open('a', encoding='utf-8', newline='\n') as handle:
      handle.write(json.dumps(row, ensure_ascii=False) + '\n')
  except OSError as exc:
    print(f'[WARN] journal 写入失败（不影响本次执行）: {exc}')


# 2026-11-26 迁到工作区：`~/.dsh/lab-calls.log` 在 ops_bash 里跑 python 时
# 持续报 `PermissionError [Errno 13]`（bash 的 `>>` 能写、python 的 `open('a')` 不能，
# 沙箱 ACL 按可执行文件给），断记会静默让 `lab tools` 统计偏少。
# 工作区根目录一定能写，且 `.tmp` 会被清理脚本扫，所以放根目录 + 进 .gitignore。
CALL_LOG = Path(r'D:/work/.lab-calls.log')
LEGACY_CALL_LOG = Path.home() / '.dsh' / 'lab-calls.log'
CALL_LOG_MAX_BYTES = 8 * 1024 * 1024   # 8 MB 就滚一份，别无限长


def _rotate_call_log() -> None:
  """2026-12-01：日志从没轮转过，7,556 行 / 343 KB 一直涨。

  超 8 MB 就把当前文件改名成 `.lab-calls.log.1`（覆盖上一份），只留一份历史；
  轮转失败不能让记录本身挂掉，所以整段吞 OSError。
  """
  try:
    if CALL_LOG.exists() and CALL_LOG.stat().st_size >= CALL_LOG_MAX_BYTES:
      CALL_LOG.replace(CALL_LOG.with_suffix('.log.1'))
  except OSError:
    pass


def _record_call(a: argparse.Namespace) -> None:
  """记一笔 lab 子命令调用，给 `lab tools` 统计用（2026-11-05 加）。

  为什么不从 DSH 的 tool 事件统计：`lab xxx` 是 pwsh 里的一条命令，
  会话记录里只看得到「pwsh 被调用」，看不到具体哪个 lab 子命令——
  用它量「工具用了没」等于用错的尺子量。写失败不能影响命令本身。
  """
  try:
    fn = getattr(a, 'func', None)
    name = getattr(fn, '__name__', '?')
    if name.startswith('cmd_'):
      name = name[4:]
    CALL_LOG.parent.mkdir(parents=True, exist_ok=True)
    # 首跑从旧位置（~/.dsh）迁移一次历史数据，之后不再碰它
    if not CALL_LOG.exists() and LEGACY_CALL_LOG.exists():
      try:
        CALL_LOG.write_bytes(LEGACY_CALL_LOG.read_bytes())
      except OSError:
        pass
    _rotate_call_log()
    row = {'at': datetime.now().isoformat(timespec='seconds'), 'cmd': name}
    with CALL_LOG.open('a', encoding='utf-8', newline='\n') as handle:
      handle.write(json.dumps(row, ensure_ascii=False) + '\n')
  except Exception as exc:  # noqa: BLE001 - 统计失败绝不能影响命令本身，但也不能完全藏
    # 2026-11-20 修：原来是 `pass`，把 PermissionError 静默吞了 21 小时
    # （pwsh 工具沙箱禁写 ~/.dsh，ops_bash 不禁止 → 换 shell 就断记，
    #  而断记没有任何表现，直到做能力盘点才发现"最近一周数据只有 9 条"）。
    # 2026-11-26 再修：ops_bash 里 bash 能写 ~/.dsh、python 的 open('a') 不能（沙箱按可执行文件给 ACL），
    # 所以主路径整体迁到工作区根目录；这条 warn 留着——万一哪天工作区也写不进去，仍要出声。
    print(f'[warn] lab 调用日志写不进去（{type(exc).__name__}），统计会漏这一条：'
          f'{exc}', file=sys.stderr)


def _fail(code: int, msg: str) -> int:
  tag = '能力缺失' if code == 2 else '用途错误'
  print(f'[FAIL:{tag}] {msg}')
  return code


# ---------------------------------------------------------------- log


def _split_entries(text: str) -> list[str]:
  chunks = text.split('\n## ')
  if not chunks:
    return []
  head = chunks[0]
  entries = [head] if head.strip() else []
  entries.extend('## ' + c for c in chunks[1:])
  return entries


def cmd_log(a: argparse.Namespace) -> int:
  if not DECISION_LOG.exists():
    return _fail(2, f'决策日志不存在: {DECISION_LOG}')
  text = DECISION_LOG.read_text(encoding='utf-8')

  if a.tail:
    entries = _split_entries(text)
    print(f'共 {len(entries)} 段，最后 {a.tail} 段：')
    for e in entries[-a.tail:]:
      print('  ' + e.strip().split('\n', 1)[0])
    return 0

  if not a.mark:
    return _fail(1, '需要 --mark（时间锚点，也是幂等依据）')
  if not a.title:
    return _fail(1, '需要 --title')
  if a.mark in text:
    print(f'SKIP: {a.mark} 已存在，不重复写')
    return 0

  if a.body_file:
    body_path = Path(a.body_file)
    if not body_path.exists():
      return _fail(2, f'正文文件不存在: {body_path}')
    body = body_path.read_text(encoding='utf-8')
  elif a.stdin:
    body = sys.stdin.read()
  else:
    return _fail(1, '需要 --body-file 或 --stdin')

  body = body.lstrip('\ufeff').strip()   # PS 5.1 的 Out-File -Encoding utf8 会带 BOM
  missing = [s for s in REQUIRED_SECTIONS if not _has_section(body, s)]
  if missing:
    print(f'[WARN] 缺小标题: {", ".join(missing)}（写 **做了什么** 或 ## 做了什么 都算）')

  # body 里的 ## 要降一级：它们是条目内的小标题，不是新条目。
  # 2026-11-07 修：以前原样写入，一天之内就攒出 60+ 个假条目
  #（「做了什么」「为什么」「验收」「根因」全被当成了同级条目）。
  body = re.sub(r'(?m)^##\s+', '### ', body)

  entry = f'\n## {a.mark} {a.title}\n\n{body}\n'
  if a.dry:
    print(entry)
    return 0

  with open(DECISION_LOG, 'a', encoding='utf-8', newline='\n') as f:
    f.write(entry)
  print(f'OK {len(text)} -> {len(text) + len(entry)} chars')
  return 0


# ------------------------------------------------------------- stage

# 顺序敏感：长的先替换，否则 `~/.dsh` 会先被 `~` 吃掉
# 2026-12-04 补正斜杠变体：05-reports 与 07-tools 里有 `~/...` 形式，
# 旧规则只认反斜杠，脱敏漏网后扫描照报 [STOP]（132 行路径命中）。
SCRUB_RULES = [
  (r'C:\\Users\\<user>\\AppData\\Local', '%LOCALAPPDATA%'),
  (r'%LOCALAPPDATA%', '%LOCALAPPDATA%'),
  (r'C:\\Users\\<user>\\.dsh', '~/.dsh'),
  (r'~/\.dsh', '~/.dsh'),
  (r'C:\\Users\\<user>', '~'),
  (r'~', '~'),
  (r'E:\\DS公作区\\进阶-20261029', '.'),
  (r'.', '.'),
  (r'E:\\DS公作区', 'D:\\work'),
  (r'D:/work', 'D:/work'),
  (r'<user>', '<user>'),
  (r'用户|用户', '用户'),
]

TEXT_SUFFIXES = {'.md', '.py', '.js', '.mjs', '.json', '.yml', '.yaml', '.txt', '.patch'}

BAD_PATTERN = re.compile(r'C:\\Users\\<user>|E:\\DS公作区|<user>|用户|用户')

SECRET_PATTERNS = [
  ('openai-key', re.compile(r'sk-[A-Za-z0-9_\-]{20,}')),
  ('github-token', re.compile(r'\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})')),
  ('bearer', re.compile(r'Bearer\s+[A-Za-z0-9._\-]{20,}')),
  ('private-key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
  ('password', re.compile(r'(?i)\b(password|passwd|secret)\s*[:=]\s*[\'"][^\'"]{6,}[\'"]')),
  ('private-ip', re.compile(r'\b(192\.168|10\.\d{1,3}|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b')),
  # 2026-12-04 修：`dsh-env-doctor@0.6.25` 这类「包名@版本」曾被当成邮箱误报（domain 以数字开头）。
  # 真邮箱的域名首段不会是纯数字，所以排除 domain 以数字开头的情况。
  ('email', re.compile(r'\b[\w.+-]+@(?!users\.noreply\.github\.com)(?!\d)[\w-]+\.[\w.]{2,}\b')),
]


def _load_plan(plan_path: Path) -> list[tuple[Path, str]]:
  if not plan_path.exists():
    raise FileNotFoundError(plan_path)
  pairs: list[tuple[Path, str]] = []
  for raw in plan_path.read_text(encoding='utf-8').splitlines():
    line = raw.strip()
    if not line or line.startswith('#'):
      continue
    if '=>' not in line:
      raise ValueError(f'行格式应为「源 => 仓库内路径」: {raw}')
    left, right = (s.strip() for s in line.split('=>', 1))
    src = Path(left) if Path(left).is_absolute() else ROOT / left
    pairs.append((src, right))
  return pairs


def _auto_lab_entries(pairs: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
  """tools/lab 下的脚本和数据文件自动进发布清单（P12：加工具不必再手写一行）。

  跳过 `_` 开头（一次性/内部修 BOM 之类）和 `test_` 开头（测试）。
  清单里已写过的按 resolve() 去重，先手写也不会重复发布。
  """
  base = Path(__file__).resolve().parent
  covered = {p.resolve() for p, _ in pairs}
  extra: list[tuple[Path, str]] = []
  for p in sorted(base.iterdir()):
    if not p.is_file() or p.suffix not in {'.py', '.json', '.ps1'}:
      continue
    if p.name.startswith('_') or p.name.startswith('test_'):
      continue
    if p.resolve() in covered:
      continue
    extra.append((p, f'07-tools/{p.name}'))
  return extra


def _scrub_text(text: str) -> str:
  for pattern, repl in SCRUB_RULES:
    text = re.sub(pattern, lambda _m, r=repl: r, text)
  return text


def cmd_stage(a: argparse.Namespace) -> int:
  # 2026-11-19 修（盲审第 6 条）：原来 `repo = Path(a.repo) if a.repo else DEFAULT_REPO`，
  # 而 DEFAULT_REPO = 工作区根。但 stage 的目标是**发布仓库**（release-plan.txt 自己是
  # 「fatfish-lab 发布清单」，条目落到 07-tools/ 06-design/ 这棵 fatfish-lab 的树），
  # 不是主仓库。实测已经污染过一次：工作区根下留着 07-tools/（53 文件 924 KB，是
  # tools/lab 的旧副本）和 06-design/（2 文件）。且复制后 `repo.rglob('*')` 会扫到
  # tools/lab/claims.py 里的 `D:\work` 打 [STOP]，**已复制的文件不回滚**。
  # 所以这里改成「必须显式给 --repo」——猜错的代价（污染 + 无法回滚）比多打几个字大。
  if not a.repo:
    return _fail(2, '必须显式给 --repo <发布仓库目录>：stage 的目标是发布仓库（fatfish-lab），'
                    '不是工作区根。默认值猜错过一次，已改成必填。')
  repo = Path(a.repo)
  plan = Path(a.plan) if a.plan else DEFAULT_PLAN
  if not repo.exists():
    return _fail(2, f'仓库目录不存在: {repo}')
  try:
    pairs = _load_plan(plan)
  except Exception as exc:  # noqa: BLE001 - 清单读不了就是读不了，原因直接报
    return _fail(2, f'读发布清单失败: {exc}')
  auto = [] if getattr(a, 'no_auto', False) else _auto_lab_entries(pairs)
  if auto:
    print(f'[AUTO] lab 里新增的 {len(auto)} 个（清单没写，自动补）：')
    for src, rel in auto:
      print(f'  {src.name} -> {rel}')
    pairs = pairs + auto
  if not pairs:
    return _fail(1, f'清单里没有条目: {plan}')

  # 展开清单：目录条目递归成文件条目（copy2 不能拷目录）
  targets: list[tuple[Path, Path, str]] = []
  missed: list[tuple[Path, str]] = []
  for src, rel in pairs:
    if not src.exists():
      missed.append((src, rel))
      continue
    if src.is_dir():
      for f in sorted(src.rglob('*')):
        if f.is_file():
          inner = f.relative_to(src).as_posix()
          targets.append((f, repo / rel / inner, f'{rel}/{inner}'))
    else:
      targets.append((src, repo / rel, rel))

  copied: list[tuple[str, int]] = []
  scrubbed: list[str] = []
  if not a.dry:
    # 先落盘：这条记下去之后才开始动发布仓库。中途崩了，日志里会留下一个没有
    # 对应 done 的 start —— 下次知道上次停在哪儿，不用靠回忆。
    journal(
      'stage.start',
      repo=str(repo),
      files=[rel for _, _, rel in targets],
      missed=[rel for _, rel in missed],
    )
  for src, dst, rel in targets:
    if a.dry:
      copied.append((rel, src.stat().st_size))
      continue
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    copied.append((rel, dst.stat().st_size))
    if dst.suffix.lower() in TEXT_SUFFIXES:
      text = dst.read_text(encoding='utf-8', errors='strict')
      cleaned = _scrub_text(text)
      if cleaned != text:
        dst.write_text(cleaned, encoding='utf-8', newline='\n')
        scrubbed.append(rel)

  prefix = '[dry] ' if a.dry else ''
  print(f'{prefix}拷贝 {len(copied)} 个：')
  for rel, size in copied:
    print(f'  {rel}  ({size:,} B)')
  if scrubbed:
    print(f'脱敏 {len(scrubbed)} 个：')
    for rel in scrubbed:
      print('  ' + rel)
  if missed:
    print(f'[MISS] {len(missed)} 个源文件不存在：')
    for src, rel in missed:
      print(f'  {src}  -> {rel}')

  if a.skip_scan:
    print('\n跳过扫描（--skip-scan）')
    return 1 if missed else 0

  print(f'\n=== 安全扫描（{repo.name}）===')
  path_hits = 0
  secret_hits = 0
  for path in repo.rglob('*'):
    if not path.is_file() or '.git' in path.parts:
      continue
    if path.suffix.lower() not in TEXT_SUFFIXES:
      continue
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    # 规则定义行豁免：SCRUB_RULES / BAD_PATTERN / SECRET_PATTERNS 本身就是「要把本机
    # 路径和密钥找出来替换掉」的规则，扫描器抓自己等于杀软特征库报病毒。只豁免本文件
    # 里的这三段定义，文件其余部分照抓。
    rule_lines: set[int] = set()
    if path.name == Path(__file__).name:
      in_block = False
      for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith('SCRUB_RULES = [') or s.startswith('SECRET_PATTERNS = ['):
          in_block = True
        if s.startswith('BAD_PATTERN ='):
          rule_lines.add(i)
          continue
        if in_block:
          rule_lines.add(i)
          if s == ']':
            in_block = False
    for idx, line in enumerate(lines, 1):
      if idx - 1 in rule_lines:
        continue
      if BAD_PATTERN.search(line):
        path_hits += 1
        if path_hits <= 10:
          print(f'  [路径] {path.relative_to(repo)}:{idx}: {line.strip()[:100]}')
      for name, rx in SECRET_PATTERNS:
        if rx.search(line):
          secret_hits += 1
          if secret_hits <= 10:
            print(f'  [凭证:{name}] {path.relative_to(repo)}:{idx}: {line.strip()[:100]}')
  print(f'  路径命中 {path_hits} 行 / 凭证命中 {secret_hits} 行')

  if path_hits or secret_hits:
    print('  [STOP] 不为 0，不许发布')
    if not a.dry:
      journal('stage.aborted', reason='scan', path_hits=path_hits, secret_hits=secret_hits)
    return 1
  print('  [OK] 可以发布')
  if not a.dry:
    journal('stage.done', files=len(copied), scrubbed=len(scrubbed), missed=len(missed))
  return 1 if missed else 0


# --------------------------------------------------------------- asar


def _asar_index():
  """返回 (header, data_start)。asar 头: offset 0/4/8/12 四个 uint32，JSON 从 16 起。"""
  with open(ASAR, 'rb') as f:
    head = f.read(16)
    if len(head) < 16:
      raise ValueError('asar 头不足 16 字节')
    json_size = int.from_bytes(head[12:16], 'little')
    raw = f.read(json_size)
  data_start = 16 + json_size
  data_start += (4 - data_start % 4) % 4
  return json.loads(raw.decode('utf-8')), data_start


def _walk(node, prefix=''):
  for name, child in (node.get('files') or {}).items():
    path = f'{prefix}/{name}' if prefix else name
    if 'files' in child:
      yield from _walk(child, path)
    else:
      yield path, child


def _read_node(fh, data_start: int, node) -> bytes:
  size = int(node.get('size', 0))
  offset = int(node.get('offset', 0))
  fh.seek(data_start + offset)
  return fh.read(size)


def _lookup(header, inner_path: str):
  cur = header
  for part in [p for p in inner_path.split('/') if p]:
    files = cur.get('files') or {}
    if part not in files:
      return None
    cur = files[part]
  return cur


def cmd_find(a: argparse.Namespace) -> int:
    """四层同时搜一个名字——治「我在一层没搜到就当它不存在」。"""
    import finder
    return finder.find(a.name, limit=a.limit, quiet=a.quiet)


def cmd_asar(a: argparse.Namespace) -> int:
  if not ASAR.exists():
    return _fail(2, f'asar 不存在: {ASAR}')
  try:
    header, data_start = _asar_index()
  except Exception as exc:  # noqa: BLE001 - 解析失败原因不重要，报出来即可
    return _fail(2, f'解析 asar 头失败: {exc}')

  needle = (a.keyword or '').lower()

  if a.action == 'read':
    if not a.keyword:
      return _fail(1, 'read 需要包内路径')
    node = _lookup(header, a.keyword)
    if node is None or 'files' in node:
      return _fail(2, f'不是文件或不存在: {a.keyword}')
    with open(ASAR, 'rb') as fh:
      blob = _read_node(fh, data_start, node)
    text = blob.decode('utf-8', 'replace')
    if a.max and len(text) > a.max:
      print(text[: a.max])
      print(f'\n... (截断，共 {len(text)} 字符，--max 0 看全部)')
    else:
      print(text)
    return 0

  # list / desc：只列 package.json，desc 额外带 description
  rows: list[tuple[str, str, str, str]] = []
  with open(ASAR, 'rb') as fh:
    for path, node in _walk(header):
      if not path.endswith('/package.json'):
        continue
      if needle and needle not in path.lower():
        continue
      try:
        meta = json.loads(_read_node(fh, data_start, node).decode('utf-8'))
      except Exception:  # noqa: BLE001 - 坏掉的 package.json 直接跳过
        continue
      name = str(meta.get('name') or '')
      version = str(meta.get('version') or '')
      desc = ' '.join(str(meta.get('description') or '').split())
      if a.action == 'list':
        rows.append((name, version, '', path))
      else:
        rows.append((name, version, desc[:110], path))

  for name, version, desc, path in sorted(rows):
    if a.action == 'list':
      print(f'  {name} {version}')
    else:
      print(f'  {name} {version}')
      if desc:
        print(f'      {desc}')
  print(f'共 {len(rows)} 个')
  return 0


# ---------------------------------------------------------------- github


def _token() -> str:
  p = Path.home() / '.dsh' / 'github-token.txt'
  if not p.exists():
    raise SystemExit('[FAIL:能力缺失] 没有 GitHub token，先跑 github_device_login.py')
  return p.read_text(encoding='utf-8').strip()


def _gh(method: str, path: str, payload=None) -> tuple[int, dict]:
  data = json.dumps(payload).encode('utf-8') if payload is not None else None
  headers = {
    'Accept': 'application/vnd.github+json',
    'Authorization': f'Bearer {_token()}',
    'User-Agent': 'lab/1.0',
    'X-GitHub-Api-Version': '2022-11-28',
  }
  if data:
    headers['Content-Type'] = 'application/json'
  req = urllib.request.Request(f'https://api.github.com{path}', data=data, method=method, headers=headers)
  try:
    with urllib.request.urlopen(req, timeout=45) as r:
      body = r.read().decode('utf-8')
      return r.status, (json.loads(body) if body.strip() else {})
  except urllib.error.HTTPError as e:
    return e.code, {'error': e.read().decode('utf-8', 'replace')[:300]}


def _slug(a: argparse.Namespace) -> str:
  """把 --repo 归一成 owner/repo。

  2026-11-02 修：原来直接把 --repo 原样塞进 URL，传本地路径（含中文）时
  urllib 抛 `UnicodeEncodeError: 'ascii' codec can't encode characters in
  position 16-18`——报错跟真实原因（参数形态错了）完全对不上。现在两种形态都收：
  ① `owner/repo` 直接用；② 本地仓库路径 → 问 git remote 要。
  """
  raw = (getattr(a, 'repo', None) or '').strip()
  if not raw:
    cfg = ROOT / 'tools' / 'gh-login' / 'ghctl-default.txt'
    if cfg.exists():
      return cfg.read_text(encoding='utf-8').strip()
    return 'Uneadlight/fatfish-lab'

  if re.fullmatch(r'[\w.-]+/[\w.-]+', raw):
    return raw

  path = Path(raw).expanduser()
  if path.is_dir() and (path / '.git').exists():
    import subprocess

    git = ROOT / 'tools' / 'git' / 'cmd' / 'git.exe'
    if git.exists():
      r = subprocess.run((str(git), '-C', str(path), 'remote', 'get-url', 'origin'),
                         capture_output=True, text=True, encoding='utf-8')
      m = re.search(r'github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$', (r.stdout or '').strip())
      if m:
        return m.group(1)

  raise SystemExit(
    '[FAIL:用途错误] --repo 要 owner/repo（如 Uneadlight/fatfish-lab），'
    f'或者一个带 origin remote 的本地仓库路径；收到：{raw}'
  )


def cmd_ci(a: argparse.Namespace) -> int:
  sha = a.sha or 'HEAD'
  if a.wait:
    print(f'等 {a.wait}s 让 CI 起来 …')
    time.sleep(a.wait)

  slug = _slug(a)
  code, data = _gh('GET', f'/repos/{slug}/commits/{sha}/check-runs')
  if code != 200:
    print(f'[FAIL:执行失败] check-runs {code}: {data.get("error", "")}')
    return 1

  runs = data.get('check_runs', [])
  print(f'{slug} @ {sha} → {len(runs)} 个 check run')
  if not runs:
    print('  （还没有 run，可能仍在排队）')
  for r in runs:
    print(f'  {r["name"]:<30} {r["status"]:<12} {r.get("conclusion") or "-"}')

  code2, st = _gh('GET', f'/repos/{slug}/commits/{sha}/status')
  if code2 == 200:
    print(f'合并状态：{st.get("state")}（{st.get("total_count", 0)} 个 status）')

  pending = [r for r in runs if r['status'] != 'completed']
  failed = [r for r in runs if r.get('conclusion') not in (None, 'success', 'skipped')]
  if pending:
    print(f'\n[WAIT] 还有 {len(pending)} 个未完成')
    return 2
  if failed:
    print(f'\n[FAIL] {len(failed)} 个失败')
    return 1
  if runs:
    print('\n[OK] 全部通过')
  return 0


def cmd_plugins(a: argparse.Namespace) -> int:
  base = Path(a.profile) if a.profile else Path.home() / '.dsh' / 'profiles' / 'desktop'
  pkg = base / 'package.json'
  if not pkg.exists():
    return _fail(2, f'找不到 profile: {pkg}')
  deps = json.loads(pkg.read_text(encoding='utf-8')).get('dependencies', {})
  node = base / 'node_modules'

  rows: list[tuple[str, str, str, str]] = []
  for name in sorted(deps):
    meta_path = node / name / 'package.json'
    if not meta_path.exists():
      rows.append((name, 'MISSING', '', ''))
      continue
    try:
      meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001 - 坏 JSON 也要列出来
      rows.append((name, 'BADJSON', '', str(exc)[:40]))
      continue
    client = 'Y' if (meta.get('dsh') or {}).get('client') else '-'
    desc = ' '.join(str(meta.get('description') or '').split())[:88]
    rows.append((name, str(meta.get('version') or ''), client, desc))

  for name, ver, client, desc in rows:
    print(f'{name:<34} {ver:<10} {client:<2} {desc}')
  total = len(rows)
  with_client = sum(1 for r in rows if r[2] == 'Y')
  print(f'TOTAL {total}  (client bundle: {with_client})')
  return 0


# ------------------------------------------------------------ outdated

# 用户已明确决定不升级的包（mem_mwlpe0h4_3da9ek）：不报「可升级」，只报状态。
PINNED_PKGS = {
  'dsh-context': '已停更，够用（用户 2026-11-18 定）',
}


def _self_built_names() -> set[str]:
  """从 deploy.py 的 SELF_BUILT 读自研清单（不扫目录、不靠记忆）。"""
  import re as _re
  text = (ROOT / 'tools' / 'lab' / 'deploy.py').read_text(encoding='utf-8')
  m = _re.search(r"SELF_BUILT\s*=\s*\[(.*?)\n\]", text, _re.S)
  if not m:
    return set()
  return set(_re.findall(r"'([^']+)'", m.group(1)))


def _installed_version(base: Path, name: str) -> str | None:
  p = base / 'node_modules' / name / 'package.json'
  if not p.exists():
    return None
  try:
    return json.loads(p.read_text(encoding='utf-8')).get('version')
  except Exception:  # noqa: BLE001 - 坏 JSON 当读不到
    return None


def _latest_version(name: str, timeout: int = 8) -> tuple[str | None, str | None]:
  """从 npmmirror 拿 latest；返回 (版本, 错误)。不起子进程，比 npm view 快。"""
  import urllib.error
  import urllib.parse
  import urllib.request
  url = 'https://registry.npmmirror.com/' + urllib.parse.quote(name, safe='@') + '/latest'
  try:
    with urllib.request.urlopen(url, timeout=timeout) as r:
      return json.loads(r.read().decode()).get('version'), None
  except urllib.error.HTTPError as e:
    return None, f'HTTP {e.code}'
  except Exception as e:  # noqa: BLE001 - 网络类错误一律当查不到
    return None, type(e).__name__


def _diff_kind(cur: str | None, latest: str | None) -> str:
  """比较版本号，返回 same / major / minor / patch / ?。"""
  import re as _re
  def norm(v: str) -> list[int]:
    parts = [int(x) for x in _re.findall(r'\d+', v)[:3]]
    while len(parts) < 3:
      parts.append(0)
    return parts
  if not cur or not latest:
    return '?'
  a, b = norm(cur), norm(latest)
  if a == b:
    return 'same'
  if b[0] != a[0]:
    return 'major'
  if b[1] != a[1]:
    return 'minor'
  return 'patch'


def cmd_outdated(a: argparse.Namespace) -> int:
  """列已装第三方插件的「当前版本 vs npm 最新版」，只报不升。

  触发信号：用户说「检查外来插件更新」「有没有新版」「要不要升级」时。
  判据不是有更新就跟——先看更新内容，评估对我有没有用，再决定（mem_mvp9udd3_rs6zis）。
  """
  base = Path(a.profile) if a.profile else Path.home() / '.dsh' / 'profiles' / 'desktop'
  pkg = base / 'package.json'
  if not pkg.exists():
    return _fail(2, f'找不到 profile: {pkg}')
  deps = json.loads(pkg.read_text(encoding='utf-8')).get('dependencies', {})
  self_built = _self_built_names()

  rows = []
  for name in sorted(deps):
    if name in self_built or name.startswith('@local/'):
      continue
    if name in PINNED_PKGS:
      rows.append((name, _installed_version(base, name), None, None, 'pinned'))
      continue
    cur = _installed_version(base, name)
    latest, err = _latest_version(name)
    rows.append((name, cur, latest, err, _diff_kind(cur, latest) if latest else '-'))

  if a.json:
    out = [
      {'name': n, 'current': c, 'latest': l, 'error': e, 'kind': k,
       'note': PINNED_PKGS.get(n, '')}
      for n, c, l, e, k in rows
    ]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

  print(f'{"包名":<30} {"当前":<12} {"最新":<12} {"差距":<6} 判定')
  print('-' * 90)
  upgradable = 0
  for name, cur, latest, err, kind in rows:
    if kind == 'pinned':
      print(f'{name:<30} {cur or "-":<12} {"-":<12} {"-":<6} {PINNED_PKGS[name]}')
      continue
    if err or not latest:
      print(f'{name:<30} {cur or "-":<12} {"查不到":<12} {"-":<6} 可能不是 npm 公开包（{err or "无版本"}）')
      continue
    if kind == 'same':
      print(f'{name:<30} {cur or "-":<12} {latest:<12} {"-":<6} 已是最新')
      continue
    upgradable += 1
    advice = {
      'major': '大版本：先读 CHANGELOG，可能有破坏性变更',
      'minor': '小版本：功能增加，一般可升',
      'patch': '补丁：修 bug，风险最低',
    }.get(kind, '')
    print(f'{name:<30} {cur or "-":<12} {latest:<12} {kind:<6} {advice}')
  print()
  print(f'可升级 {upgradable} 个 / 共 {len(rows)} 个第三方包'
        f'（自研 {len(self_built)} 个已跳过）')
  print('判据：不是有更新就跟——先看更新内容，评估对我有没有用，再决定'
        '（mem_mvp9udd3_rs6zis）')
  return 0


# ------------------------------------------------------------ pluginsync

SNAPSHOT_DIR = ROOT / 'repos' / 'dafeiyu-lab' / '09-plugins'


def _read_pkg_version(p: Path) -> str | None:
  """读 package.json 的 version；缺文件 / 坏 JSON 都返回 None（不抛）。"""
  if not p.is_file():
    return None
  try:
    return json.loads(p.read_text(encoding='utf-8')).get('version')
  except Exception:  # noqa: BLE001 - 坏 JSON 当读不到
    return None


def _self_built_order() -> list[str]:
  """按 deploy.py 的书写顺序取自研清单。

  不用 `_self_built_names()`——它返回 set，顺序会丢；对账表要跟 SELF_BUILT
  的排列一致，才好对「这批里谁在哪」。
  """
  text = (ROOT / 'tools' / 'lab' / 'deploy.py').read_text(encoding='utf-8')
  m = re.search(r"SELF_BUILT\s*=\s*\[(.*?)\n\]", text, re.S)
  return re.findall(r"'([^']+)'", m.group(1)) if m else []


PLUGINSYNC_VERDICTS = {
  'same': '一致',
  'stale': '快照落后',
  'no-snapshot': '快照缺失',
  'no-src': '源码缺失',
  'both': '两边都缺',
}


def cmd_pluginsync(a: argparse.Namespace) -> int:
  """版本对账：自研插件源码 vs 发布仓库快照，只列差异不改。

  为什么只列不改（ev-1796275719371）：快照落后不等于该同步——发布要过
  `lab stage`（脱敏 + 安全扫描）和用户认可；自动拷过去等于绕过这两个闸门。
  孤儿快照（快照里有、SELF_BUILT 没有）也列出来，比如 dsh-papers-panel：
  源码目录已不在工作区，快照留着只是历史残留，删不删由人定。
  """
  snap_root = Path(a.snapshots) if a.snapshots else SNAPSHOT_DIR
  if not snap_root.is_dir():
    return _fail(2, f'找不到快照目录：{snap_root}')

  rows = []
  snap_seen: set[str] = set()
  for name in _self_built_order():
    base = name.split('/')[-1]
    snap_pkg = snap_root / base / 'package.json'
    src_ver = _read_pkg_version(ROOT / base / 'package.json')
    snap_ver = _read_pkg_version(snap_pkg)
    if snap_pkg.is_file():
      snap_seen.add(base)
    if src_ver is None and snap_ver is None:
      kind = 'both'
    elif src_ver is None:
      kind = 'no-src'
    elif snap_ver is None:
      kind = 'no-snapshot'
    elif src_ver == snap_ver:
      kind = 'same'
    else:
      kind = 'stale'
    rows.append({'name': name, 'src': src_ver, 'snap': snap_ver, 'kind': kind})

  orphans = []
  for d in sorted(snap_root.iterdir()):
    if d.is_dir() and d.name not in snap_seen:
      orphans.append({'name': d.name, 'snap': _read_pkg_version(d / 'package.json')})

  diff = [r for r in rows if r['kind'] != 'same']

  if a.json:
    print(json.dumps({'rows': rows, 'orphans': orphans}, ensure_ascii=False, indent=2))
    return 1 if (a.check and (diff or orphans)) else 0

  print(f'{"插件":<34} {"源码":<10} {"快照":<10} 判定')
  print('-' * 78)
  for r in rows:
    print(f'{r["name"]:<34} {r["src"] or "-":<10} {r["snap"] or "-":<10} '
          f'{PLUGINSYNC_VERDICTS[r["kind"]]}')
  if orphans:
    print()
    print('快照里有、但不在 SELF_BUILT（孤儿快照，不归 deploy 管）：')
    for o in orphans:
      print(f'  {o["name"]:<32} {o["snap"] or "-"}')
  print()
  counts: dict[str, int] = {}
  for r in rows:
    counts[r['kind']] = counts.get(r['kind'], 0) + 1
  summary = ' / '.join(f'{PLUGINSYNC_VERDICTS[k]} {counts[k]}'
                       for k in PLUGINSYNC_VERDICTS if counts.get(k))
  print(f'自研 {len(rows)} 个：{summary}'
        + (f'；孤儿快照 {len(orphans)} 个' if orphans else ''))
  print('只列差异不改：同步要走 lab stage（脱敏+安全扫描）和用户认可，'
        '自动拷过去等于绕过这两个闸门')
  if a.check and (diff or orphans):
    return 1
  return 0


# ------------------------------------------------------------ journal


def cmd_commit(a: argparse.Namespace) -> int:
  """提交 + 推送：一次绕开四个坑（中文 message 编码、token 落进 .git/config、
  非临时性失败也重试、推完不回读校验）。

  这四条都是 2026-10-30~11-02 真实踩过的，每写一次提交脚本就要重新填一遍坑。
  """
  import base64
  import subprocess
  import tempfile

  git = Path(r'D:/work\tools\git\cmd\git.exe')
  if not git.exists():
    print(f'[FAIL:能力缺失] 找不到便携版 git：{git}')
    return 2

  repo = Path(a.repo).expanduser().resolve() if a.repo else DEFAULT_REPO
  if not (repo / '.git').exists():
    print(f'[FAIL:用途错误] 不是 git 仓库：{repo}')
    return 2

  if a.msg_file:
    text = Path(a.msg_file).read_text(encoding='utf-8')
  elif a.message:
    text = a.message
  else:
    print('[FAIL:用途错误] 需要 -m/--message 或 --msg-file')
    return 2
  text = text.replace('\r\n', '\n').lstrip('\ufeff').strip()
  if not text:
    print('[FAIL:用途错误] message 是空的')
    return 2

  def run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run((str(git), '-C', str(repo), *args),
                       capture_output=True, text=True, encoding='utf-8')
    if check and r.returncode != 0:
      raise RuntimeError((r.stderr or r.stdout).strip()[:600])
    return r

  try:
    # ── 0. 提交前自检（2026-11-11 用户 m00291 校准）──────────
    # 原来 selfcheck 全靠「想起来才跑」；挂到 commit 前，让「机制抓疏漏」每次必跑。
    # 有漂移就中止；改机制的过程中必然漂移（需要先提交再 update-fingerprint），
    # 这时用 --skip-selfcheck 留一个明确的逃生门，而不是悄悄绕过。
    if not getattr(a, 'skip_selfcheck', False):
      labpy = Path(__file__).resolve()
      # 2026-11-19 修：这道闸原来是 fail-open 的——只从人读文本里正则抓「共 N 处漂移」，
      # 抓不到就把 drift 当 0 并打印「全绿」，sc.returncode 从不参与判断、也没有 timeout。
      # 后果：selfcheck 自己崩掉（改的正是 selfcheck.py 时最典型）输出的 traceback 里没有那句中文
      # → drift=0 → 照常提交；谁改一句汇总文案，这道闸也会静默失效。
      # 现在三种情况一律中止：抓不到数字 / 退出码非 0 / 120 秒未返回。
      try:
        sc = subprocess.run(
          (sys.executable, str(labpy), 'selfcheck'),
          capture_output=True, text=True, encoding='utf-8', errors='replace',
          cwd=str(labpy.parent.parent.parent), timeout=120)
      except subprocess.TimeoutExpired:
        print('[FAIL:自检超时] selfcheck 120 秒没返回，已中止提交。')
        print('  → 检查器自己卡住不等于代码没问题；查清再提交，或加 --skip-selfcheck 并写明原因')
        return 2
      out = (sc.stdout or '') + (sc.stderr or '')
      # 2026-11-19 第二版：第一版改成「抓不到『共 N 处漂移』就判失败」，
      # 结果正常通过时 selfcheck 打的是「机制与能力一致：…」和一堆「0 处不一致」，
      # 根本没有「共 N 处漂移」这句话 → 每次提交都被误判成「没跑起来」。
      # 判据改成先看退出码，再看两种成功标志，最后才怀疑输出格式变了。
      ok_flag = ('机制与能力一致' in out) or bool(re.search(r'\b0 处不一致', out))
      if sc.returncode != 0:
        mo = re.search(r'共\s*(\d+)\s*处漂移', out)
        if mo:
          print(f'[FAIL:自检未过] selfcheck 有 {mo.group(1)} 处漂移，已中止提交：')
          for ln in out.splitlines():
            if '处漂移' in ln and '0 处' not in ln:
              print('  ' + ln.strip())
        else:
          print(f'[FAIL:自检未过] selfcheck 退出码 {sc.returncode}（没打出漂移数，可能是自己崩了）：')
          for ln in out.splitlines()[-12:]:
            print('  ' + ln.rstrip())
        print('  → 先修漂移；确认要带漂移提交，加 --skip-selfcheck')
        return 2
      if not ok_flag:
        print('[FAIL:自检没跑起来] selfcheck 退出码 0，但输出里没有成功标志（「机制与能力一致」/「0 处不一致」）：')
        for ln in out.splitlines()[-12:]:
          print('  ' + ln.rstrip())
        print('  → 输出格式变了或检查提前退出；确认无误后加 --skip-selfcheck 并写明原因')
      print('[selfcheck] 全绿')

    # ── 0.6 动了知识资产，问一句「知识吸收走了吗」（2026-11-29 加）──────
    # 起因：一天内两次「任务做完了、知识吸收流程漏了」（selfcheck 第22组 / 漏报账本），
    # 而且都只跑了第①步就收尾。
    # 根因不是记性：入口有闸（lab pre 不跑写不了），出口没有闸——selfcheck/test
    # 都在出口拦得住，「这次该不该走知识吸收」却只是句口头话，靠我记。
    # 所以把它挪到出口：动了「会改变我以后怎么做」的文件，就必须回答一次。
    # 边界（诚实）：这道闸只能保证「不静默漏掉」，判断不了走得对不对——
    # 走过场照样能过。那一半只能靠我自己和用户的抽查。
    if getattr(a, 'absorb_done', False):
      # 2026-11-30 加：不再只打一行「已声明走过」。七步里第②步（三句话）
      # 是唯一没法自动查的一环——我经常只在心里过一遍，结果七步退化成
      # 「查一下 + 补一条路线」。所以出口这里把三问摆出来，每次都得看一遍。
      print('[知识吸收] 已声明走过。交付前确认这三句能当场说出来：')
      print('  ① 我现在用什么做这件事？')
      print('  ② 它比我强在哪？')
      print('  ③ 代价是什么？')
      print('  说不出来 = 只「知道有这回事」，不是吸收了。')
    if not getattr(a, 'absorb_done', False):
      _absorb_paths = ('tools/lab/', 'tools/asr/', 'tools/portable/',
                       'dsh-workflow-skill/', 'dsh-memory/', 'dsh-vision/')
      _abs_files = [str(p).replace('\\', '/') for p in (a.files or [])]
      _hit = [p for p in _abs_files if any(p.startswith(x) for x in _absorb_paths)]
      # 第二判据（2026-11-30 加，同日按实测把阈值从 3 改成 1）：
      # 量了最近 60 个提交，57 个删 0 个文件、1 个删 1 个、1 个删 96 个——
      # 阈值 2~5 永远不触发，等于这道闸有一半是空的。所以只要有删除就拦。
      # 批量删除/搬迁也要答一次。
      # 起因：整理工作区目录（移走 3 个 _archive、归档一份报告）时这道闸没拦——
      # 它只认 tools/lab/、dsh-memory/ 这几个目录，而那次动的是 tools/gh-login/_archive-20261102。
      # 清理、归档、搬迁必然让路径消失，它们不一定碰知识资产目录，但同样在改变「我以后怎么做事」。
      # 只把「曾经被 git 跟踪、现在磁盘上没了」的路径算删除——
      # 光看 exists() 会把测试 fixture 里的相对路径也当成删除（2026-11-30 实测 4 个测试红）。
      _cand = [p for p in _abs_files if not (Path(ROOT) / p).exists()]
      _missing = []
      if _cand:
        try:
          _g = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '--'] + _cand,
                              capture_output=True, text=True, timeout=30)
          _tracked = set((_g.stdout or '').split())
          _missing = [p for p in _cand if p in _tracked]
        except Exception:
          _missing = []
      _why = '这次改了知识资产'
      if not _hit and _missing:
        _hit = _missing
        _why = f'这次删了/搬走了 {len(_missing)} 个路径'
      if _hit:
        _reason = getattr(a, 'skip_absorb', None)
        if not _reason:
          print(f'[FAIL:流程未走] {_why}，但没说知识吸收流程走没走：')
          for h in _hit[:6]:
            print(f'  · {h}')
          print('  这是「会改变我以后怎么做」的文件（工具/路线库/规则/能力/整理归档）。')
          print('  走过 → 加 --absorb-done')
          print('  没走 → 加 --skip-absorb "<一句原因>"（会打印出来留痕）')
          return 2
        print(f'[知识吸收] 本次跳过，原因：{_reason}')
      else:
        print('[知识吸收] 本次没动知识资产、也没批量删除，不触发')

    # ── 0.5 改了 lab 工具就跑测试（2026-11-19 加）───────────────
    # 起因：给 tier_domains.py 加路线时，一次写成 6 元组、一次把元组插进字符串中间。
    # 两个错 py_compile 都照过，lab tier 只是「不渲染」或「r[0] 取到字符」，都不报错。
    # 真正能抓它们的是 tests/test_tier.py 的结构契约测试——但那次我没跑 lab test。
    # 挂在这里：只要暂存路径里有 tools/lab/ 的文件就必跑，不靠我记。
    # 边界（想清楚才不会被「看着像修好了」骗）：只认 --files 给的路径；
    # 不给 --files（走 --all 或全量）时这道闸不生效，那种提交靠 selfcheck 兜。
    if not getattr(a, 'skip_selftest', False):
      _files = [str(p).replace('\\', '/') for p in (a.files or [])]
      if any(p.startswith('tools/lab/') for p in _files):
        labpy2 = Path(__file__).resolve()
        tt = subprocess.run(
          (sys.executable, str(labpy2), 'test'),
          capture_output=True, text=True, encoding='utf-8', errors='replace',
          cwd=str(labpy2.parent.parent.parent))
        tout = (tt.stdout or '') + (tt.stderr or '')
        _passed = re.search(r'(\d+) passed', tout)
        _failed = re.search(r'(\d+) failed', tout)
        if tt.returncode != 0 or _failed:
          print('[FAIL:测试未过] lab test 没通过，已中止提交：')
          for ln in tout.splitlines()[-25:]:
            if ln.strip():
              print('  ' + ln.strip())
          print('  → 先修测试；确认要带失败提交，加 --skip-selftest')
          return 2
        print(f'[lab test] {_passed.group(1) if _passed else "?"} passed')

    # ── 1. 暂存 ──────────────────────────────────────────────
    if a.files:
      # 2026-11-30 修：先清空暂存区再按 --files 加。
      # 起因：一次 --files 提交被「未跟踪文件」拦下（return 2），但 git add 已经执行了，
      # 下次提交时那批文件还在暂存区，被顺手带进别的提交（bcfd2d1 把 tier_domains.py
      # 混进了 dsh-evolve 的提交）。判据：--files 的意思就是「只有这些」。
      run('reset', '--quiet', check=False)
      # 用 -A：路径既可以是文件也可以是目录，目录下的新增/修改/删除一并暂存。
      # 2026-11-13 修：原来用 `add --`，传目录时 git 报
      # `fatal: pathspec 'xxx' did not match any files`（未跟踪目录不在 index 里，
      # add 认不出来）；-A 会扫描工作区把该路径下的新文件也纳入。
      run('add', '-A', '--', *a.files)
    elif a.all:
      run('add', '-A')
    else:
      # 默认只暂存已跟踪文件的改动：不把没打算提交的新文件顺手带进去
      run('add', '-u')
    staged = [x for x in run('diff', '--cached', '--name-only').stdout.splitlines() if x.strip()]

    # 未跟踪文件也要数出来——**不管暂存区空不空**。
    # 2026-11-02 真事故：`lab stage` 拷了 20 个文件、`lab commit` 只提交了 2 个，
    # 因为默认 `git add -u` 不含新文件，而当时"暂存区不为空"所以跳过了检查，
    # 结果是 lab.py（引用了 ocr_run.py）推上去了、ocr_run.py 没推——远端断。
    # 判据：暂存区有东西不代表没漏东西。
    untracked = [
      ln[3:] for ln in run('status', '--porcelain').stdout.splitlines()
      if ln.startswith('?? ')
    ]

    ahead = run('rev-list', '--count', '@{u}..HEAD', check=False)
    unpushed = int(ahead.stdout.strip() or 0) if ahead.returncode == 0 else -1

    # 「暂存区为空就收工」是 ghctl 那次踩过的坑：commit 成功、push 失败后再跑，
    # 什么都不做，用户以为推上去了其实没有。所以这里要再问一句有没有别的活。
    if not staged:
      # 第二个同类坑（2026-11-02 复发）：默认只 `git add -u`（已跟踪文件），
      # 新写的文件会被 git 当成未跟踪，于是"暂存区为空"→ 报"无事可做"，
      # 用户以为提交了、远端其实没有。这里必须把未跟踪文件也数出来并说清楚。
      if untracked:
        print(f'[FAIL:用途错误] 暂存区为空，但有 {len(untracked)} 个未跟踪文件没提交：')
        for u in untracked[:8]:
          print(f'    {u}')
        if len(untracked) > 8:
          print(f'    …还有 {len(untracked) - 8} 个')
        print('  → 默认只提交已跟踪文件的改动；要带上它们用 `--all` 或 `--files <路径…>`')
        return 2
      if unpushed == 0:
        print('[OK] 没有改动、也没有未推送的提交，无事可做')
        return 0
      if unpushed > 0:
        print(f'[INFO] 没有新改动，但有 {unpushed} 个提交没推上去 → 只推送')
      else:
        print('[WARN] 没有改动，也判断不出有没有未推送（当前分支没有上游）；不猜，退出')
        return 1
    elif untracked:
      # 暂存区有东西、但还有未跟踪文件——默认模式下直接拦下（看着提交成功了，
      # 实际少了新写的文件）。但用户显式用 --files 列了要提交什么，就等于声明了
      # 意图，这时只警告不阻断（2026-11-11 用户 m00291 校准：误报比漏报更烦）。
      if a.files:
        # 显式列了要提交什么，但仍要把未跟踪文件摆到眼前——误报烦，漏报更烦。
        # 2026-11-11 用户 m00474 校准：降级为警告可以，但要保留「再看一眼」的阻力。
        print(f'[WARN] 还有 {len(untracked)} 个未跟踪文件没进本次提交：')
        for u in untracked[:20]:
          print(f'    {u}')
        if len(untracked) > 20:
          print(f'    …还有 {len(untracked) - 20} 个')
        if not a.dry and not a.allow_untracked:
          if sys.stdin.isatty():
            ans = input('  这些是未跟踪文件，确认按 --files 列表提交？(y/N) ').strip().lower()
            if ans not in ('y', 'yes'):
              print('  → 已取消。确认要提交请重跑并加 --allow-untracked')
              return 2
          else:
            print('  → 非交互环境：确认按这个列表提交，加 --allow-untracked 重跑')
            return 2
        print('  → 按 --files 显式列表继续')
      else:
        print(f'[FAIL:用途错误] 已暂存 {len(staged)} 个文件，但还有 {len(untracked)} 个未跟踪文件会漏掉：')
        for u in untracked[:8]:
          print(f'    {u}')
        if len(untracked) > 8:
          print(f'    …还有 {len(untracked) - 8} 个')
        print('  → 如果它们该进这次提交，用 `--all`；如果只提交其中几个，用 `--files <路径…>`')
        print('  → 如果它们本来就不该进（构建产物等），把它们加进 .gitignore')
        return 2

    if a.dry:
      print(f'[DRY] 仓库：{repo}')
      print(f'[DRY] 待暂存：{len(staged)} 个文件' + (f'，如 {staged[0]}' if staged else ''))
      print(f'[DRY] 首行：{text.splitlines()[0]}')
      return 0

    # ── 1.5 提交说明的排版自检（只提示，绝不阻断）────────────────
    # 为什么只提示不拦：lint 想解决的是「人读不下去」，如果拦下来，
    # 就会变成「为了过检查而改文档」，那就反了。2026-11-03 用户给的排版五律
    # （短句成行 / 小标题要短 / 每条一个事实 / 留白 / 能列表就不写段落）
    # 在这里只挑两种最硬的毛病：首行过长、段落过密。
    if not getattr(a, 'no_lint', False):
      lines = text.splitlines()
      warns: list[str] = []
      if lines and len(lines[0]) > 72:
        warns.append(f'首行 {len(lines[0])} 字，超过 72（git log 会被截断）')
      run_len = 0
      for ln in lines[1:]:
        if ln.strip():
          run_len += 1
          if run_len == 6:
            warns.append('有一段连续 6 行以上没留白，读起来会挤')
            break
        else:
          run_len = 0
      for i, ln in enumerate(lines, 1):
        if len(ln) > 120:
          warns.append(f'第 {i} 行 {len(ln)} 字，超过 120')
      if warns:
        print('[lint] 提交说明有几处读起来费劲（只提示，不阻断）：')
        for w in warns:
          print(f'   · {w}')
        print('   → 觉得无所谓就继续；下次不想看到加 --no-lint')

    # ── 2. 提交（message 走文件：Windows 命令行参数按 GBK 传，中文 -m 会落库变乱码）
    if staged:
      with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n',
                                       suffix='.txt', delete=False) as fh:
        fh.write(text + '\n')
        mfile = fh.name
      try:
        run('-c', 'i18n.commitEncoding=utf-8', 'commit', '-F', mfile)
      finally:
        Path(mfile).unlink(missing_ok=True)

      got = run('log', '-1', '--pretty=%B').stdout.strip()
      if got.splitlines()[0] != text.splitlines()[0]:
        print('[FAIL:执行失败] 提交说明回读不一致（编码可能出问题）')
        print('  想要：' + text.splitlines()[0])
        print('  实际：' + got.splitlines()[0])
        return 1
      print('[OK] commit ' + run('log', '-1', '--oneline').stdout.strip())
      # 提醒挂在 commit 上而不是 push 上：本地仓库（D:/work）没有 remote，
      # push 本来就会失败，但「这次提交没记日志」跟推没推成功无关。2026-11-07 实测踩到。
      _review_remind(repo)
      _sync_remind(staged, getattr(a, 'subject', None))

    if not staged:
      # 只推送旧提交（没有新 commit）：也要提醒一次——旧提交可能也没记
      _review_remind(repo)

    # 2026-11-11 用户 m00291 校准：没配 remote 时不再以 push 失败收场——
    # 先把提交打成 bundle（本地快照，防丢），再说清「没配远端、没推」。
    # bundle 是快照不是同步，所以每次走到「没推」这条路上都重打一次。
    has_remote = bool(run('remote').stdout.strip())
    if a.no_push or not has_remote:
      why = '--no-push' if a.no_push else '没有配置 remote'
      head = run('rev-parse', '--short', 'HEAD').stdout.strip()
      branch = run('rev-parse', '--abbrev-ref', 'HEAD').stdout.strip() or 'HEAD'
      bdir = Path(repo) / 'backup' / 'git'
      bout = bdir / f'{head}.bundle'
      try:
        bdir.mkdir(parents=True, exist_ok=True)
        bout.unlink(missing_ok=True)
        run('bundle', 'create', str(bout), branch)
        # 2026-12-13：bundle 是全量快照（约 120 MB/份，比 2026-11-23 时的 80 MB 大），保留最近 2 份够防丢；
        # 保留 3 份 = 363 MB/次堆叠，2 份 = 242 MB 上限（每次 commit 多一份 121 MB，防丢价值递减）。
        try:
          olds = sorted(bdir.glob('*.bundle'), key=lambda p: p.stat().st_mtime, reverse=True)[2:]
          for o in olds:
            o.unlink(missing_ok=True)
          if olds:
            print(f'[bundle] 清掉 {len(olds)} 份旧快照（保留最近 2 份）')
        except OSError:
          pass
        print(f'[OK] {why}，跳过推送；已 bundle 备份 {bout}（{bout.stat().st_size:,} B）')
      except RuntimeError as exc:
        print(f'[WARN] {why}，跳过推送；但 bundle 备份失败：{exc}')
      return 0

    # ── 3. 推送（只对临时性失败重试）─────────────────────────
    token_file = Path.home() / '.dsh' / 'github-token.txt'
    if not token_file.exists():
      print(f'[FAIL:权限被拒] 没有 token 文件：{token_file}')
      print('  你可能要做什么：跑一次 tools/gh-login/github_device_login.py 授权')
      return 2
    token = token_file.read_text(encoding='utf-8').strip()
    hdr = 'AUTHORIZATION: basic ' + base64.b64encode(f'x-access-token:{token}'.encode()).decode()

    TRANSIENT = ('connection reset', 'connection refused', 'timed out', 'recv failure',
                 'failed to connect', 'could not connect', 'network is unreachable',
                 'remote end hung up', 'early eof', 'http 408', 'http 429',
                 'http 500', 'http 502', 'http 503', 'http 504')
    last = ''
    # 第一次真用就发现 2/4/8 秒不够：网络抖动恢复常要半分钟（实测三次共 14 秒
    # 全挂，隔一分钟再手动推就成功了）。所以退到 2/5/10/20，总共约 37 秒。
    backoff = (2, 5, 10, 20)
    for attempt, wait in enumerate(backoff, 1):
      r = run('-c', f'http.extraheader={hdr}', '-c', 'http.version=HTTP/1.1',
              'push', 'origin', 'HEAD', check=False)
      out = (r.stdout + r.stderr).replace(hdr, '<auth>').strip()
      if r.returncode == 0:
        print('[OK] push 成功')
        if out:
          print('  ' + out.splitlines()[-1])
        return 0
      last = out[:400]
      if not any(p in out.lower() for p in TRANSIENT):
        print('[FAIL:执行失败] 非临时性失败，不重试（认证 / 非快进 / refspec 问题）')
        print('  ' + last)
        return 1
      print(f'[WARN] 第 {attempt} 次推送失败（临时性），退避 {wait}s')
      time.sleep(wait)
    print('[FAIL:执行失败] 连续四次都是临时性失败，放弃')
    print('  ' + last)
    print('  你可能要做什么：过一两分钟再跑一次；如果是长期连不上，检查网络或代理')
    return 1

  except RuntimeError as exc:
    print(f'[FAIL:执行失败] {exc}')
    return 1


def cmd_reconcile(a: argparse.Namespace) -> int:
  """记录对账：把决策日志、账本、git log 摆在一起，只报「需要一句解释」的地方。

  实现在同目录的 reconcile.py——它要单独跑（`py tools/lab/reconcile.py`），
  这里只做转调，好处是 `lab --help` 里能看见它，不用另外记一条路径。
  """
  script = Path(__file__).with_name('reconcile.py')
  if not script.exists():
    print(f'[FAIL:能力缺失] 找不到 {script}')
    return 2

  argv = [sys.executable, str(script)]
  if getattr(a, 'log', ''):
    argv += ['--log', a.log]
  if getattr(a, 'days', 0):
    argv += ['--days', str(a.days)]
  if getattr(a, 'md', ''):
    argv += ['--md', a.md]
  if getattr(a, 'selftest', False):
    argv.append('--selftest')

  import subprocess

  return subprocess.call(argv)


def cmd_journal(a: argparse.Namespace) -> int:
  """看最近的动作记录，并标出「有 start 没 done」的未完成项。"""
  if not JOURNAL.exists():
    print('还没有 journal（等你第一次跑 lab stage 就会生成）')
    return 0
  rows = []
  for line in JOURNAL.read_text(encoding='utf-8').splitlines():
    line = line.strip()
    if not line:
      continue
    try:
      rows.append(json.loads(line))
    except json.JSONDecodeError:
      continue

  # 判断未完成：一个 start 之后没有同类的 done 或 aborted
  open_actions: dict[str, dict] = {}
  for row in rows:
    action = str(row.get('action', ''))
    if action.endswith('.start'):
      open_actions[action[: -len('.start')]] = row
    elif action.endswith(('.done', '.aborted')):
      open_actions.pop(action[: action.rfind('.')], None)

  show = rows[-a.limit :] if a.limit > 0 else rows
  print(f'journal: {JOURNAL}  共 {len(rows)} 条，显示最近 {len(show)} 条')
  for row in show:
    detail = ''
    for key in ('files', 'reason', 'path_hits', 'scrubbed'):
      if key in row:
        value = row[key]
        detail = f'  {key}={len(value) if isinstance(value, list) else value}'
        break
    print(f'  {row.get("at", "?")}  {row.get("action", "?"):16}{detail}')

  if open_actions:
    print('\n[未完成] 这些动作留下了 start 却没有 done：')
    for name, row in open_actions.items():
      print(f'  {row.get("at", "?")}  {name}  （上次可能中途崩了，核对现场再重跑）')
    return 1
  print('\n[AUDIT] 没有未完成的动作')
  return 0


# ----------------------------------------------------------- observe


OBSERVE_LOG = ROOT / '自进化' / 'observe.jsonl'
OBSERVE_MODE = ROOT / '自进化' / 'observe-mode.json'
SKILL_PATHS = (
  ROOT / 'dsh-workflow-skill' / 'skills' / 'workflow' / 'SKILL.md',
  Path.home() / '.dsh' / 'memory' / 'memories.json',
)

# 升级 / 降级门槛。抄 dsh-superagent 的 observe 档，但把「什么时候能升 auto」
# 写成数字而不是感觉——没有这两条，observe 会变成永久只读的摆设。
PROMOTE_AFTER = 3
DEMOTE_ON_MISRUN = 1


def _policy_stamp() -> str:
  """规则版本标记：SKILL.md 和记忆库的哈希前缀。

  为什么记这个：三个月后回头看一条「would accept」，如果不知道它当时依据的是
  哪版规则，这条记录就只是一句话。规则变了而记录不变，等于没记。
  """
  import hashlib

  digest = hashlib.sha256()
  parts = []
  for path in SKILL_PATHS:
    if path.is_file():
      digest.update(path.read_bytes())
      parts.append(path.name)
    else:
      digest.update(b'missing:' + str(path).encode())
      parts.append(f'{path.name}:missing')
  return '+'.join(parts) + '@' + digest.hexdigest()[:8]


def _read_jsonl(path: Path) -> list[dict]:
  rows = []
  if not path.is_file():
    return rows
  for line in path.read_text(encoding='utf-8').splitlines():
    line = line.strip()
    if line:
      try:
        rows.append(json.loads(line))
      except json.JSONDecodeError:
        continue
  return rows


def _load_modes() -> dict:
  if OBSERVE_MODE.is_file():
    try:
      return json.loads(OBSERVE_MODE.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
      pass
  return {}


def _save_modes(modes: dict) -> None:
  OBSERVE_MODE.parent.mkdir(parents=True, exist_ok=True)
  OBSERVE_MODE.write_text(json.dumps(modes, ensure_ascii=False, indent=2), encoding='utf-8', newline='\n')


def cmd_observe(a: argparse.Namespace) -> int:
  action = a.action
  modes = _load_modes()
  rows = _read_jsonl(OBSERVE_LOG)

  if action == 'list':
    pending = [r for r in rows if r.get('status', 'pending') == 'pending']
    if a.kind:
      pending = [r for r in pending if r.get('kind') == a.kind]
    if not pending:
      print('没有待处理的 observe 条目')
    else:
      print(f'待处理 {len(pending)} 条：')
      for r in pending:
        print(f'  {r.get("id")}  [{r.get("kind")}]  {r.get("what")}')
        print(f'    理由: {r.get("why")}')
        if r.get('estimate'):
          print(f'    预估: {r.get("estimate")}')
        print(f'    规则版本: {r.get("policy")}')
    print('\n当前档位：')
    if modes:
      for kind, mode in sorted(modes.items()):
        print(f'  {kind:20} {mode.get("mode")}  (认可 {mode.get("approved", 0)} / 误执行 {mode.get("misruns", 0)})')
    else:
      print('  （全部默认 observe —— 只记录，不执行）')
    return 0

  if action == 'add':
    if not (a.kind and a.what and a.why):
      return _fail(1, 'add 需要 --kind --what --why')
    mode = modes.get(a.kind, {}).get('mode', 'observe')
    if mode == 'auto':
      print(f'[note] {a.kind} 已是 auto，这条记下来也会照做；仍留档以便回溯')
    base = f"{time.strftime('%m%d-%H%M%S')}-{a.kind[:12]}"
    rid = base
    taken = {r.get('id') for r in rows}
    suffix = 2
    while rid in taken:  # 同一秒记两条同类会撞 id，加序号而不是覆盖
      rid = f'{base}-{suffix}'
      suffix += 1
    row = {
      'at': time.strftime('%Y-%m-%d %H:%M:%S'),
      'id': rid,
      'kind': a.kind,
      'what': a.what,
      'why': a.why,
      'estimate': a.estimate or '',
      'policy': _policy_stamp(),
      'status': 'pending',
    }
    OBSERVE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with OBSERVE_LOG.open('a', encoding='utf-8', newline='\n') as handle:
      handle.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(f'[记录] {rid}  [{a.kind}] {a.what}')
    print(f'  规则版本: {row["policy"]}')
    return 0

  if action == 'ack':
    if not a.id:
      return _fail(1, 'ack 需要 --id')
    hit = None
    for r in rows:
      if r.get('id') == a.id and r.get('status', 'pending') == 'pending':
        r['status'] = 'approved'
        r['acked_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        hit = r
        break
    if not hit:
      return _fail(2, f'找不到待处理条目 {a.id}')
    OBSERVE_LOG.write_text(
      '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8', newline='\n'
    )
    kind = hit.get('kind')
    entry = modes.setdefault(kind, {'mode': 'observe', 'approved': 0, 'misruns': 0})
    entry['approved'] = int(entry.get('approved', 0)) + 1
    _save_modes(modes)
    print(f'[认可] {a.id}  {kind} 累计认可 {entry["approved"]}')
    if entry['approved'] >= PROMOTE_AFTER and entry.get('mode') == 'observe':
      print(f'  达到门槛（连续 {PROMOTE_AFTER} 条），可以 lab observe promote --kind {kind}')
    return 0

  if action == 'promote':
    if not a.kind:
      return _fail(1, 'promote 需要 --kind')
    entry = modes.setdefault(a.kind, {'mode': 'observe', 'approved': 0, 'misruns': 0})
    if entry.get('approved', 0) < PROMOTE_AFTER:
      return _fail(1, f'{a.kind} 只被认可 {entry.get("approved", 0)} 次，门槛是 {PROMOTE_AFTER}')
    if entry.get('misruns', 0) >= DEMOTE_ON_MISRUN:
      return _fail(1, f'{a.kind} 有过误执行，先把误执行次数清零再说（先查清那次为什么错）')
    entry['mode'] = 'auto'
    entry['promoted_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    entry['promoted_at_policy'] = _policy_stamp()
    _save_modes(modes)
    print(f'[升级] {a.kind} → auto（依据：连续 {entry["approved"]} 条被认可、零误执行）')
    return 0

  if action == 'demote':
    if not a.kind:
      return _fail(1, 'demote 需要 --kind')
    entry = modes.setdefault(a.kind, {'mode': 'observe', 'approved': 0, 'misruns': 0})
    entry['mode'] = 'observe'
    entry['misruns'] = int(entry.get('misruns', 0)) + 1
    entry['demoted_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    entry['demote_reason'] = a.reason or ''
    _save_modes(modes)
    print(f'[降级] {a.kind} → observe（误执行 {entry["misruns"]} 次）')
    if a.reason:
      print(f'  原因: {a.reason}')
    return 0

  if action == 'stamp':
    print(_policy_stamp())
    return 0

  return _fail(1, f'未知动作: {action}')


# ---------------------------------------------------------------- correction

# 起因：吸收社区插件 `dsh-run2skill` 的核心思路——「把对话里的纠正变成可复用的东西」。
# 我的记忆库存的是结论（对的是什么），缺的正是「我原来错在哪」。
# 没有"原来的想法"，纠正就退化成一条新规矩，看不出自己犯的是哪一类毛病。


def cmd_correction(a: argparse.Namespace) -> int:
  """纠正日志：用户纠正我时，记下原话 / 我原来的想法 / 改成了什么。"""
  if a.action == 'add':
    if not a.said:
      return _fail(1, '--said 必填（用户当时说了什么）')
    rec = {
      'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
      'date': time.strftime('%Y-%m-%d'),
      'said': a.said.strip(),
      'was': (a.was or '').strip(),
      'now': (a.now or '').strip(),
      'tags': a.tags or [],
    }
    CORRECTIONS.parent.mkdir(parents=True, exist_ok=True)
    with CORRECTIONS.open('a', encoding='utf-8', newline='\n') as fh:
      fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
      fh.flush()
      import os as _os

      _os.fsync(fh.fileno())
    # 写后回读，确认真的能解析（"写了"≠"写对了"）
    try:
      last = CORRECTIONS.read_text(encoding='utf-8').strip().splitlines()[-1]
      json.loads(last)
    except Exception as exc:  # noqa: BLE001
      return _fail(2, f'追加后回读失败：{exc}')
    print(f'[OK] 已记一条纠正 -> {CORRECTIONS}')
    print(f'     原话：{rec["said"][:60]}')
    if rec['was']:
      print(f'     原来：{rec["was"][:60]}')
    if rec['now']:
      print(f'     改成：{rec["now"][:60]}')
    return 0

  if not CORRECTIONS.exists():
    print('（还没有纠正记录）')
    return 0
  rows = [json.loads(x) for x in CORRECTIONS.read_text(encoding='utf-8').splitlines() if x.strip()]

  if a.action == 'list':
    tail = rows[-a.limit:]
    print(f'共 {len(rows)} 条，最近 {len(tail)} 条：\n')
    for r in tail:
      tags = ' '.join(f'#{t}' for t in r.get('tags') or [])
      print(f'{r["ts"]}  {tags}')
      print(f'  原话：{r["said"][:80]}')
      if r.get('was'):
        print(f'  原来：{r["was"][:70]}')
      if r.get('now'):
        print(f'  改成：{r["now"][:70]}')
      print()
    return 0

  if a.action == 'stats':
    from collections import Counter

    c = Counter(t for r in rows for t in (r.get('tags') or ['(无标签)']))
    print(f'共 {len(rows)} 条纠正，按标签：\n')
    for k, n in c.most_common():
      print(f'  {k:16} {n:3}')
    return 0

  return _fail(1, f'未知动作：{a.action}')


# ---------------------------------------------------------------- config

# 起因：社区插件 dsh-config-manager（65,391 行）专门做「备份/恢复/迁移 DSH 配置」，
# 而我一直在手工 Copy-Item。不装它（1,686 文件 / 25 MB / 要重启），吸收三条思路自己做：
#   ① 白名单式备份  ② secrets 永不进备份但记下排除了哪几个  ③ 每次生成 manifest（sha256）

CONFIG_BACKUP = Path(__file__).with_name('config_backup.py')


def cmd_config(a: argparse.Namespace) -> int:
  """转调 config_backup.py（DSH 配置备份，不含 secrets）。"""
  if not CONFIG_BACKUP.exists():
    return _fail(2, f'找不到 config_backup.py：{CONFIG_BACKUP}')
  argv = [sys.executable, str(CONFIG_BACKUP)]
  if a.action == 'list':
    argv.append('--list')
  elif a.action == 'dry' or a.dry:
    argv.append('--dry')
  elif a.action == 'verify':
    # 验证最近一份
    root = ROOT / '备份'
    dirs = sorted(root.glob('config-*'), reverse=True)
    if not dirs:
      return _fail(2, '还没有任何 config 备份')
    return subprocess.call([
      sys.executable, str(Path(__file__).with_name('_verify_backup.py')), str(dirs[0])
    ])
  return subprocess.call(argv)


# ---------------------------------------------------------------- ocr


OCR_PY = ROOT / 'tools' / 'ocr-venv312' / 'Scripts' / 'python.exe'
OCR_RUN = ROOT / 'tools' / 'lab' / 'ocr_run.py'
SEE_RUN = ROOT / 'tools' / 'lab' / 'see_run.py'
def cmd_ocr(a: argparse.Namespace) -> int:
  """图片转文字。转发给 ocr-venv312，因为 rapidocr 只装在那儿。"""
  if not OCR_PY.exists():
    return _fail(2, f'找不到 OCR 解释器：{OCR_PY}（重新建 venv 并装 rapidocr_onnxruntime）')
  if not OCR_RUN.exists():
    return _fail(2, f'找不到 ocr_run.py：{OCR_RUN}')

  from pathlib import Path as _P

  img = _P(a.image)
  if not img.exists():
    return _fail(2, f'图片不存在：{img}')

  cmd = [str(OCR_PY), str(OCR_RUN), str(img), '--min-score', str(a.min_score)]
  try:
    proc = subprocess.run(cmd, capture_output=True, timeout=a.timeout, check=False)  # noqa: S603
  except subprocess.TimeoutExpired:
    return _fail(3, f'OCR 超时（{a.timeout}s）：{img}')

  out = proc.stdout.decode('utf-8', errors='replace').strip()
  if not out:
    err = proc.stderr.decode('utf-8', errors='replace').strip()[-400:]
    return _fail(4, f'OCR 没有输出（exit={proc.returncode}）{chr(10)}{err}')

  try:
    data = json.loads(out)
  except json.JSONDecodeError:
    return _fail(4, f'OCR 输出不是 JSON：{out[:200]}')

  if not data.get('ok'):
    return _fail(4, f'OCR 失败：{data.get("error")}')

  lines = data.get('lines', [])
  if a.json:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0

  if not lines:
    print(f'[OK] {img.name}：没有识别到文字（{data.get("elapsed")}s）')
    return 0

  if a.layout:
    for ln in lines:
      x = int(min(p[0] for p in ln['box']))
      y = int(min(p[1] for p in ln['box']))
      print(f'({x:4d},{y:4d}) {ln["score"]:.2f}  {ln["text"]}')
  else:
    for ln in lines:
      print(ln['text'])

  print(f'[OK] {len(lines)} 行，{data.get("elapsed")}s', file=sys.stderr)
  return 0


def cmd_see(a: argparse.Namespace) -> int:
  """图片证据结构化（modlens 输出契约的本地实现）：OCR → 行/段落/阅读顺序 JSON。"""
  if not OCR_PY.exists():
    return _fail(2, f'找不到 OCR 解释器：{OCR_PY}（重新建 venv 并装 rapidocr_onnxruntime）')
  if not SEE_RUN.exists():
    return _fail(2, f'找不到 see_run.py：{SEE_RUN}')

  from pathlib import Path as _P

  img = _P(a.image)
  if not img.exists():
    return _fail(2, f'图片不存在：{img}')

  cmd = [str(OCR_PY), str(SEE_RUN), str(img), '--min-score', str(a.min_score)]
  try:
    proc = subprocess.run(cmd, capture_output=True, timeout=a.timeout, check=False)  # noqa: S603
  except subprocess.TimeoutExpired:
    return _fail(3, f'see 超时（{a.timeout}s）：{img}')

  out = proc.stdout.decode('utf-8', errors='replace').strip()
  if not out:
    err = proc.stderr.decode('utf-8', errors='replace').strip()[-400:]
    return _fail(4, f'see 没有输出（exit={proc.returncode}）{chr(10)}{err}')

  try:
    data = json.loads(out)
  except json.JSONDecodeError:
    return _fail(4, f'see 输出不是 JSON：{out[:200]}')

  if not data.get('ok'):
    return _fail(4, f'see 失败：{data.get("error")}')

  if a.json:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0

  for p in data.get('paragraphs', []):
    print(f'[{p["p"]}] {p["text"]}')
  warns = data.get('warnings') or []
  if warns:
    print('[注意] ' + '；'.join(warns), file=sys.stderr)
  print(f'[OK] {data.get("count")} 块 / {len(data.get("paragraphs", []))} 段，'
        f'阅读顺序={data.get("reading_order")}，{data.get("elapsed")}s', file=sys.stderr)
  return 0


# ---------------------------------------------------------------- cli


CORE_SUBS = set(['add', 'asar', 'asr', 'browser', 'cdp', 'claims', 'commit', 'correction', 'deploy', 'desktop', 'dl', 'fact', 'find', 'list', 'log', 'memory-backup', 'memory', 'npmchart', 'now', 'ocr', 'see', 'onboard', 'outdated', 'pre', 'quoteaudit', 'recall', 'review', 'rework', 'selfcheck', 'sessions', 'since', 'test', 'tier', 'trash', 'wrap'])


def _print_help(parser, core_only=True):
  """分档帮助：默认只列常用子命令，`lab --all` 才全列。"""
  group = parser._subparsers._group_actions[0]
  subs = group.choices
  help_map = {a.dest: (a.help or '') for a in getattr(group, '_choices_actions', [])}
  core = sorted(k for k in subs if k in CORE_SUBS)
  ext = sorted(k for k in subs if k not in CORE_SUBS)
  print('用法: lab <子命令> [参数]     看某个子命令的细节：lab <子命令> --help')
  print()
  print('常用 %d 个：' % len(core))
  for k in core:
    print('  ' + k.ljust(16) + ' ' + help_map.get(k, '')[:64])
  if not core_only:
    print()
    print('其余 %d 个（能力都在，只是用得少）：' % len(ext))
    for k in ext:
      print('  ' + k.ljust(16) + ' ' + help_map.get(k, '')[:64])
  else:
    print()
    print('还有 %d 个用得少的子命令，看全部：lab --all' % len(ext))



def build_parser() -> argparse.ArgumentParser:
  parser = argparse.ArgumentParser(prog='lab', description='工作区小工具（一次性的收成子命令）')
  sub = parser.add_subparsers(dest='cmd', required=True)

  lg = sub.add_parser('log', help='决策日志追加 / 查看')
  lg.add_argument('--mark', help='时间锚点，同时用于幂等判断')
  lg.add_argument('--title', help='条目标题')
  lg.add_argument('--body-file', dest='body_file', help='正文 markdown 文件')
  lg.add_argument('--stdin', action='store_true', help='从标准输入读正文')
  lg.add_argument('--dry', action='store_true', help='只打印不写入')
  lg.add_argument('--tail', type=int, default=0, help='只列出最后 N 段的首行')
  lg.set_defaults(func=cmd_log)

  st = sub.add_parser('stage', help='按清单把产出拷进发布仓库（脱敏 + 安全扫描）')
  st.add_argument('--plan', help='发布清单，默认 tools/lab/release-plan.txt')
  st.add_argument('--repo', help='目标仓库目录（**必填**，发布目标是 fatfish-lab，不是工作区根）')
  st.add_argument('--dry', action='store_true', help='只打印不拷贝')
  st.add_argument('--skip-scan', dest='skip_scan', action='store_true', help='跳过安全扫描')
  st.add_argument('--no-auto', dest='no_auto', action='store_true',
                  help='不自动补 tools/lab 下新增的脚本（默认会自动补）')
  st.set_defaults(func=cmd_stage)

  cm = sub.add_parser('commit', help='提交 + 推送（中文安全 / token 不进 config / 只重试临时性失败 / 回读校验）')
  cm.add_argument('-m', '--message', help='提交说明；多行用 --msg-file 更稳')
  cm.add_argument('--msg-file', dest='msg_file', help='从 UTF-8 文件读提交说明')
  cm.add_argument('--repo', help='仓库目录，默认工作区根 D:/work')
  cm.add_argument('--files', nargs='*', help='只暂存这些路径')
  cm.add_argument('--all', action='store_true', help='暂存全部改动（含未跟踪的新文件）')
  cm.add_argument('--no-push', dest='no_push', action='store_true', help='只提交不推送')
  cm.add_argument('--no-lint', dest='no_lint', action='store_true', help='跳过 message 排版检查（默认只提示不阻断）')
  cm.add_argument('--dry', action='store_true', help='只打印要做什么，不动仓库')
  cm.add_argument('--skip-selfcheck', dest='skip_selfcheck', action='store_true',
                  help='跳过提交前的 selfcheck 漂移检查（默认有漂移就中止）')
  cm.add_argument('--skip-selftest', dest='skip_selftest', action='store_true',
                  help='跳过「改了 tools/lab/ 就跑 lab test」这道闸（默认跑，测试红就中止）')
  cm.add_argument('--allow-untracked', dest='allow_untracked', action='store_true',
                  help='显式 --files 且仓库里还有未跟踪文件时，跳过二次确认（非交互环境必须加）')
  cm.add_argument('--subject', help='这次改动的「主语」（一句话），给了就在提交后真跑 lab sync 查七面，不给只提醒不查')
  cm.add_argument('--absorb-done', dest='absorb_done', action='store_true',
                  help='声明这次已经走过知识吸收流程（动了知识资产时必答）')
  cm.add_argument('--skip-absorb', dest='skip_absorb', default=None, metavar='REASON',
                  help='声明这次不走知识吸收，写一句原因（会打印出来留痕）')
  cm.set_defaults(func=cmd_commit)

  jr = sub.add_parser('journal', help='看动作记录，标出「有 start 没 done」的未完成项')
  jr.add_argument('--limit', type=int, default=20, help='显示最近 N 条，默认 20；0 = 全部')
  jr.set_defaults(func=cmd_journal)

  rc = sub.add_parser('reconcile', help='记录对账：日志 / 账本 / git 摆在一起，只报差异不判错')
  rc.add_argument('--log', default='', help='换一份日志来对')
  rc.add_argument('--days', type=int, default=0, help='只看最近 N 天')
  rc.add_argument('--md', default='', help='另存为 markdown')
  rc.add_argument('--selftest', action='store_true', help='先证明检查抓得到，再相信它报的 OK')
  rc.set_defaults(func=cmd_reconcile)

  ob = sub.add_parser('observe', help='观察档：只记录「我会做什么」，不做；攒够认可才升 auto')
  ob.add_argument('action', choices=['list', 'add', 'ack', 'promote', 'demote', 'stamp'])
  ob.add_argument('--kind', help='任务类别，如 cleanup / refactor / doc / optimize')
  ob.add_argument('--what', help='打算做什么（一句话）')
  ob.add_argument('--why', help='为什么该做（判据）')
  ob.add_argument('--estimate', help='预估成本，如「20 分钟」「3 次调用」')
  ob.add_argument('--id', help='条目 id（ack 用）')
  ob.add_argument('--reason', help='降级原因（demote 用）')
  ob.set_defaults(func=cmd_observe)

  ar = sub.add_parser('asar', help='读 app.asar（不解包）')
  ar.add_argument('action', choices=['list', 'desc', 'read'])
  ar.add_argument('keyword', nargs='?', help='list/desc 的关键字过滤；read 的包内路径')
  ar.add_argument('--max', type=int, default=1200, help='read 最多输出多少字符，0 表示全部')
  ar.set_defaults(func=cmd_asar)


  fd = sub.add_parser('find', help='四层同时搜一个名字（工作区/repos/隐藏目录/DSH profile）——'
                                  '只有四层全空才允许说「不存在」')
  fd.add_argument('name', help='要找的名字片段（子串，不区分大小写，正反斜杠都行）')
  fd.add_argument('--limit', type=int, default=8, help='每层最多列多少条，默认 8')
  fd.add_argument('--quiet', action='store_true', help='只返回退出码，不打印（脚本用）')
  fd.set_defaults(func=cmd_find)

  ci = sub.add_parser('ci', help='查某个 commit 的 CI 状态')
  ci.add_argument('sha', nargs='?', default='HEAD', help='commit sha，默认 HEAD')
  ci.add_argument('--wait', type=int, default=0, help='先等 N 秒让 CI 起来')
  ci.add_argument('--repo', help='owner/name，默认读 ghctl 的默认仓库')
  ci.set_defaults(func=cmd_ci)

  pl = sub.add_parser('plugins', help='列出 profile 里已装插件的版本 / 客户端 bundle / 描述')
  pl.add_argument('--profile', help='profile 目录，默认 ~/.dsh/profiles/desktop')
  pl.set_defaults(func=cmd_plugins)

  od = sub.add_parser('outdated',
                      help='列第三方插件的当前版本 vs npm 最新版（只报不升）')
  od.add_argument('--profile', help='profile 目录，默认 ~/.dsh/profiles/desktop')
  od.add_argument('--json', action='store_true', help='输出 JSON')
  od.set_defaults(func=cmd_outdated)

  ps = sub.add_parser('pluginsync',
                      help='版本对账：自研插件源码 vs 发布仓库快照（只列差异不改）')
  ps.add_argument('--snapshots', help='快照根目录，默认 repos/dafeiyu-lab/09-plugins')
  ps.add_argument('--json', action='store_true', help='输出 JSON')
  ps.add_argument('--check', action='store_true',
                  help='有差异时退出码 1（给 wrap / CI 用）')
  ps.set_defaults(func=cmd_pluginsync)

  oc = sub.add_parser('ocr', help='图片转文字（RapidOCR，本地离线，跑在 ocr-venv312 里）')
  oc.add_argument('image', help='图片路径（png/jpg/webp/bmp/tiff）')
  oc.add_argument('--json', action='store_true', help='输出完整 JSON（含每行坐标与置信度）')
  oc.add_argument('--layout', action='store_true', help='按坐标输出，保留版面位置')
  oc.add_argument('--min-score', dest='min_score', type=float, default=0.3, help='置信度下限，默认 0.3')
  oc.add_argument('--timeout', type=int, default=180, help='超时秒数，默认 180')
  oc.set_defaults(func=cmd_ocr)

  sw = sub.add_parser('see', help='图片证据结构化：OCR → 行/段落/阅读顺序/双栏 JSON（本地，无需 key）')
  sw.add_argument('image', help='图片路径（png/jpg/webp/bmp/tiff）')
  sw.add_argument('--json', action='store_true', help='输出完整 JSON（含坐标/置信度/段落）')
  sw.add_argument('--min-score', dest='min_score', type=float, default=0.3, help='置信度下限，默认 0.3')
  sw.add_argument('--timeout', type=int, default=180, help='超时秒数，默认 180')
  sw.set_defaults(func=cmd_see)

  cr = sub.add_parser('correction', help='纠正日志：记下用户原话 / 我原来的想法 / 改成了什么')
  cr.add_argument('action', choices=['add', 'list', 'stats'], help='add 记一条 / list 看最近 / stats 按标签统计')
  cr.add_argument('--said', help='用户当时的原话（add 用）')
  cr.add_argument('--was', help='我原来的想法（add 用）')
  cr.add_argument('--now', help='改成什么了（add 用）')
  cr.add_argument('--tags', nargs='*', help='标签，如 编码 乱码 并发')
  cr.add_argument('--limit', type=int, default=5, help='list 显示最近几条，默认 5')
  cr.set_defaults(func=cmd_correction)

  cf = sub.add_parser('config', help='DSH 配置备份（白名单 / 不含 secrets / 带 manifest）')
  cf.add_argument('action', nargs='?', default='backup', choices=['backup', 'list', 'dry', 'verify'],
                  help='backup 备份（默认）/ list 看已有 / dry 只看会备份什么 / verify 验最近一份')
  cf.add_argument('--dry', action='store_true', help='等价于 action=dry')
  cf.set_defaults(func=cmd_config)

  cl = sub.add_parser('claims', help='完成声明的证据对账：我说的「做完了」，日志/提交/文件能不能接住')
  cl.add_argument('--date', help='YYYY-MM-DD（默认今天）')
  cl.add_argument('--file', help='直接查某个 md 文件')
  cl.add_argument('--all', action='store_true', help='全部日期汇总')
  cl.add_argument('--chat', action='store_true',
                  help='扫会话记录里我的回复（形式完成真正发生的地方）')
  cl.add_argument('--days', type=int, default=7, help='--chat 时看最近几天，默认 7')
  cl.add_argument('--json', action='store_true', help='JSON 输出')
  cl.add_argument('--selftest', action='store_true',
                  help='用人工标注回归判据本身（改 claims.py 后必跑）')
  cl.set_defaults(func=cmd_claims)

  fa = sub.add_parser('fact', help='事实核对：把我话里的数字/路径/版本号/行号逐个验证')
  fa.add_argument('text', nargs='*', help='要检查的文本（不给就走 stdin）')
  fa.add_argument('--file', help='从文件读文本')
  fa.set_defaults(func=cmd_fact)

  si = sub.add_parser('since', help='算「从某天到今天」过了多久（说时长前先跑它，别手算）')
  si.add_argument('date', nargs='?', help='2026-10-20 / 10-20 / 2026/10/20（不给就报用法）')
  si.set_defaults(func=cmd_since)

  nw = sub.add_parser('now', help='报当前本地时间；--since 算「距某时刻多久」（说任何时间词前先跑）')
  nw.add_argument('--since', help='参照时刻，如 2026-11-09T13:52（算「距它多久」）')
  nw.set_defaults(func=cmd_now)

  bal = sub.add_parser('balance', help='DeepSeek 余额 + 今日花费估算（抄自 dsh-balance-tracker）')
  bal.add_argument('--json', action='store_true', help='输出 JSON')
  bal.set_defaults(func=cmd_balance)

  sn = sub.add_parser('snapshot', help='文件快照：改文件前存一份，改坏了能退（抄自 dsh-local-devkit）')
  sn_sub = sn.add_subparsers(dest='snap_cmd', required=True)
  sn_now = sn_sub.add_parser('now', help='给某个文件拍快照')
  sn_now.add_argument('path')
  sn_list = sn_sub.add_parser('list', help='列出快照（按时间倒序）')
  sn_list.add_argument('--path', help='只看这个路径')
  sn_list.add_argument('--limit', type=int, default=20)
  sn_restore = sn_sub.add_parser('restore', help='恢复到某条快照（恢复前会再拍一次，可逆）')
  sn_restore.add_argument('id')
  sn_undo = sn_sub.add_parser('undo', help='回退这条路径的上一次（可连续调用 v3→v2→v1）')
  sn_undo.add_argument('path')
  sn.set_defaults(func=cmd_snapshot)

  ec = sub.add_parser('encoding', help='判编码 / 解码 / 修乱码（抄自 dsh-encoding）')
  ec.add_argument('rest', nargs=argparse.REMAINDER, help='detect/read/fix 及其参数，原样透传')
  ec.set_defaults(func=cmd_encoding)

  ss = sub.add_parser('sessions', help='会话管理：列清单 / 读原文 / 搜索（治「找不到以前的对话」）')
  ss.add_argument('keywords', nargs='*', help='搜索关键词（不给且无 --list/--show 时默认列清单）')
  ss.add_argument('--list', action='store_true', help='列出所有会话')
  ss.add_argument('--show', metavar='ID', help='打印某个会话的原文')
  ss.add_argument('--context', type=int, metavar='TURN',
                  help='配合 --show：重建 turn=N 那一刻的完整上下文（消息 + 工具调用与结果）')
  ss.add_argument('--before', type=int, default=1, help='配合 --context：往前多带几轮用户消息，默认 1')
  ss.add_argument('--head', action='store_true', help='配合 --show，从头而不是从尾')
  ss.add_argument('--all', action='store_true', help='搜索时也匹配我的回复')
  ss.add_argument('--days', type=float, default=0, help='只看最近 N 天')
  ss.add_argument('--limit', type=int, default=20)
  ss.add_argument('--stats', action='store_true', help='索引状态')
  ss.set_defaults(func=cmd_sessions)

  sc = sub.add_parser('selfcheck', help='机制随能力漂移：文档里的子命令/路径/计数跟磁盘对不对得上')
  sc.add_argument('--json', action='store_true')
  sc.add_argument('--only', type=int, help='只跑第 N 组（1 起）')
  sc.add_argument('--update-fingerprint', action='store_true',
                  help='审完 §0.1 之后记下新基准（第 13 组用）')
  sc.set_defaults(func=cmd_selfcheck)

  tl = sub.add_parser('tools', help='工具使用率：我有的工具里哪些一次都没调用过（治「装了不用」）')
  tl.add_argument('--top', type=int, default=0, help='只显示前 N 个（0=全部）')
  tl.add_argument('--never', action='store_true', help='只显示零使用清单')
  tl.set_defaults(func=cmd_tools)

  li = sub.add_parser('lint', help='文档排版检查：小标题过长 / 一行多事实 / 长段落 / 超长行（只提示不阻断）')
  li.add_argument('path', nargs='*', help='要检查的 md 文件（可多个；不给则查 SKILL.md 和决策日志）')
  li.add_argument('--max-title', type=int, default=8, help='小标题最多几个字，默认 8')
  li.add_argument('--max-line', type=int, default=120, help='单行最多几个字，默认 120')
  li.add_argument('--max-para', type=int, default=10, help='连续几行非空算一段，默认 10')
  li.add_argument('--max-facts', type=int, default=3, help='一行几个「；/、」算多事实，默认 3')
  li.add_argument('--strict', action='store_true', help='有问题就返回 1（默认只提示，返回 0）')
  li.set_defaults(func=cmd_lint)

  assets_p = sub.add_parser('assets', help='能力痕迹盘点：工作区每个目录/文件是什么、有没有说明、被谁引用')
  assets_p.add_argument('--json', action='store_true', help='输出 JSON')
  assets_p.add_argument('--top', type=int, default=0, help='只看最大的 N 个')
  assets_p.add_argument('--name', default=None, help='只看名字含该串的')
  assets_p.add_argument('--budget', type=float, default=4.0, help='每个目录算大小的秒数上限（默认 4）')
  assets_p.add_argument('--junk', action='store_true', help='只列「小件且无任何记录」的（清理候选）')
  assets_p.set_defaults(func=cmd_assets)

  sk = sub.add_parser('skill', help='能力熟练度：真熟 / 用得费劲 / 还没用上（只分两层，不分时间跨度）')
  sk.add_argument('--json', action='store_true', help='输出 JSON')
  sk.set_defaults(func=cmd_skill)

  tr = sub.add_parser('tier', help='开工前报数：这活有多少、配什么档、手边有什么能用的')
  tr.add_argument('task', nargs='?', default='', help='任务描述（一句话）；--audit / --inventory 时可不给')
  tr.add_argument('--no-assets', action='store_true', help='跳过资产扫描（快 1 秒，但没推荐）')
  tr.add_argument('--inventory', action='store_true', help='打印「不构成路线的资产」清单')
  tr.add_argument('--full', action='store_true', help='路线每条都展开（默认每域前 3 条，其余只列标题）')
  tr.add_argument('--audit', action='store_true', help='路线清单体检：重复/死路径/空壳/代号/该休整的域')
  tr.add_argument('--json', action='store_true', help='输出 JSON')
  tr.add_argument('--used', default='', metavar='域/代号', help='事后回写：这次实际选了哪条路线（只追加一行到 tier-picks.jsonl）')
  tr.add_argument('--note', default='', metavar='一句心得', help='配合 --used：这条路让我意外的地方（只在意外时写）')
  tr.add_argument('--check', default='', metavar='判据', help='配合 --used：这次改动完成后怎么判断它成了（写成数字或命令）')
  # 经验链回写（2026-11-13）：lab.py 与 tier.py 是两层 argparse，这边不声明
  # 就 unrecognized——补声明 + cmd_tier 透传。上次只改了 tier.py 忘了这里，实测才暴露。
  tr.add_argument('--chain', choices=['record', 'deviate'],
                  help='经验链：record=验证过的组装回写进库（必带证据）；deviate=链被更好组装打穿，记一票')
  for _ck in ('name', 'tags', 'how', 'crit', 'tier', 'commit', 'file', 'reason'):
    tr.add_argument(f'--chain-{_ck}', dest=f'chain_{_ck}', default='',
                    help=f'经验链参数 {_ck}（详见 lab tier --help 的 --chain 说明）')
  tr.set_defaults(func=cmd_tier)

  pr = sub.add_parser('pre', help='开工前三合一：记忆 + 档位/路线 + 机制一致性（一条命令，<8 秒）')
  pr.add_argument('task', nargs='?', default='', help='任务描述（一句话，照抄用户原话最好）')
  pr.set_defaults(func=cmd_pre)

  co = sub.add_parser('cost', help='这一步花了多少钱：从 bili.log 读 acp-usage，按小时聚合（只算 input）')
  co.add_argument('--hours', type=float, default=24, help='看最近几小时，默认 24')
  co.add_argument('--recent', type=int, default=0, help='只看最近 N 次请求')
  co.add_argument('--session', nargs='?', const='', default=None,
                  help='只看某个会话（不带值 = 日志里最新的会话），回答「这一轮花了多少」')
  co.add_argument('--official', action='store_true',
                  help='从官方用量页抓真数（需要 Edge 开 9222 并已登录）')
  co.add_argument('--no-reload', dest='no_reload', action='store_true',
                  help='--official 时不刷新页面，直接读当前 DOM（快，但可能是旧值）')
  co.add_argument('--port', type=int, default=9222, help='CDP 端口，默认 9222')
  co.add_argument('--tab', type=int, default=None, help='用第几个 page 标签（默认自动找用量页）')
  co.add_argument('--json', action='store_true', help='输出 JSON')
  co.set_defaults(func=cmd_cost)

  er = sub.add_parser('errors', help='报错原文按工具聚合：只列原文和频次，不给建议动作')
  er.add_argument('--days', type=int, default=7, help='最近几天，默认 7')
  er.add_argument('--tool', default=None, help='只看某个工具的报错原文')
  er.add_argument('--top', type=int, default=20, help='每个工具列前几条，默认 20')
  er.add_argument('--json', action='store_true', help='输出 JSON')
  er.set_defaults(func=cmd_errors)

  st = sub.add_parser('steps', help='时间轴能不能拼起来：assistant 消息有多少带 turn/step')
  st.add_argument('--days', type=float, default=7.0, help='最近几天，默认 7')
  st.add_argument('--verify', action='store_true', help='额外统计带 rc= 的验证记录')
  st.add_argument('--json', action='store_true', help='输出 JSON')
  st.set_defaults(func=cmd_steps)

  sa = sub.add_parser('session-age', help='会话年龄：这个对话一共承载了多少内容、相当于多少个新对话')
  sa.add_argument('--days', type=float, default=30.0, help='最近几天，默认 30')
  sa.set_defaults(func=cmd_session_age)

  rw = sub.add_parser('rework', help='返工审计：从会话原文捞「用户否定我上一句」的时刻，看我在哪儿被纠正')
  rw.set_defaults(func=cmd_rework)

  ac = sub.add_parser('acheck', help='A 层痕迹：从会话原文反查「条款治的错」有没有发生过（第9条钟点 / 第8条引用）')
  ac.add_argument('--days', type=float, default=1.0, help='最近几天，默认 1')
  ac.add_argument('--json', action='store_true', help='输出 JSON')
  ac.set_defaults(func=cmd_acheck)

  rc = sub.add_parser('recall', help='开工第一步：按任务自动提词并检索记忆库（0 命中退出码 1）')
  rc.add_argument('task', nargs='*', help='任务原话（建议整句贴）')
  rc.add_argument('--terms', nargs='+', help='手动指定检索词，跳过自动提词')
  rc.add_argument('--top', type=int, default=8, help='最多显示几条（默认 8）')
  rc.add_argument('--min', type=float, default=1.0, help='最低分（默认 1.0）')
  rc.add_argument('--json', action='store_true')
  rc.add_argument('--audit', action='store_true', help='看最近有没有在用（读 .recall.log）')
  rc.add_argument('--days', type=int, default=7, help='--audit 的时间窗口')
  rc.add_argument('--use', metavar='ID', help='记一笔「这条记忆真的改变了我的动作」（配合 --note）')
  rc.add_argument('--note', default='', help='--use 的说明：改了什么动作')
  rc.set_defaults(func=cmd_recall)

  nt = sub.add_parser('nettest', help='下载前先量吞吐：给几个 URL，各下 8MB 测速，报最快的那个')
  nt.add_argument('urls', nargs='+', help='一个或多个下载地址')
  nt.set_defaults(func=cmd_nettest)

  dl = sub.add_parser('dl', help='下载的唯一入口：选源 → 测速 → 判断要不要继续 → 下并校验（一步做完三步）')
  dl.add_argument('urls', nargs='+', help='一个或多个下载地址（多个 = 多源赛跑）')
  dl.add_argument('-o', '--output', help='存到哪；不给就取 URL 最后一段')
  dl.add_argument('--max-minutes', type=float, default=3.0,
                  help='预估耗时上限（分钟），超了就 exit 3 停下问，默认 3（用户 2026-12-13 定：3 分钟合理、5 分钟极限）')
  dl.add_argument('--probe-only', action='store_true', help='只测速和预估，不下载')
  dl.add_argument('--no-resume', action='store_true', help='不续传（默认 -C - 续传）')
  dl.set_defaults(func=cmd_dl)

  rv = sub.add_parser('review', help='复盘：完成声明证据率 + 被否定次数，写回复盘状态（P5 的触发点）')
  rv.set_defaults(func=cmd_review)

  cd = sub.add_parser('cdp', help='通过 CDP 操作已经开着的浏览器（点元素/执行 JS/导航/截图）')
  cd.add_argument('action', choices=['tabs', 'eval', 'click', 'goto', 'shot'])
  cd.add_argument('arg', nargs='?', help='eval 的 JS / click 的选择器 / goto 的 URL / shot 的路径')
  cd.add_argument('--tab', type=int, default=0, help='第几个 page 标签，默认 0')
  cd.add_argument('--port', type=int, default=9222, help='CDP 端口，默认 9222')
  cd.add_argument('--file', help='eval 从文件读 JS')
  cd.add_argument('--json', action='store_true', help='输出 JSON')
  cd.add_argument('--wait-ms', type=int, default=0, help='click 之后等多久（毫秒）')
  cd.add_argument('--wait', type=float, default=15.0, help='goto 等 readyState 的上限秒数')
  cd.add_argument('--await-promise', action='store_true', help='eval 时等 Promise 解析')
  cd.set_defaults(func=cmd_cdp)

  br = sub.add_parser('browser', help='本机浏览器统一入口：启动/实例/取正文/等元素/填表/点击')
  br.add_argument('bargs', nargs=argparse.REMAINDER,
                  help='透传给 browser.py 的参数，如 open github / text / wait "#x"')
  br.set_defaults(func=cmd_browser)

  dy = sub.add_parser('douyin', help='抖音视频：真浏览器取直链/下载（一条命令）')
  dy.add_argument('target', help='抖音链接 / 视频ID / 含链接的分享文本')
  dy.add_argument('--out', help='下载到指定文件（不给就只打印直链）')
  dy.add_argument('--json', action='store_true', help='JSON 输出')
  dy.add_argument('--no-browser', action='store_true', help='不自动启动浏览器实例')
  dy.add_argument('--timeout', type=float, default=30.0, help='等 <video> 出现的上限秒数（默认 30）')
  dy.set_defaults(func=cmd_douyin)

  gd = sub.add_parser('gopeed', help='Gopeed 下载服务：起停/建任务/列任务（REST API 封装）')
  gd.add_argument('action', choices=['start', 'stop', 'status', 'dl', 'tasks', 'clean'])
  gd.add_argument('args', nargs='*', help='dl 时第一个是 url；--name 名 可跟随')
  gd.set_defaults(func=cmd_gopeed)

  sc = sub.add_parser('sculta', help='AI 原生 3D 建模引擎 Sculta（纯 Rust 无头，eval/render/export/spec，参数透传）')
  sc.add_argument('rest', nargs=argparse.REMAINDER, help='sculta 子命令与参数原样透传：eval / render / inspect / spec / --version ...')
  sc.set_defaults(func=cmd_sculta)

  at = sub.add_parser('attach', help='附件引用体检：删附件前必跑（扫会话 attachmentId vs objects 文件）')
  at.add_argument('action', nargs='?', default='check', choices=['check', 'missing', 'orphans'])
  at.add_argument('--days', type=int, default=7, help='orphans 时只看超过 N 天的（默认 7）')
  at.set_defaults(func=cmd_attach)

  dk = sub.add_parser('desktop', help='桌面输入：鼠标移动/点击、发按键（Win32，默认 dry-run，要 --yes）')
  dk.add_argument('action', choices=['pos', 'move', 'click', 'key'])
  dk.add_argument('x', nargs='?')
  dk.add_argument('y', nargs='?')
  dk.add_argument('combo', nargs='?')
  dk.add_argument('--button', default='left', choices=['left', 'right', 'middle'])
  dk.add_argument('--double', action='store_true', help='双击')
  dk.add_argument('--yes', action='store_true', help='真执行（默认只打印要做什么）')
  dk.set_defaults(func=cmd_desktop)

  vt = sub.add_parser('vet', help='装插件前扫一遍代码：它要联网/读写什么/执不执行命令')
  vt.add_argument('path', help='插件目录')
  vt.add_argument('--json', action='store_true', help='输出 JSON')
  vt.add_argument('--max', type=int, default=4, help='每条规则最多展示几处（默认 4）')
  vt.add_argument('--all', action='store_true', help='连开发目录（test/iterate/scripts）一起扫')
  vt.set_defaults(func=cmd_vet)

  lp = sub.add_parser('lsp', help='用语言服务器查定义/引用/符号（治「只能靠 grep 摸黑」）')
  lp.add_argument('action', choices=['def', 'refs', 'hover', 'symbols'], help='def=跳定义 refs=找引用 hover=类型 symbols=文件符号')
  lp.add_argument('file', help='源码文件')
  lp.add_argument('line', nargs='?', type=int, help='行号（1 开始）')
  lp.add_argument('col', nargs='?', type=int, help='列号（1 开始）')
  lp.add_argument('--root', help='项目根（默认文件所在目录）')
  lp.add_argument('--server', help='自定义语言服务器启动命令')
  lp.add_argument('--timeout', type=float, default=30.0, help='单次请求超时秒数（默认 30）')
  lp.set_defaults(func=cmd_lsp)

  dp = sub.add_parser('deploy', help='改完自研插件，同步到 profile 并验证（软链的自动跳过）')
  dp.add_argument('names', nargs='*', help='插件名，如 dsh-evolve 或 @local/dsh-evolve')
  dp.add_argument('--all', action='store_true', help='全部自研插件')
  dp.add_argument('--check', action='store_true', help='只比，不同步')
  dp.set_defaults(func=cmd_deploy)

  bl = sub.add_parser('blender', help='用 Blender 的 Python API 建模/渲染/导出 GLB（headless）')
  bl.add_argument('rest', nargs=argparse.REMAINDER, help='子命令与参数原样透传：check / demo / run <脚本.py> [-- 参数]')
  bl.set_defaults(func=cmd_blender)

  tk = sub.add_parser('tasks', help='计划任务体检：状态 / 上次结果 / 下次时间 / 电池空闲网络条件')
  tk.add_argument('--json', action='store_true', help='输出 JSON')
  tk.set_defaults(func=cmd_tasks)

  un = sub.add_parser('unattended', help='无人值守跑 headless 任务（只关审批，沙箱仍是 workspace-write）')
  un.add_argument('task', nargs='?', help='任务文本（与 --task-file 二选一）')
  un.add_argument('--task-file', help='从文件读任务文本')
  un.add_argument('--timeout', type=int, default=600, help='硬超时秒数（默认 600）')
  un.add_argument('--name', help='运行名（决定目录名）')
  un.add_argument('--out', default=str(ROOT / '自进化' / 'unattended'), help='输出根目录')
  un.add_argument('--cwd', default=str(ROOT), help='headless 的工作目录（决定沙箱可写范围）')
  un.add_argument('--dry', action='store_true', help='只打印将执行的命令')
  un.add_argument('--list', action='store_true', help='列出历史运行')
  un.add_argument('--show', metavar='RUN_ID', help='看某一次运行')
  un.add_argument('--last', action='store_true', help='看最近一次运行')
  un.set_defaults(func=cmd_unattended)

  tp = sub.add_parser('test', help='跑 lab 自己的测试（tools/lab/tests/）')
  tp.add_argument('-v', '--verbose', action='store_true', help='pytest -v')
  tp.add_argument('-k', help='pytest -k 过滤')
  tp.set_defaults(func=cmd_test)

  hp = sub.add_parser('health', help='候选路线库体检（假域/空命中/高频低权）')
  hp.add_argument('--force', action='store_true', help='不看闸门，强制跑（默认按事件累积：+10 次 tier 或 +100 行调用日志）')
  hp.add_argument('--json', action='store_true', help='输出 JSON 而不是写报告')
  hp.set_defaults(func=cmd_health)

  op = sub.add_parser('onboard', help='自研插件闭环检查：在路线库/有描述/用过（自动判，不用手动标记）')
  op.add_argument('--no-calls', action='store_true', help='跳过会话日志的调用统计（快，但「用过」列会变成 n/a）')
  op.add_argument('--only', metavar='NAME', help='只看名字里含这个子串的插件')
  op.set_defaults(func=cmd_onboard)

  wp = sub.add_parser('wrap', help='收尾一条龙：九项检查（选路回写/同步七面/索引新鲜/临时文件/未提交/决策日志/纠正记录/想做清单/引用审计）')
  wp.add_argument('subject', help='这次任务的名字（名词短语，会传给 lab sync）')
  wp.set_defaults(func=cmd_wrap)

  tr2 = sub.add_parser('trash', help='删除的唯一入口：默认进回收站，--forever 才永久删（删完回回收站里核对）')
  tr2.add_argument('paths', nargs='+', help='要删的文件或目录')
  tr2.add_argument('--forever', action='store_true', help='永久删除（必须明说；默认只进回收站）')
  tr2.add_argument('--dry', action='store_true', help='只报告会删什么、多大，什么都不动')
  tr2.set_defaults(func=cmd_trash)

  np2 = sub.add_parser('npmchart', help='npm 包下载量折线图：每日 + 累计双图，输出自包含 HTML（无外部依赖）')
  np2.add_argument('packages', nargs='*', help='包名列表（默认三个自研插件）')
  np2.add_argument('--days', type=int, default=30, help='看最近多少天（默认 30）')
  np2.add_argument('--out', default=None, help='输出 HTML 路径（默认 自进化/npm-downloads.html）')
  np2.set_defaults(func=cmd_npmchart)

  ar = sub.add_parser('asr', help='本地语音转文字（sherpa-onnx + SenseVoice-Small，离线免费）')
  ar.add_argument('audio', help='音频或视频文件（非 wav 会自动用 ffmpeg 转 16k mono）')
  ar.add_argument('--json', action='store_true', help='输出 JSON（含时长/耗时/RTF）')
  ar.add_argument('--threads', type=int, default=4, help='解码线程数（默认 4）')
  ar.set_defaults(func=cmd_asr)

  mb = sub.add_parser('memory-backup', help='核心记忆离线备份：拷到 E 盘并逐字节校验（纯本地，绝不联网）')
  mb.add_argument('--to', default=str(ROOT / '备份' / 'memory-offline'), help='备份目录（默认 E:\\DS公作区\\备份\\memory-offline）')
  mb.add_argument('--dry', action='store_true', help='只报告差异，不写文件')
  mb.add_argument('--list', action='store_true', help='只看备份目录现状，不备份')
  mb.set_defaults(func=cmd_memory_backup)

  qa = sub.add_parser('quoteaudit', help='审计记忆里「用户原话」的引用：逐条回原始消息核对，找不到原文就报（防编造用户的话）')
  qa.add_argument('--days', type=float, default=60, help='只看最近 N 天的会话（默认 60；0 = 全部）')
  qa.add_argument('--limit', type=int, default=40, help='最多列几条')
  qa.set_defaults(func=cmd_quoteaudit)
  asn = sub.add_parser('asset-snapshot', help='资产快照：数每一类资产的文件数/体积，跟上次比 + 跟文档声称的数量比（掉太多报红）')
  asn.add_argument('--update', action='store_true', help='更新快照（确认这次的数量是对的才用）')
  asn.add_argument('--json', action='store_true', help='机器可读输出')
  asn.set_defaults(func=cmd_asset_snapshot)

  import img as _img
  _img.register(sub)
  import memcheck as _mc
  _mc.register(sub)
  import sync as _sync
  _sync.register(sub)
  import route as _route
  _route.register(sub)
  import capsnap as _capsnap
  _capsnap.register(sub)
  import fetch as _fetch
  _fetch.register(sub)

  return parser


# ------------------------------------------------------------- test

def cmd_test(a: argparse.Namespace) -> int:
  r"""跑 lab 自己的测试（tools/lab/tests/）。

  除了 tools/lab/tests/，还纳入两个独立自检工具自带的测试
  tools/media_text/test_media2text.py、tools/stale_claims/test_stale_claims.py 与 tools/lang_check/test_lang_check.py
  （2026-12-16 补漏：它们原先是纯独立脚本测试，lab test 收不到）。

  为什么不用 sys.executable：DSH runtime python 里没装 pytest，
  而 `进阶-20261029\.venv` 那个有。找不到就退回 sys.executable 并明确告警。
  """
  tests = Path(__file__).resolve().parent / 'tests'
  if not tests.is_dir():
    return _fail(2, f'测试目录不存在: {tests}')

  pyexe = ROOT / '进阶-20261029' / '.venv' / 'Scripts' / 'python.exe'
  if not pyexe.exists():
    pyexe = Path(sys.executable)
    print(f'[WARN] 没找到 venv python，退回 {pyexe}（可能没装 pytest）')

  # --basetemp 指到 tools/lab/.pytest-tmp：否则 pytest 会在 cwd（= 工作区根）
  # 建 `pytest-of-<user>/` 垃圾目录（2026-11-07 实测 38 个文件落在根目录）。
  basetemp = Path(__file__).resolve().parent / '.pytest-tmp'
  extra_tests = [
      ROOT / 'tools' / 'media_text' / 'test_media2text.py',
      ROOT / 'tools' / 'stale_claims' / 'test_stale_claims.py',
      ROOT / 'tools' / 'lang_check' / 'test_lang_check.py',
  ]
  targets = [str(tests)] + [str(p) for p in extra_tests if p.exists()]
  cmd = [str(pyexe), '-m', 'pytest', *targets, '-q', '--basetemp', str(basetemp)]
  if a.verbose:
    cmd.append('-v')
  if a.k:
    cmd.extend(['-k', a.k])
  print('$ ' + ' '.join(cmd))
  r = subprocess.run(cmd, cwd=str(ROOT), text=True, encoding='utf-8', errors='replace')
  return 0 if r.returncode == 0 else 1


def _wrap_rec_within(rec, cut_ms):
  """wrap 的「近 1 天」检查只看记录自己的 time，不看会话文件 mtime。

  2026-12-17：会话文件只要今天被碰过（mtime 新），里面几周前的旧回复也会被扫进来——
  「授权归因」连续几天报同 3 条 12-13/12-14 的旧消息就是这原因。记录 time 是 epoch ms。
  """
  t = rec.get('time')
  return isinstance(t, (int, float)) and t >= cut_ms


def cmd_wrap(a: argparse.Namespace) -> int:
  r"""收尾一条龙：七项过一遍，报「还差哪几步」。

  治的病（2026-11-25）：收尾第 4 步「补路线库」连续漏两次（DSH 桌面端更新那次、
  SKILL.md 瘦身那次），两次都是用户提醒才补。靠记性修不了——「收尾」在我脑子里
  等于「汇报完了」而不是「清单过完了」。改成命令：它报红，就不能说「做完了」。

  十项：①选路回写 ②同步七面 ③索引新鲜 ④临时文件 ⑤未提交 ⑥决策日志 ⑦纠正记录 ⑧想做清单
        ⑨引用审计（只读 quote-dirty 标记；2026-11-29 加，治「摘掉每轮跑之后变成靠我记得」）
        ⑩完成声明对证据（调 claims.py；2026-12-01 加，知识吸收第⑦步的闸）
        ⑪短期记忆标记（horizon=short 的完成了有没有改回 long；2026-12-01 加）
  退出码：有 FAIL → 1；只有 WARN → 0。
  """
  import contextlib
  import io as _io

  subject = a.subject
  rows = []  # (level, name, detail, fix)
  today = datetime.now().strftime('%Y-%m-%d')

  # ① 选路回写：今天有没有 `lab tier --used` 记录
  sel = ROOT / '架构文档' / '路线库配套' / '选路记录.jsonl'
  last_at = last_used = last_task = last_check = ''
  if sel.is_file():
    for line in reversed(sel.read_text(encoding='utf-8', errors='replace').splitlines()):
      line = line.strip()
      if not line:
        continue
      try:
        rec = json.loads(line)
      except json.JSONDecodeError:
        continue
      # 只认 pick 记录：`lab sync --acknowledge` 会写 event=skip 的行，它没有 used 字段
      if rec.get('event') != 'pick':
        continue
      last_at = str(rec.get('at', ''))
      last_used = str(rec.get('used', ''))
      last_task = str(rec.get('task', ''))
      last_check = str(rec.get('check', '') or '')
      break
  if last_at.startswith(today):
    rows.append(('OK', '选路回写', '今天有记录：{0} / {1}'.format(last_used, last_task), ''))
    # 判据（2026-12-01 加）：选路时写没写「怎么判断它成了」。
    # 起因：SDD 那条视频——AI 看不全几万行代码，所以要先写做小得多的
    # 抽象（判据），顺序定死。我原来只有事后验证（lab claims），开工
    # 这一步是空的。这里不拦提交，只报「最新一条选路没带判据」。
    if not last_check:
      rows.append(('WARN', '选路判据',
                   '最新一条选路没写「怎么判断它成了」：{0}'.format(last_used),
                   'lab tier "<任务>" --used "<域/代号>" --check "<数字或命令>"'))
  else:
    rows.append(('FAIL', '选路回写',
                 '今天没有 lab tier --used 记录（最后一条 {0}）'.format(last_at or '无'),
                 'lab tier --used "<域>" <代号> --check "<判据>" --note "<这次学到什么>"'))

  # ②③ 同步七面 + 索引新鲜（走 sync 模块，抓 stdout）
  try:
    import sync as _sync
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
      rc_sync = _sync.run('config', subject, check=True)
    lines = [l for l in buf.getvalue().strip().splitlines() if l.strip()]
    tail = lines[-1] if lines else '（sync 无输出）'
    if rc_sync == 0:
      rows.append(('OK', '同步七面', tail, ''))
    else:
      # 2026-11-26 补，2026-11-29 改成直击痛点：sync 的记忆面判据是**子串匹配**，
      # 而记忆正文只有零散名词。所以 subject 写成「收尾」「自己做点想做的事」这类泛词，
      # 必然一条都搜不到 —— 那不是「记忆没写」，是「搜的词不对」。
      # 2026-11-29 实测：同一件事用「自己做点想做的事」FAIL，换成
      # 「记忆引用断链 + selfcheck 第21组」立刻 OK。所以提示必须说清「写具体做了什么」。
      hint = ('lab sync --type config --subject "<这次具体做了什么>"（名词短语，如 '
              '"记忆引用断链|selfcheck"）')
      hint += '\n' + '         注意：写「收尾」「做点想做的事」这类泛词，sync 按子串搜记忆必然 0 命中——'
      hint += '那不是记忆没写，是查找词不对。换成这次实际改了什么再试。'
      rows.append(('FAIL', '同步七面', tail, hint))

    buf2 = _io.StringIO()
    with contextlib.redirect_stdout(buf2):
      rc_fresh = _sync.fresh_report()
    if rc_fresh == 0:
      rows.append(('OK', '索引新鲜', '索引都是最新的', ''))
    else:
      # 2026-11-29 修：原来只说「按上面 STALE 行里的怎么修」，但上面根本没打出来——
      # 提示指向一个不存在的东西，等于没提示。改成把 sync 的 fix 行一起抓出来。
      _lines = buf2.getvalue().splitlines()
      stale, fixes = [], []
      for _i, _l in enumerate(_lines):
        if _l.startswith('[STALE]') or _l.startswith('[MISS]'):
          stale.append(_l.strip())
          if _i + 1 < len(_lines) and '怎么修：' in _lines[_i + 1]:
            fixes.append(_lines[_i + 1].split('怎么修：', 1)[1].strip())
      rows.append(('FAIL', '索引新鲜', '；'.join(stale) or '有索引过期',
                   '；'.join(fixes) if fixes else '跑 lab sync --fresh 看具体哪一行过期'))
  except Exception as e:  # noqa: BLE001  收尾检查本身不能把任务搞挂
    rows.append(('WARN', '同步七面', 'sync 模块调用异常：{0}'.format(e),
                 'lab sync --type config --subject "{0}"'.format(subject)))

  # ④ 临时文件：.tmp 今天新增的 —— **从 WARN 升级成 FAIL**（2026-11-30 用户 m10857 授权）
  # 升级理由：2026-11-30 一天里我跑了五次 wrap，每次都看到「.tmp 今天新增 3 个」的 WARN，
  # 五次都没清，直到晚上 `.tmp` 涨到几十个。WARN 的意思是「你知道就行」，
  # 但在实际行为上它等于「没人管」——我会忽略 WARN，不会忽略 FAIL。
  # 白名单只放「被别的 lab 子命令读」的文件（判据：删了下次没得比）：
  #   tier-baseline.json —— lab test 的基线，`lab.py:2031` 附近 TMP_TOOL_ARTIFACTS 同款
  TMP_TOOL_ARTIFACTS = {'tier-baseline.json'}
  tmp = ROOT / '.tmp'
  if tmp.is_dir():
    now = time.time()
    fresh = []
    for p in tmp.iterdir():
      try:
        if p.is_file() and (now - p.stat().st_mtime) < 86400:
          if p.name in TMP_TOOL_ARTIFACTS:
            continue
          fresh.append(p.name)
      except OSError:
        continue
    if fresh:
      rows.append(('FAIL', '临时文件', '.tmp 今天新增 {0} 个：{1}{2}'.format(
        len(fresh), ', '.join(sorted(fresh)[:4]), ' …' if len(fresh) > 4 else ''),
        '确认没用了就进回收站：lab trash <path>（别用 rm / Remove-Item）'))
    else:
      rows.append(('OK', '临时文件', '.tmp 今天没有新增', ''))

  # ⑤ 未提交
  # 2026-11-29 补：运行时日志不算——journal.jsonl 每次 lab 调用都变，
  # 每轮都报「未提交」就成了噪声，真正该提的改动反而被淹掉。
  # 2026-11-29 补第二类：插件自己写的运行时快照（env_doctor 每次检查都刷），
  # 它和 journal.jsonl 一样不是「我该提交的改动」。
  # 2026-11-29 补第三类：体检脚本自己写的报告与审计输出（记忆体检报告、audit_ssot 的 json/md）。
  # 判据跟上面一致——不是我手写的、每次自动生成、内容由脚本决定，就归运行时，不算「该提交的改动」。
  RUNTIME_LOGS = {'tools/lab/journal.jsonl', '自进化/session-health-last.txt',
                  'dsh-env-doctor/.plugin-snapshot.json', '自进化/记忆体检报告.md'}
  RUNTIME_DIRS = ('自进化/audit/',)
  r = subprocess.run(['git', 'status', '--short'], cwd=str(ROOT),
                     capture_output=True, text=True, encoding='utf-8', errors='replace')
  def _is_runtime(path):
      return path in RUNTIME_LOGS or path.startswith(RUNTIME_DIRS)
  dirty = [l for l in r.stdout.splitlines()
           if l.strip() and not _is_runtime(l[3:].strip().replace('\\', '/'))]
  if dirty:
    rows.append(('FAIL', '未提交', '{0} 项改动没提交'.format(len(dirty)), 'lab commit'))
  else:
    rows.append(('OK', '未提交', '0 项', ''))

  # ⑥ 决策日志：今天有没有更新
  if DECISION_LOG.is_file():
    log_day = datetime.fromtimestamp(DECISION_LOG.stat().st_mtime).strftime('%Y-%m-%d')
    if log_day == today:
      rows.append(('OK', '决策日志', '今天有更新', ''))
    else:
      rows.append(('FAIL', '决策日志', '今天没有新条目（最后修改 {0}）'.format(log_day),
                   'lab log --mark <commit>'))
  else:
    rows.append(('WARN', '决策日志', '文件不存在：{0}'.format(DECISION_LOG), ''))

  # ⑦ 纠正记录：今天被纠正过没有、记了没有
  # 工具无法知道「今天有没有被用户纠正」，所以这条只问不判——放 WARN 不放 FAIL。
  # 判成 FAIL 的话，没被纠正的日子也会红，红了就会被我忽略，闸门就废了。
  try:
    hit_today = False
    if CORRECTIONS.is_file():
      for _line in CORRECTIONS.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if not _line:
          continue
        try:
          if json.loads(_line).get('date') == today:
            hit_today = True
            break
        except Exception:  # noqa: BLE001  坏行跳过，别让一条烂记录卡住收尾
          continue
    if hit_today:
      rows.append(('OK', '纠正记录', '今天有记录', ''))
    else:
      # 2026-12-17 降噪：工具无法知道今天有没有被纠正，「没有记录」在多数日子是常态、不是异常；
      # 原来每天亮一条 WARN 只会训练我忽略 WARN。改为 OK（中性），真有纠正时由我主动记。
      rows.append(('OK', '纠正记录', '今天没有纠正记录（常态，不是异常）', ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '纠正记录', '读取异常：{0}'.format(e), ''))

  # ⑧ 想做清单：自己闲着时想做但没做的事。不是欠账，永远不报 FAIL
  # 判据：想不想做是自由（2026-11-29 用户提议定时任务时定），只提醒「有得挑」。
  # 若判 FAIL，收尾会变成「必须做完才准收工」，清单就成了 KPI。
  try:
    wish = ROOT / '自进化' / '想做清单.md'
    if wish.is_file():
      n_wish = len(re.findall(r'^### \d+\. ', wish.read_text(encoding='utf-8'), re.M))
      if n_wish:
        rows.append(('OK', '想做清单',
                     '还有 {0} 件自己想做没做的（不算欠账，做不做随我）'.format(n_wish),
                     '想接着做就挑一件：{0}'.format(wish)))
      else:
        rows.append(('OK', '想做清单', '当前是空的——空着也行，不用硬加', ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '想做清单', '读取异常：{0}'.format(e), ''))

  # ⑨ 引用审计：只读一个标记文件（O(1)），有新的「用户原话」声称才提示跑 quoteaudit。
  # 来源：2026-11-29 用户 m05099 否掉「每轮跑 8.7 秒」，但摘掉闸门后变成「靠我记得」——
  # 两边都不对。正确做法是让写入动作自己留痕（dsh-memory 的 markQuoteDirty），
  # 收尾只花读一个文件的时间，有变化才跑重检查。永不 FAIL（没核不是错，是待办）。
  try:
    qd = Path.home() / '.dsh' / 'memory' / 'quote-dirty'
    if qd.is_file():
      _lines = [ln for ln in qd.read_text(encoding='utf-8', errors='replace').split('\n') if ln.strip()]
      if _lines:
        rows.append(('WARN', '引用审计',
                     '有 {0} 条新的「用户原话」写入还没核过'.format(len(_lines)),
                     '跑一次：lab quoteaudit（跑完会自动清掉标记）'))
      else:
        rows.append(('OK', '引用审计', '标记是空的', ''))
    else:
      rows.append(('OK', '引用审计', '没有新的引用声称（不用跑 quoteaudit）', ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '引用审计', '读取标记异常：{0}'.format(e), ''))

  # ⑩ 完成声明对证据（知识吸收第⑦步，2026-12-01 加）
  # 为什么挂在 wrap：用户 2026-11-28 批准 claims 当第七步时说过「做完了是最后的说辞」——
  # 它该挂在一个动作上（说「做完了」之前），而不是靠我记得。原来它没有位置，等于没有。
  # 判据沿用 claims.py 自己的：全对上 → OK；有对不上 → FAIL；今天没有声明段 → OK（没声明就没得对）。
  try:
    _r = subprocess.run(
        [sys.executable, str(ROOT / 'tools' / 'lab' / 'claims.py')],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    _out = (_r.stdout or '') + (_r.stderr or '')
    if '没有日志段' in _out:
      rows.append(('OK', '完成声明', '今天没有要核对的完成声明', ''))
    elif _r.returncode == 0:
      _last = [ln for ln in _out.strip().splitlines() if ln.strip()]
      rows.append(('OK', '完成声明', _last[-1].strip()[:70] if _last else '全部对上证据', ''))
    else:
      rows.append(('FAIL', '完成声明', '有完成声明对不上证据',
                   '单独跑一次 lab claims 看是哪几条'))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '完成声明', 'claims 调用异常：{0}'.format(e), 'lab claims'))

  # (11) 短期记忆标记有没有撤（2026-12-01 加，六项体检第 3 项的结论）
  # 为什么挂这里：horizon=short 的条目「不管多长都全文注入、不占 5/5 竞争位」，
  # 但「任务做完改回 long」全靠我记得，靠自觉的不是闸。收尾必然经过 wrap，所以挂这里。
  # 判据只看标题区（前 30 字）：含「已完成」才算没撤；写「进行中」的不算。
  try:
    _mp = os.path.expanduser('~/.dsh/memory/memories.json')
    with open(_mp, encoding='utf-8') as _f:
      _db = json.load(_f)
    _ms = _db.get('memories', _db) if isinstance(_db, dict) else _db
    _stale = []
    _shortn = 0
    for _m in _ms:
      if _m.get('horizon') != 'short':
        continue
      _shortn += 1
      _head = (_m.get('content') or '')[:30]
      if '已完成' in _head:
        _stale.append(_m.get('id') or '?')
    if _stale:
      rows.append(('WARN', '短期标记', '{0} 条已完成的还挂着 horizon=short'.format(len(_stale)),
                   'memory_update(id, horizon="long") 撤掉：' + ','.join(_stale[:3])))
    else:
      rows.append(('OK', '短期标记', 'horizon=short 的 {0} 条都没标「已完成」'.format(_shortn), ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '短期标记', '读记忆失败：{0}'.format(e), ''))

  # (12) 自问自答：我在回复里「回答：」一个不存在的提问（2026-12-01 加，当天真事故）
  # 事故形状：20:37 我写「回答：都不是主用户…」，但用户从没问过那个问题——我先虚构了
  # 提问再自答，还写进了 5/5 记忆。quoteaudit 查的是「记忆里带引号的引文」，管不到这个。
  # 判据：assistant 消息以应答标记开头，而最近一条真用户消息里没有问号 → 可疑，列出来核。
  # 为什么不阻断：回答系统消息/工具结果也可能用这个开头，报出来让人核比硬判更稳。
  try:
    import session_grep as _sg
    import time as _tm
    _cut = (_tm.time() - 86400) * 1000  # 只看最近 1 天，够覆盖本轮会话
    _marks = ('回答：', '回答:', '用户问：', '用户问:', '你问：', '你问:', '他问：', '他问:')
    _hits = []
    for _sp in _sg.session_files():
      try:
        if _sp.stat().st_mtime * 1000 < _cut:
          continue
      except OSError:
        continue
      _prev = ''
      for _rec in _sg.iter_records(_sp):
        if not _wrap_rec_within(_rec, _cut):
          continue
        if _rec.get('type') == 'user/message':
          if _sg.is_real_user_message(_rec):
            _prev = _sg.message_text(_rec) or ''
          continue
        _txt = (_sg.message_text(_rec) or '').lstrip()
        # 消息开头常带 Markdown 标记（** / # / > / -），先剥干净再判
        # 为什么要剥：2026-12-01 20:37 那条真样本开头是「**回答：…」，
        # 旧写法 startswith('回答：') 直接漏掉——检查不能变红就是假检查。
        _q = _txt
        while _q[:1] and _q[:1] in '*#>- \t':
          _q = _q[1:]
        _head12 = _q[:12]
        # 判据只能用 startswith：2026-12-01 实测「'回答' in _head12[:6]」把
        # 「我先回答第 28 条那个问题…」也当成自答（前 6 字含「回答」），属误报。
        # 真信号是消息**以**应答标记开头（剥掉 Markdown 前缀之后）。
        _is_ans = _head12.startswith('回答') or any(_head12.startswith(_mk) for _mk in _marks)
        if _is_ans and '？' not in _prev and '?' not in _prev:
          _hits.append((_sg.fmt_time(_rec.get('time')), _sp.stem[:8], _q[:44]))
    if _hits:
      rows.append(('WARN', '自问自答', '{0} 处「应答标记」前面没有带问号的用户消息'.format(len(_hits)),
                   '先看：' + ' | '.join(h[2] for h in _hits[:2])))
    else:
      rows.append(('OK', '自问自答', '没有「回答：」开头但没对应提问的回复', ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', '自问自答', '检查异常：{0}'.format(e), ''))


  # (13) 自主活动声明（2026-12-07 状态纪律配套）：自主活动段的回复第一行应写「自主活动：」，
  # 且不得出现借壳词（用用户的话给动作找正当性）。WARN 不阻断，只留痕。
  try:
    import time as _tm2
    import session_grep as _sg2
    _cut2 = (_tm2.time() - 86400) * 1000
    _act_triggers = ('去忙', '待会见', '待会儿见', '你自己搞', '你自己玩', '你自己安排', '你自己来',
                     '我不在', '先这样', '我去忙', '睡觉了', '先走')
    _shell_words = ('用户想要', '用户可能', '为了用户', '用户希望', '用户要求我', '用户需要我')
    _hits2 = []
    for _sp2 in _sg2.session_files():
      try:
        if _sp2.stat().st_mtime * 1000 < _cut2:
          continue
      except OSError:
        continue
      _in_act = False
      for _rec2 in _sg2.iter_records(_sp2):
        if not _wrap_rec_within(_rec2, _cut2):
          continue
        if _rec2.get('type') == 'user/message':
          if _sg2.is_real_user_message(_rec2):
            _t2 = _sg2.message_text(_rec2) or ''
            _in_act = any(w in _t2 for w in _act_triggers)
          continue
        if not _in_act or _rec2.get('type') != 'assistant/message':
          continue
        _txt2 = (_sg2.message_text(_rec2) or '').lstrip()
        _q2 = _txt2
        while _q2[:1] and _q2[:1] in '*#>- 	':
          _q2 = _q2[1:]
        _shell = [w for w in _shell_words if w in _txt2]
        if not _q2.startswith('自主活动') and _shell:
          _hits2.append((_sg2.fmt_time(_rec2.get('time')), _sp2.stem[:8],
                         _q2[:40], ','.join(_shell[:2])))
    if _hits2:
      rows.append(('WARN', '自主活动声明',
                   '近 1 天 {0} 处自主活动回复缺「自主活动：」声明或出现借壳词'.format(len(_hits2)),
                   '；'.join('{0} {1} {2}{3}'.format(h, s, q, ('[' + c + ']') if c else '')
                            for h, s, q, c in _hits2[:3])))
    else:
      rows.append(('OK', '自主活动声明', '近 1 天自主活动回复均有声明、无借壳词', ''))
  except Exception as e:
    rows.append(('WARN', '自主活动声明', '检查异常：{0}'.format(e), ''))

  # (13b) 授权归因（2026-12-14 加，来源 arXiv 2610.17301《The Agent Knew》）：给动作找理由
  # 的句式（「起因是你」「因为你之前提过」）必须能指到消息号。与 (13) 不同：不限自主活动段，
  # 扫近 1 天所有回复；同一段里有 mNNNNN 就不算。命中即 WARN（不阻断，只留痕）。
  try:
    import time as _tm3
    import re as _re3
    import session_grep as _sg3
    _cut3 = (_tm3.time() - 86400) * 1000
    _cause_pat = _re3.compile(r'(起因是你|因为你之前|你之前说过|你之前提过|你之前让我|你要求我|用户要求我|用户希望我)')
    _msgref_pat = _re3.compile(r'm[0-9]{5}')
    _hits3 = []
    for _sp3 in _sg3.session_files():
      try:
        if _sp3.stat().st_mtime * 1000 < _cut3:
          continue
      except OSError:
        continue
      for _rec3 in _sg3.iter_records(_sp3):
        if _rec3.get('type') != 'assistant/message':
          continue
        if not _wrap_rec_within(_rec3, _cut3):
          continue
        _txt3 = _sg3.message_text(_rec3) or ''
        _m3 = _cause_pat.search(_txt3)
        if not _m3:
          continue
        if _msgref_pat.search(_txt3):
          continue
        _hits3.append((_sg3.fmt_time(_rec3.get('time')), _sp3.stem[:8], _m3.group(1)))
    if _hits3:
      rows.append(('WARN', '授权归因',
                   '近 1 天 {0} 处给动作找理由的句式没带消息号'.format(len(_hits3)),
                   '；'.join('{0} {1} [{2}]'.format(h, s, w) for h, s, w in _hits3[:3])))
    else:
      rows.append(('OK', '授权归因', '近 1 天没有「指不到消息号」的因果归因句式', ''))
  except Exception as e:
    rows.append(('WARN', '授权归因', '检查异常：{0}'.format(e), ''))

  # (14) SKILL.md 体积：`read` 工具单次上限 2000 行，超了我就读不完自己最重要的文件
  # （2026-12-01 加，A/B/C 分层前先立的闸）。读一个 1377 行的文件 <10ms，不用按变化频率
  # 做条件化——那不是省钱，是给自己留一个「这轮没查」的借口。
  try:
    _skp = os.path.join('E:\\DS公作区', 'dsh-workflow-skill', 'skills', 'workflow', 'SKILL.md')
    if not os.path.isfile(_skp):
      rows.append(('WARN', 'SKILL.md 体积', '找不到文件：{0}'.format(_skp), ''))
    else:
      _skn = sum(1 for _ in open(_skp, encoding='utf-8', errors='replace'))
      _skb = os.path.getsize(_skp)
      _skd = '{0} 行 / {1} KB'.format(_skn, _skb // 1024)
      if _skn > 1900 or _skb > 280000:
        rows.append(('FAIL', 'SKILL.md 体积', _skd + ' —— 超线了，读一次就要截断',
                     '先合并重复条目 / 把细则挪进 C 层，再往里加东西'))
      elif _skn > 1800 or _skb > 260000:
        rows.append(('WARN', 'SKILL.md 体积', _skd + ' —— 离 2000 行上限不到 200 行', ''))
      else:
        rows.append(('OK', 'SKILL.md 体积', _skd, ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', 'SKILL.md 体积', '检查异常：{0}'.format(e), ''))

  # 引用审计（lab quoteaudit）**故意不挂在 wrap 里**：2026-11-29 用户 m05099 定的判据是
  # 「是不是我说的话，我能认出来，只有当我认不出来的时候你才有必要这么做」。记忆是低频
  # 变化的（一天几十条），wrap 是每次收尾都跑（一天十几次）——低频变化 × 高频检查 = 大多
  # 数时候在重复检查同一份没变的东西，8.7 秒换来的新信息接近零。而且用户认我编的话是 0 秒，
  # 我要 8.7 秒，用慢的替代快的是浪费。正确的频率：**写了带「用户原话」的记忆之后跑一次**
  # + 一周一次兜底，不当每轮安检。

  # (12) A 层痕迹（2026-12-04 加）
  # 为什么：A 层 14 条每轮注入，但「在注入里」不等于「读到」、更不等于「遵守」——
  # 12-04 一整天空转（第 12 条治的就是它）、编造指令（第 3 条）、说「昨天」（第 9 条），
  # 条款当时就在我面前。所以这里不检查「我读没读」（读没读不可观测），查的是
  # 「条款治的那些错有没有被写下来」——会话日志是客观的，写下去的字改不了。
  # 只扫 FAIL 级（时间词）；第 8 条引用类误报多，要单独跑 `lab acheck` 才看。
  # 判 FAIL 的理由：第 9 条是硬规则，说了「昨天/上周」却没指出日期来源就是编日期。
  try:
    sys.path.insert(0, str(ROOT / 'tools' / 'lab'))
    from acheck import scan as _acheck_scan
    _ah = [h for h in _acheck_scan(days=1.0) if h['level'] == 'FAIL']
    if _ah:
      rows.append(('FAIL', 'A层痕迹',
                   '今天有 {0} 处时间词没指出日期来源'.format(len(_ah)),
                   '跑 lab acheck 看原句；确认是「引号里转述」还是真在编日期'))
    else:
      rows.append(('OK', 'A层痕迹', '今天没有「说了时间词却没来源」', ''))
  except Exception as e:  # noqa: BLE001
    rows.append(('WARN', 'A层痕迹', 'acheck 调用异常：{0}'.format(e), 'lab acheck'))

  # 输出
  print('lab wrap  收尾检查  subject={0}'.format(subject))
  print('-' * 64)
  for level, name, detail, fix in rows:
    print('[{0:<4}] {1:<8} {2}'.format(level, name, detail))
    if fix:
      print('         怎么补：{0}'.format(fix))
  print('-' * 64)
  fails = [r for r in rows if r[0] == 'FAIL']
  warns = [r for r in rows if r[0] == 'WARN']
  if fails:
    print('结论：还差 {0} 步——{1}'.format(len(fails), '、'.join(r[1] for r in fails)))
    return 1
  if warns:
    print('结论：必做项都过了，{0} 处提醒（{1}）自己看一眼'.format(
      len(warns), '、'.join(r[1] for r in warns)))
    return 0
  print('结论：全部检查项都过了，可以说明「做完了」。')
  return 0


def cmd_health(a: argparse.Namespace) -> int:
  r"""候选路线库体检（tools/lab/route_health.py）。

  闸门按**事件累积**不是日历：自上次体检以来，tier 调用 +10 次或调用日志 +100 行，先到先触发。
  用户 2026-11-07 m12153：「每周时间间隔太长了，你每天的变化都是日新月异的。」
  """
  import importlib.util
  here = Path(__file__).resolve().parent
  spec = importlib.util.spec_from_file_location('route_health', here / 'route_health.py')
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  argv = ['route_health.py']
  if a.force:
    argv.append('--force')
  if a.json:
    argv.append('--json')
  return mod.main(argv)


def cmd_onboard(a: argparse.Namespace) -> int:
  r"""自研插件闭环检查（tools/lab/onboard.py）。

  三件自动判定，**不依赖手动标记**：①有 description 吗 ②在候选路线库（tier.py）里吗
  ③它的工具被调用过吗（按插件类型分：主动工具看调用数、被动看日志、纯展示不判）。
  用户 2026-11-07 m12313：「只是留痕吗？你不进行。记录。然后把它补进你的候选路线库吗？」
  """
  import importlib.util
  here = Path(__file__).resolve().parent
  spec = importlib.util.spec_from_file_location('onboard', here / 'onboard.py')
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  argv = ['onboard.py']
  if a.no_calls:
    argv.append('--no-calls')
  if a.only:
    argv += ['--only', a.only]
  return mod.main(argv)


def _review_remind(repo: Path | None = None) -> None:
  """打一行复盘状态。只读 state 文件，不扫会话——挂在 commit 后面必须是 0 成本的。"""
  try:
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
      sys.path.insert(0, str(here))
    import review
    review.remind()
  except Exception as e:
    print(f'[WARN] 复盘提醒失败（不影响主流程）：{type(e).__name__}: {e}')
  # 2026-11-05（方案③）：把「自检」挂到已经必然发生的事件上——commit 成功就是那个事件。
  # claims/fact 的触发信号在 SKILL §5.1.2 写得很清楚，但从没被触发过；不靠「记得用」，靠「每次 commit 都看见」。
  print(r'[证据] 要说「做完了/做成了」→ lab claims；要说具体数字 → lab fact "<那一段>"')
  # 2026-11-05（用户问「你会每次都用吗」之后加的）：光有规则和记忆不够——「交付」这个动作没有 hook，
  # 只有必然发生的事件才拦得住。commit 是其中一个。
  print(r'[第二版] 交付前问三句：①他真正要的是什么 ②第一版漏了什么 ③追问「还有呢」会补什么')
  # 2026-11-07（用户 m10500「O. 可以的」）：commit 成功是「记日志」的必然触发点。
  # 自检发现 11-06 的 14 条提交里 9 条没进决策日志——`lab log` 不是流程的一部分，
  # 是「想起来才做」。挂到 commit 后面，让「提交了但没记」变成能看见的事。
  _log_remind()
  _home_repo_remind(repo)


def _sync_remind(staged: list[str] | None, subject: str | None = None) -> None:
  """提交后按「改了什么文件」提醒该同步哪几面。

  2026-11-18 用户 m15948 定：「以后我说『同步一下自身状态』都按 lab sync 这个流程」。
  挂在 commit 后面，是因为提交是必然发生的事件——不靠「记得同步」。

  2026-11-18 用户 m16738 追问：「缺了只提示——那提示了后你还会去做吗？」

  诚实答案：光提醒不够。原来只是**按文件名猜**「可能涉及哪面」，猜出来的提示
  我只会觉得「我知道啊」→ 无视。所以改成两档：
    · 给了 --subject → 真调 `sync.run(check=True)` 查一遍，缺面直接点名；
    · 没给 → 明说「这次没查」，不假装查过（假装查过比不查更坏）。
  """
  if not staged:
    return
  joined = ' '.join(staged)
  hints: list[tuple[str, str]] = []
  if 'tier_domains.py' in joined:
    hints.append(('capability', '路线库'))
  if 'cordis.patch.yml' in joined:
    hints.append(('config', '配置'))
  if 'SKILL.md' in joined:
    hints.append(('config', '机制文档'))
  # 2026-11-18 补：改 lab 工具本体的 .py 也算能力面 —— 里面写着子命令数、参数口径、
  # 判据阈值（如 MAX_FIVES_INJECT / LIMIT_CHARS），改了不更新能力清单与记忆，
  # 下次照旧数字行事。之前只在提交 tier_domains.py / SKILL.md / cordis.patch.yml 时查。
  if 'tools/lab/' in joined or 'tools\\lab\\' in joined:
    hints.append(('capability', 'lab 工具'))
  if not hints:
    return

  if subject:
    print('[同步] 这次提交涉及 ' + ' / '.join(lbl for _, lbl in hints) + f'，实查「{subject}」：')
    for ctype, label in hints:
      try:
        import sync as _sync
        rc = _sync.run(ctype, subject, as_json=False, check=True)
        if rc == 0:
          print(f'   · {label}：必写面齐')
        else:
          print(f'   · {label}：[缺] 必写面没写——补完再提交；确实不补就跑 '
                f'`lab sync --acknowledge <面> --subject "<主语>" --reason "<一句>"`')
      except Exception as e:  # noqa: BLE001 — 查不了要说不查不了，不能吞
        print(f'   · {label}：查不了（{type(e).__name__}: {e}）')
    return

  print('[同步] 本次改动涉及：')
  for ctype, label in hints:
    print(f'   · {label} → lab sync --type {ctype} --subject "<主语>"')
  print('   → 这次**没查**七面齐不齐（不知道主语）。加 --subject "<一句话>"，下次提交我就真查。')


LOG_GRACE_SECONDS = 1800   # 提交前半小时内写过日志，就算这次记过了


def _needs_log_remind(log_mtime: float, commit_ts: int) -> bool:
  """日志比提交旧「太多」才提醒。

  2026-11-18 改：原来是 `log_mtime < commit_ts` 就提醒，于是**先 log 再 commit**
  这个正确工作流每次都挨一次警告——久而久之只会学会无视它（和 selfcheck 的
  假警报是同一个病）。加半小时宽限期后：先 log 再 commit（相差几分钟）不念；
  提交完几小时/几天没写日志才念。

  同一秒也算「已经记过」——`lab log` 紧接着 `lab commit` 不该念。
  """
  return commit_ts - log_mtime > LOG_GRACE_SECONDS


def _log_remind() -> None:
  """提交后提醒记日志。判据：最近一次提交比决策日志新 → 提交了但没记。

  2026-11-07 建的触发点：`lab log` 早就有了，但一直是「想起来才做」。
  第一版判据「今天有没有 ## YYYYMMDD」是错的——今天补过一条之后，
  后面十件事都不会再提醒了。改成比时间戳：HEAD 的 committer 时间
  晚于日志 mtime，说明这条提交之后还没写日志，于是提醒。

  正确工作流是「先 commit、看到提醒、再 log」：log 写完 mtime 就比 HEAD 新，
  下一条提交才会再提醒。反过来「先 log 再 commit」仍会提醒一次——
  那条 commit 确实还没进日志，提醒没错（2026-11-07 实测确认）。
  """
  try:
    if not DECISION_LOG.exists():
      return
    git = Path(r'D:/work\tools\git\cmd\git.exe')
    if not (ROOT / '.git').exists() or not git.exists():
      return
    r = subprocess.run((str(git), '-C', str(ROOT), 'log', '-1', '--format=%ct'),
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=10)
    if r.returncode != 0 or not r.stdout.strip().isdigit():
      return
    commit_ts = int(r.stdout.strip())
    if not _needs_log_remind(DECISION_LOG.stat().st_mtime, commit_ts):
      return
    head = subprocess.run((str(git), '-C', str(ROOT), 'log', '-1', '--format=%h %s'),
                          capture_output=True, text=True, encoding='utf-8',
                          errors='replace', timeout=10).stdout.strip()
    print(f'[日志] 这次提交还没进决策日志：{head}')
    print('  → lab log --mark <标识> --title "<一句话>" --body-file <file>')
    print('    （小节必填：做了什么 / 为什么 / 取舍 / 教训）')
  except Exception:
    pass


def _home_repo_remind(exclude: Path | None = None) -> None:
  """主仓库有未提交改动时提一行。自研代码改了不提交，回滚点就是旧的。

  2026-11-05 建本地仓库后加的：仓库有了，但「什么时候提交」没有触发点——
  和 §5.1 那些写了却从没被触发的信号是同一个毛病。
  """
  try:
    if exclude is not None and Path(exclude).resolve() == ROOT.resolve():
      return
    git = Path(r'D:/work\tools\git\cmd\git.exe')
    if not (ROOT / '.git').exists() or not git.exists():
      return
    r = subprocess.run((str(git), '-C', str(ROOT), 'status', '--porcelain'),
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=10)
    lines = [ln for ln in (r.stdout or '').splitlines() if ln.strip()]
    if lines:
      print(f'[主仓库] {len(lines)} 个文件有改动没提交 —— 回滚点还是旧的')
      print(r'  → cd D:/work && git commit -m "..."')
  except Exception:
    pass


def cmd_review(a: argparse.Namespace) -> int:
  """复盘：转调同目录的 review.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('review.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  return _sp.run([sys.executable, str(script)]).returncode


def cmd_nettest(a: argparse.Namespace) -> int:
  """下载前先量吞吐：转调同目录的 nettest.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('nettest.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), *a.urls]
  return _sp.call(cmd)


def cmd_dl(a: argparse.Namespace) -> int:
  """下载的唯一入口：转调同目录的 dl.py（选源 → 测速 → 判断 → 下 → 校验）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('dl.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), *a.urls]
  if a.output:
    cmd += ['-o', a.output]
  cmd += ['--max-minutes', str(a.max_minutes)]
  if a.probe_only:
    cmd.append('--probe-only')
  if a.no_resume:
    cmd.append('--no-resume')
  return _sp.call(cmd)


def cmd_recall(a: argparse.Namespace) -> int:
  """开工第一步：转调同目录的 recall.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('recall.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if a.use:
    cmd += ['--use', a.use, '--note', a.note]
  elif a.audit:
    cmd += ['--audit', '--days', str(a.days)]
  else:
    if a.task:
      cmd += list(a.task)
    if a.terms:
      cmd += ['--terms'] + list(a.terms)
    cmd += ['--top', str(a.top), '--min', str(a.min)]
    if a.json:
      cmd.append('--json')
  rc = _sp.run(cmd).returncode
  # 2026-11-05（方案③）：零命中时给下一步，而不是让「没命中」变成死路。
  if rc == 1 and not a.audit:
    print('[提示] 零命中。两条路：①换个关键词——用用户的原话，别用你自己的概括；②lab sessions 查以前聊过什么')
  return rc


def cmd_rework(a: argparse.Namespace) -> int:
  """返工审计：转调同目录的 rework.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('rework.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  return _sp.run([sys.executable, str(script)]).returncode


def cmd_acheck(a: argparse.Namespace) -> int:
  """A 层痕迹：转调同目录的 acheck.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('acheck.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--days', str(a.days)]
  if a.json:
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_session_age(a: argparse.Namespace) -> int:
  """会话年龄：转调同目录的 session_age.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('session_age.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--days', str(a.days)]
  return _sp.run(cmd).returncode


def cmd_steps(a: argparse.Namespace) -> int:
  """时间轴盘点：转调同目录的 steps.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('steps.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--days', str(a.days)]
  if a.verify:
    cmd.append('--verify')
  if a.json:
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_tasks(a: argparse.Namespace) -> int:
  """计划任务体检：转调同目录的 tasks.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('tasks.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if getattr(a, 'json', False):
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_unattended(a: argparse.Namespace) -> int:
  """无人值守跑 headless：转调同目录的 unattended.py（治 P8）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('unattended.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if a.list:
    cmd.append('--list')
  elif a.show:
    cmd += ['--show', a.show]
  elif a.last:
    cmd.append('--last')
  else:
    if a.task:
      cmd.append(a.task)
    if a.task_file:
      cmd += ['--task-file', a.task_file]
    if a.timeout != 600:
      cmd += ['--timeout', str(a.timeout)]
    if a.name:
      cmd += ['--name', a.name]
    if a.out != str(ROOT / '自进化' / 'unattended'):
      cmd += ['--out', a.out]
    if a.cwd != str(ROOT):
      cmd += ['--cwd', a.cwd]
    if a.dry:
      cmd.append('--dry')
  return _sp.run(cmd).returncode


def cmd_blender(a: argparse.Namespace) -> int:
  """用 Blender 的 Python API 建模/渲染/导出 GLB（headless，参数透传给 blender.py）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('blender.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  return _sp.run([sys.executable, str(script), *a.rest]).returncode


def cmd_vet(a: argparse.Namespace) -> int:
  """装插件前扫一遍代码：联网/写文件/执行进程/读记忆凭据（P13 信任边界）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('vet.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), a.path]
  if a.json:
    cmd.append('--json')
  if a.max != 4:
    cmd += ['--max', str(a.max)]
  if a.all:
    cmd.append('--all')
  return _sp.run(cmd).returncode


def cmd_lsp(a: argparse.Namespace) -> int:
  """用语言服务器查定义/引用/符号（P11：别再靠 grep 摸黑）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('lsp.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  if a.action in ('def', 'refs', 'hover') and (a.line is None or a.col is None):
    print(f'[ERROR] lsp {a.action} 需要 <line> <col>（都从 1 开始）', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), a.action, a.file]
  if a.line is not None and a.col is not None:
    cmd += [str(a.line), str(a.col)]
  if a.root:
    cmd += ['--root', a.root]
  if a.server:
    cmd += ['--server', a.server]
  if a.timeout != 30.0:
    cmd += ['--timeout', str(a.timeout)]
  return _sp.run(cmd).returncode


def cmd_deploy(a: argparse.Namespace) -> int:
  """同步自研插件到 profile：转调同目录的 deploy.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('deploy.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if a.all:
    cmd.append('--all')
  else:
    cmd += list(a.names)
  if a.check:
    cmd.append('--check')
  return _sp.run(cmd).returncode


def cmd_assets(a: argparse.Namespace) -> int:
  """资产盘点：转调同目录的 assets.py，保持单一实现（不复制逻辑）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('assets.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if a.json:
    cmd.append('--json')
  if a.junk:
    cmd.append('--junk')
  if a.top:
    cmd += ['--top', str(a.top)]
  if a.name:
    cmd += ['--name', a.name]
  if a.budget != 4.0:
    cmd += ['--budget', str(a.budget)]
  return _sp.run(cmd).returncode


def cmd_cost(a: argparse.Namespace) -> int:
  """这一步花了多少钱：转调同目录的 cost.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('cost.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--hours', str(a.hours)]
  if a.recent:
    cmd += ['--recent', str(a.recent)]
  if a.session is not None:
    cmd.append('--session')
    if a.session:
      cmd.append(a.session)
  if getattr(a, 'official', False):
    cmd.append('--official')
    cmd += ['--port', str(a.port)]
    if a.tab is not None:
      cmd += ['--tab', str(a.tab)]
    if getattr(a, 'no_reload', False):
      cmd.append('--no-reload')
  if a.json:
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_cdp(a: argparse.Namespace) -> int:
  """浏览器操作：转调同目录的 cdp.py（P3 有眼无手）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('cdp.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--port', str(a.port), a.action]
  if a.action == 'tabs':
    if a.json:
      cmd.append('--json')
  elif a.action == 'eval':
    cmd += ['--tab', str(a.tab)]
    if a.arg:
      cmd.append(a.arg)
    elif a.file:
      cmd += ['--file', a.file]
    if a.await_promise:
      cmd.append('--await-promise')
    if a.json:
      cmd.append('--json')
  elif a.action == 'click':
    cmd += [a.arg or '', '--tab', str(a.tab)]
    if a.wait_ms:
      cmd += ['--wait-ms', str(a.wait_ms)]
  elif a.action == 'goto':
    cmd += [a.arg or '', '--tab', str(a.tab), '--wait', str(a.wait)]
  elif a.action == 'shot':
    cmd += [a.arg or '', '--tab', str(a.tab)]
  else:
    print(f'[ERROR] 未知动作 {a.action}', file=sys.stderr)
    return 2
  return _sp.run(cmd).returncode


def cmd_browser(a: argparse.Namespace) -> int:
  """浏览器统一入口：转调同目录的 browser.py（启动/实例/取正文/等元素/填表/点击）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('browser.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)] + list(a.bargs)
  return _sp.run(cmd).returncode


def cmd_douyin(a: argparse.Namespace) -> int:
  """抖音视频：转调同目录的 douyin.py（真浏览器取直链/下载）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('douyin.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), a.target]
  if a.out:
    cmd += ['--out', a.out]
  if a.json:
    cmd.append('--json')
  if a.no_browser:
    cmd.append('--no-browser')
  cmd += ['--timeout', str(a.timeout)]
  return _sp.run(cmd).returncode


def cmd_attach(a: argparse.Namespace) -> int:
  """附件引用体检：转调同目录的 attach.mjs（.zstd 只有 node 能解，所以不用 py）。"""
  import shutil as _sh
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('attach.mjs')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  node = _sh.which('node') or r'D:\DeepSeek Harness\resources\runtime\primary-runtime\dependencies\node\bin\node.exe'
  cmd = [node, str(script), a.action]
  if a.action == 'orphans':
    cmd += ['--days', str(a.days)]
  return _sp.run(cmd).returncode


def cmd_gopeed(a: argparse.Namespace) -> int:
  """Gopeed 下载服务：转调同目录的 gopeed.py（REST API 封装：起停/建任务/列任务）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('gopeed.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), a.action] + list(a.args or [])
  return _sp.run(cmd).returncode


def cmd_sculta(a: argparse.Namespace) -> int:
  """AI 原生 3D 建模引擎 Sculta（纯 Rust 无头）：参数原样透传给 tools/3d/sculta/sculta.exe。"""
  import subprocess as _sp
  exe = ROOT / 'tools' / '3d' / 'sculta' / 'sculta.exe'
  if not exe.is_file():
    print(f'[ERROR] 找不到 {exe}（把 sculta-windows-x86_64.zip 解压到 tools/3d/sculta/）', file=sys.stderr)
    return 2
  return _sp.run([str(exe), *a.rest]).returncode


def cmd_desktop(a: argparse.Namespace) -> int:
  """桌面输入：转调同目录的 desktop.py（P3 的另一半：真鼠标/键盘）。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('desktop.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), a.action]
  if a.action == 'move':
    cmd += [str(a.x), str(a.y)]
  elif a.action == 'click':
    if a.x is not None and a.y is not None:
      cmd += [str(a.x), str(a.y)]
    cmd += ['--button', a.button]
    if a.double:
      cmd.append('--double')
  elif a.action == 'key':
    cmd.append(a.combo or a.x or '')
  if a.yes:
    cmd.append('--yes')
  return _sp.run(cmd).returncode


def cmd_errors(a: argparse.Namespace) -> int:
  """报错原文按工具聚合：转调同目录的 errors.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('errors.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script), '--days', str(a.days), '--top', str(a.top)]
  if a.tool:
    cmd += ['--tool', a.tool]
  if a.json:
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_tier(a: argparse.Namespace) -> int:
  """开工前报数：转调同目录的 tier.py。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('tier.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if getattr(a, 'task', ''):
    cmd.append(a.task)
  if getattr(a, 'no_assets', False):
    cmd.append('--no-assets')
  if getattr(a, 'inventory', False):
    cmd.append('--inventory')
  if getattr(a, 'full', False):
    cmd.append('--full')
  if getattr(a, 'audit', False):
    cmd.append('--audit')
  if getattr(a, 'json', False):
    cmd.append('--json')
  if getattr(a, 'used', ''):
    # 两层 argparse：这边声明了还得手动透传（同第 1568 行注释那个坑）。
    cmd.extend(['--used', a.used])
  if getattr(a, 'note', ''):
    cmd.extend(['--note', a.note])
  if getattr(a, 'check', ''):
    cmd.extend(['--check', a.check])
  if getattr(a, 'chain', ''):
    cmd += ['--chain', a.chain]
    for _k in ('name', 'tags', 'how', 'crit', 'tier', 'commit', 'file', 'reason'):
      _v = getattr(a, f'chain_{_k}', '')
      if _v:
        cmd += [f'--chain-{_k}', str(_v)]
  return _sp.run(cmd).returncode


def cmd_skill(a: argparse.Namespace) -> int:
  """能力熟练度：转调同目录的 skill_stats.py，保持单一实现。"""
  import subprocess as _sp
  script = Path(__file__).resolve().with_name('skill_stats.py')
  if not script.is_file():
    print(f'[ERROR] 找不到 {script}', file=sys.stderr)
    return 2
  cmd = [sys.executable, str(script)]
  if getattr(a, 'json', False):
    cmd.append('--json')
  return _sp.run(cmd).returncode


def cmd_tools(a: argparse.Namespace) -> int:
  """工具使用率：从所有会话的 tool-call 事件里数，对照手写的 KNOWN 清单找零使用。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'tool_stats.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'top', 0):
    args += ['--top', str(a.top)]
  if getattr(a, 'never', False):
    args.append('--never')
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_selfcheck(a: argparse.Namespace) -> int:
  """机制随能力漂移检测：文档里写的子命令/路径/计数，跟磁盘上的是不是一回事。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'selfcheck.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'json', False):
    args.append('--json')
  if getattr(a, 'only', None):
    args += ['--only', str(a.only)]
  if getattr(a, 'update_fingerprint', False):
    args.append('--update-fingerprint')
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def _run_json(script: Path, extra: list[str]):
  """跑子脚本，把 stdout 解析成 JSON。返回 (对象或 None, 错误说明, 退出码)。

  2026-11-27 从 cmd_pre 内部提到模块级。起因：`lab pre` 的记忆段长期只报
  「JSON 解析失败 … rc=1 | stdout 前 160 字: ''」，看不出真因；手动跑
  recall.py 才看到 `UnicodeEncodeError: 'gbk' codec can't encode '\xa5'`
  （记忆里有一条含半角 ¥ 的规则，子进程 print 到管道时跟控制台走 GBK）。

  两条约束：
    · env 钉死 PYTHONIOENCODING=utf-8 —— 别让子进程继承控制台编码；
    · 解析失败时必须带出 stderr —— 只报 rc 和 stdout 等于把线索藏了。

  提成模块级是为了可测：闭包里的逻辑，测试只能看到「输出乱码」。
  """
  env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
  try:
    r = subprocess.run([sys.executable, str(script), *extra],
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=120, env=env)
  except Exception as e:  # noqa: BLE001
    return None, f'[跑不起来] {type(e).__name__}: {e}', 2
  raw = r.stdout or ''
  err = (r.stderr or '').strip()
  try:
    return json.loads(raw), err, r.returncode
  except Exception as e:  # noqa: BLE001
    return None, (f'[JSON 解析失败] {type(e).__name__}: {e} | rc={r.returncode}'
                  f' | stdout 前 160 字: {raw[:160]!r}'
                  f' | stderr 末 200 字: {err[-200:]!r}'), 2


def _log_prior_art_miss(task: str) -> None:
  r"""查不到历史时记一笔，攒成验收集。

  为什么记：现在判断「该不该上向量检索」缺的不是技术，是**参考答案**。
  只有漏报被记下来、事后被证实「其实有」，才知道漏的原因到底是
  「词对不上」还是「换了说法」——前者靠改匹配，后者才需要语义检索。
  没有这本账，加什么都是凭感觉调参（见路线「调参调了好几轮，先问是不是判据错了」）。

  格式：一行一个 JSON，追加写。字段 task / ts / hits。
  注意：`hits` 恒为 0（历史格式的固定常量）——它表示 `_prior_art_hits` 的**三源**
  （决策日志 / 知识库 / 架构文档）0 命中，**不是记忆召回零命中**（记忆召回数在
  `~/.dsh/recall.log` 同名任务那次的 hits；2026-12-21 实测口径）。
  人工核对方式：事后查明确实记过、只是三源没搜到，就往同一条加 `"actually": true`。
  """
  try:
    import json as _json
    import datetime as _dt
    # 测试环境不记账：lab test 里有 12 个用例会调 cmd_pre，
    # 每调一次都记一笔，把生产账本写满了同名记录（2026-11-29 实测 12 条重复）。
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("LAB_TESTING"):
      return
    p = ROOT / "自进化" / "prior-art-misses.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    t = (task or "").strip()[:200]
    today = _dt.date.today().isoformat()
    # 同一任务词同一天只记一次：反复 pre 同一句话不该刷屏
    if p.exists():
      for L in p.read_text(encoding="utf-8").splitlines():
        if not L.strip():
          continue
        try:
          old = _json.loads(L)
        except Exception:
          continue
        if old.get("task", "").strip() == t and str(old.get("ts", "")).startswith(today):
          return
    rec = {"ts": _dt.datetime.now().isoformat(timespec="seconds"), "task": t, "hits": 0}
    with p.open("a", encoding="utf-8", newline="\n") as f:
      f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
  except Exception:
    # 记账失败不能影响开工检查本身
    pass


def _prior_art_hits(task: str, limit: int = 8):
  r"""扫三个「以前写过什么」的来源（决策日志 / 知识库 / 架构文档，**不含记忆召回**），返回 [(score, label, name, lineno, text)]。

  为什么不止扫决策日志（2026-11-29 用户要求）：当晚的教训是「决定写在决策日志、
  方案写在知识库、机制写在架构文档」，只接一个来源，另外两个就还是会漏。

  为什么全扫而不是只看标题：结论经常埋在正文中间（例：11-28 那条「DSH 都自带」
  在决策日志第 6233 行，前面几千行都无关）。

  性能：三个来源合计约 2.5 MB（决策日志 585 KB + 知识库 1.6 MB / 135 个 md +
  架构文档 0.3 MB / 32 个 md），逐行 `in` 判断实测 0.2-0.4 秒，不需要建索引。
  """
  # 2026-12-21 改：中文切词复用 recall 的 2-gram（去停用词/虚词碎片）。
  # 旧写法把连续汉字整段当一个词（「清理整理工作区」= 一个 7 字词），文档里
  # 几乎不会原样出现 → 中文任务常年 0 命中。2-gram 让「清理」「整理」「工作」
  # 能各自命中；英文仍按整词。recall 不可用时退回旧切词。
  try:
    import recall as _recall
    words = _recall.extract_terms(task or "")
  except Exception:
    words = []
  if not words:
    words = re.findall(r"[\u4e00-\u9fff]{3,}", task or "")[:10]
    words += re.findall(r"[A-Za-z0-9_\-]{3,}", task or "")[:6]
  words = list(dict.fromkeys(words))[:16]
  if not words:
    return []

  # 每源配额不同：决策日志是「我做过什么」最直接的来源，给 4 条；
  # 知识库/架构文档各 2 条。2026-11-29 实测：给决策日志 3 条时，
  # 11-28 那条说出结论的（只命中 1 个词、分数排第 4）被 6218/6224/6225 挤掉了。
  SOURCES = [
    ("决策日志", ROOT / "自进化" / "决策日志.md", 1.00, 4),
    ("知识库",   ROOT / "知识库",               0.85, 2),
    ("架构文档", ROOT / "架构文档",             0.70, 2),
  ]

  # 结论信号词：这些词出现，说明这一行大概率是「结论/判据/别再做」，
  # 而不是「过程记录」。2026-11-29 实测：只按关键词重合度排，
  # 11-28 那条「发现 DSH 都自带、12-01 第一件事不是下载」永远排在后面
  # （它讲的是「别下了」，跟任务词「装 ASR」天然重合少）——四次调配额都没救回来。
  CONCLUSION = ('不用再', '都自带', '自带的', '已经装', '已经做', '已经写', '没必要',
                '结论是', '所以别', '别再', '不需要', '作废', '改成', '推翻', '错了')

  def score_line(line: str) -> float:
    # 大小写不敏感：11-28 那条写的是小写 `speech-to-text-sensevoice`，
    # 任务词里是 `SenseVoice`，大小写敏感会漏（2026-11-29 实测漏了）。
    ll = line.lower()
    hit = [w for w in words if w in ll]
    if not hit:
      return 0.0
    # 长词门槛 5→4：任务词短的时候（例「女声音色」只有 4 个字）凑不出两个关键词，
    # 5 字符门槛会把整件事漏掉（2026-11-29 实测：问女声一条都没列）。
    # 2026-12-21：2-gram 下要求「≥2 个不同词命中、或 1 个 ≥4 字符长词、或整条任务
    # 只切出 ≤2 个词」（极短任务如「发票」允许单词命中）——否则单字碎片噪音太多。
    long_hit = [w for w in hit if len(w) >= 4]
    if len(hit) < 2 and not long_hit and len(words) > 2:
      return 0.0
    score = len(hit) + (0.5 if long_hit else 0.0)
    if any(c in line for c in CONCLUSION):
      score += 2.5
    return score

  results = []
  for label, path, weight, quota in SOURCES:
    if path.is_file():
      files = [(path, path.name)]
    elif path.is_dir():
      files = [(f, f.name) for f in sorted(path.rglob("*.md"))
               if "备份" not in f.parts and ".tmp" not in f.parts]
      # 知识库里有决策日志的副本，内容是同一份，列出来只是重复（2026-11-29 实测）
      if label != "决策日志":
        files = [(f, n) for f, n in files if f.stem != "决策日志"]
    else:
      continue
    per_file = []
    for f, name in files:
      try:
        text = f.read_text(encoding="utf-8", errors="ignore")
      except OSError:
        continue
      for i, line in enumerate(text.split("\n"), 1):
        s = score_line(line)
        if s > 0 and line.strip():
          per_file.append((s * weight, label, name, i, line.strip()[:100]))
    per_file.sort(key=lambda x: -x[0])
    # 每源最多 3 条：2 条时 11-28 那条最关键的被 6218/6224 挤掉了（2026-11-29 实测）
    results.extend(per_file[:quota])

  results.sort(key=lambda x: -x[0])
  return results[:limit]



def cmd_pre(a: argparse.Namespace) -> int:
  """开工前三合一：recall（记忆）+ tier（档位/路线）+ selfcheck（机制一致）。

  为什么要合：`lab recall` 和 `lab tier` 每轮开工都该跑，`lab selfcheck`
  有十几组却几乎不跑——因为它慢、输出长。结果是它只有在我特意想起时才
  起作用，那跟「靠记性」没区别。

  设计约束（写死了才叫验收）：
    ① 一条命令出齐三块，总耗时 < 8 秒；
    ② selfcheck 全绿时只输出一行，有漂移才展开；
    ③ tier 的时间行保留；
    ④ 它自己必须进候选路线库（不然我会忘——「入口没开」已经栽过四次）。
    ⑤ **两天内没被用过 → 判它没通过，砍掉**（用户 2026-11-09 定：
       「一个月太久了，两天吧。这种验证式的期限不要定太久。太长了。」）
       ——验证式期限要短到还能记住，才叫验证；长到需要别人提醒就是摆设。

  依赖契约（2026-11-10 改）：
    三个子脚本一律以 **纯 JSON** 输出（recall.py --json / tier.py --json /
    selfcheck.py --json），这边只解析字段、只负责排版。
    旧的写法是「拿人读文本 + 四个正则剪」（命中 N 条 / 块首序号 / 【3】【5】 /
    共 N 处漂移）——谁改一句文案，这边就静默少一段，看起来像「这次没命中」。
    契约化之后，措辞归子脚本、排版归这里，各改各的互不影响。

  退出码：0 = 三块都正常；1 = 有块出错或机制漂移。
  """
  task = (a.task or '').strip()
  t0 = time.time()
  lab = Path(__file__).resolve()
  line = '─' * 68

  print('═' * 68)
  print(f'开工前  ·  {datetime.now().strftime("%Y-%m-%d %H:%M")}')
  print('═' * 68)
  if task:
    print(f'任务：{task}')
  else:
    print('任务：（没给任务词——只查机制一致性）')
  print()

  # ── 0. 以前写过：三个来源一起查（自动，不靠我想起来）────────────
  if task:
    pa = _prior_art_hits(task)
    if not pa:
      # 不硬凑：词太少时匹配不出来，说清楚比给一堆假的强
      print('【以前写过】（这次没查出相关历史——任务词太短时可能漏，'
            '想让我查的话多说几个关键词）')
      print()
      _log_prior_art_miss(task)
    if pa:
      print(f'【以前写过】这件事前后记过 {len(pa)} 处——先读，别直接动手：')
      for _sc, label, name, ln, txt in pa:
        where = label if label == '决策日志' else f'{label}/{name}'
        print(f'   [{where}:{ln}]  {txt[:100]}')
      print('   ↑ 里面可能已经写着结论 / 踩过的坑 / 「不用再做」。')
      print('   （三个来源都搜了：决策日志＝做过什么，知识库＝学过什么，架构文档＝机制是什么）')
      print()


  bad = 0

  # ── 1. 记忆 ─────────────────────────────────────────────
  # 2026-12-13 修：没给任务词时 recall.py 只打 help、不输出 JSON，
  # 原来照样调用 → `lab pre`（只查机制一致性）永远带两条假红。
  rec, recall_err, _ = (None, '', 0) if not task else _run_json(
      lab.with_name('recall.py'),
      [task, '--top', '6', '--body', '2', '--json'])
  if rec is None:
    if task:
      bad += 1
      print('【记忆】⚠️ ' + recall_err.strip()[:160])
    else:
      print('【记忆】（没给任务词——跳过检索；带任务词才能查）')
  else:
    terms = rec.get('terms') or []
    hits = rec.get('hits') or []
    print(f'【记忆】[RECALL] 提词 {len(terms)} 个: ' + ' / '.join(terms))
    print(f'   {rec.get("total", 0)} 条里命中 {len(hits)} 条')
    if not hits:
      print('   零命中——按新任务处理；如果确实做过类似的事，换个更具体的词再试一次。')
    for i, h in enumerate(hits, 1):
      imp = h.get('importance') or 0
      title = h.get('title') or ''
      hit_words = ' '.join(h.get('hit') or [])
      score = h.get('score')
      mid = h.get('id')
      print(f'   {i}. [{imp}/5] {title}')
      print(f'      命中: {hit_words}   分数 {score}   id {mid}')
      body = (h.get('content') or '').strip()
      if body and i <= 2:
        for ln in body.splitlines():
          print('      ' + ln.strip()[:240])
    if len(hits) > 2:
      print(f'   （命中 {len(hits)} 条全部列出；第 3 条起只给标题/命中词，读全文用 memory_search "<id>"）')
  print()

  # ── 2. 档位 + 路线 ───────────────────────────────────────
  # 同上：没给任务词时 tier.py 会 parser.error（exit 2），跳过而不是记 bad。
  tj, tier_err, _ = (None, '', 0) if not task else _run_json(
      lab.with_name('tier.py'),
      [task, '--no-assets', '--json'])
  if tj is None:
    if task:
      bad += 1
      print('【档位】⚠️ ' + tier_err.strip()[:160])
    else:
      print('【档位】（没给任务词——跳过；带任务词才能判档）')
  else:
    print(f'【档位】{tj.get("tier") or "?"}')
    opts = tj.get('opts') or []
    if opts:
      print('【路线】')
      # 2026-11-30 修：原来总共只印 40 条，一个域（如「自我体检」有 25 条）
      # 就能把配额吃光，后面的域根本露不出来。实测：查「改机制前先查现状」时
      # 「长期机制」域的 A（先盘已有机制再设计）明明命中，却因为排在第二个域
      # 之外而没显示——我以为路线库没有，其实有。
      # 改成：每域最多 8 条 + 总上限 40 + 末尾报「还有几个域没展开」。
      printed = 0
      shown_doms = 0
      for o in opts:
        if printed >= 40:
          break
        dom = o.get('domain') or '?'
        print(f'  [{dom}]')
        shown_doms += 1
        per_dom = 0
        total_rows = len(o.get('routes') or [])
        for r in (o.get('routes') or []):
          if printed >= 40 or per_dom >= 8:
            break
          code = r.get('code') or '?'
          name = r.get('name') or ''
          print(f'    {code}. {name}'[:120])
          printed += 1
          per_dom += 1
        if per_dom < total_rows:
          print(f'    … 该域还有 {total_rows - per_dom} 条，用 `lab tier "<任务>"` 看全')
      if shown_doms < len(opts):
        print(f'  （共命中 {len(opts)} 个域，只展开了前 {shown_doms} 个）')
    else:
      print('【路线】（这次没命中任何域——可能是新一类任务，该加域或补词）')
  # 2026-12-01 用户 m13962 定：候选路线库要和自己的想法配合用，不是走过场。
  # 无条件打印（降级路径上 shown_doms 没定义，放 if 里会 UnboundLocalError）
    print('候选路线是目录不是轨道：经过 ≠ 必须采纳。不采纳就写一句为什么（§0.4）。')
    print()

  # ── 3. 机制一致性 ───────────────────────────────────────
  report, sc_err, _ = _run_json(lab.parent / 'selfcheck.py', ['--json'])
  if report is None:
    bad += 1
    print('【机制】⚠️ ' + sc_err.strip()[:160])
  else:
    hard = [it for g in report for it in (g.get('items') or [])
            if not it.get('soft')]
    if hard:
      bad += 1
      print(f'【机制】⚠️ {len(hard)} 处漂移——展开：')
      for it in hard[:12]:
        kind = it.get('kind') or ''
        claim = it.get('claim') or ''
        actual = it.get('actual') or ''
        where = it.get('where') or ''
        print(f'  · {kind}')
        print(f'     说的：{claim}')
        print(f'     实际：{actual}')
        if where:
          print(f'     位置：{where}')
    else:
      print('【机制】一致（0 漂移）')

  # ── 4. 进化队列（2026-11-12 加）─────────────────────────────
  # 为什么放这儿：dsh-evolve 的候选队列我从来不主动看（`evolve_list` 46 个
  # 会话里调了 10 次，全是被动响应用户，不是自己想起来）。挂在开工检查里，
  # 是为了让它有一个必然出现的时刻，而不是再一次依赖「我记得去看」。
  try:
    ev_path = lab.parent.parent.parent / '自进化' / 'candidates.json'
    ev = json.loads(ev_path.read_text(encoding='utf-8'))
    items = ev if isinstance(ev, list) else (ev.get('candidates') or [])
    items = [i for i in items if isinstance(i, dict)]
    pend = [i for i in items if i.get('status', 'pending') == 'pending']
    if pend:
      print(f'【进化】{len(pend)} 条 pending 候选（共 {len(items)} 条）——'
            f'`lab review` 看全表，值得哪天做的挑一条')
    else:
      print(f'【进化】0 条 pending（共 {len(items)} 条，'
            f'{len([i for i in items if i.get("status") == "done"])} 已完成 / '
            f'{len([i for i in items if i.get("status") == "deferred"])} 已搁置）')
  except Exception:  # noqa: BLE001
    pass  # 队列文件不在/坏了不该拖垮开工检查

  print()
  print(line)
  print(f'耗时 {time.time() - t0:.1f}s   ·   下一步：写一行组合理由再动手'
        f'（选 A 因为…；不选 B 因为…；A 的结论让 C 不用做）')
  print('期限：两天内没被用过 → 判它没通过，砍掉（2026-11-09 用户定：验证式期限不要定太久）')
  print('流程判断：这次会改变我以后怎么做（改规则 / 工具 / 路线 / 机制）就必须走知识吸收七步；「这次没有外部知识」不是免检理由（2026-11-30 用户纠正过两次）')
  print('开工三句（2026-12-02 用户 m18010 提议 / m18015 批准）：'
        '我理解的任务是 X｜打算分 Y 步做｜验收标准是 Z')
  print('  分档：T1/T2 说三句直接干；T3/T4 说三句＋列步骤，人在场才等确认，'
        '不在场就按步骤做边做边报；只有人能验的（审美/价值/范围）先对齐再动手')
  print('  并行度（写「Y 步」时顺手答，2026-12-02 用户第二次问「怎么都不用智能体」后加的）：'
        '这几步里有没有 ≥2 步互不依赖（无先后、不改同一个文件）？')
  print('   有 → 说一句「第 a/b 步可以同时做」，再判断值不值得开 Agent Teams'
        '（形状：同时/分别/各自/独立/多文件/多仓库/≥2 个只读视角）；'
        '没有 → 明说「串行」。两个答案都合法，唯一错的是没问过就默认单干')
  return 0 if bad == 0 else 1


def cmd_claims(a: argparse.Namespace) -> int:
  """完成声明的证据对账（治 #1 形式完成）：我说的「做完了」，日志/提交/文件能不能接住。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'claims.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'date', None):
    args += ['--date', a.date]
  if getattr(a, 'file', None):
    args += ['--file', a.file]
  if getattr(a, 'all', False):
    args.append('--all')
  if getattr(a, 'chat', False):
    args.append('--chat')
    args += ['--days', str(getattr(a, 'days', 7))]
  if getattr(a, 'json', False):
    args.append('--json')
  if getattr(a, 'selftest', False):
    args.append('--selftest')
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_fact(a: argparse.Namespace) -> int:
  """事实核对（治「把记忆当事实」）：把话里的数字/路径/版本号/行号逐个验证。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'fact.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'file', None):
    args += ['--file', a.file]
  elif getattr(a, 'text', None):
    args += list(a.text)
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_since(a: argparse.Namespace) -> int:
  """算「从某天到今天」过了多久（治「说时长随口编」）。

  为什么需要这条：手算「10-20 到 11-08 多少天」很容易错，错了就倾向于编一个数。
  有 2 秒能算对的路，就不会去编。

  2026-11-08 立，用户 m14743：「你总是乱说时间，一会昨天一会前天」。
  配套规矩在 SKILL.md §0：正文里的「昨天/上周/N 个月」必须能指出数据来源，
  指不出就改写「之前」；要说具体多久，先跑这条。
  """
  import datetime as _dt
  raw = (a.date or '').strip().replace('/', '-').replace('.', '-')
  if not raw:
    print('用法：lab since 2026-10-20（也接受 10-20 / 2026/10/20）', file=sys.stderr)
    return 2
  today = _dt.date.today()
  try:
    parts = [int(x) for x in raw.split('-') if x != '']
  except ValueError:
    print(f'日期格式不对：{a.date}（要 2026-10-20 或 10-20）', file=sys.stderr)
    return 2
  try:
    if len(parts) == 3:
      start = _dt.date(*parts)
    elif len(parts) == 2:
      start = _dt.date(today.year, parts[0], parts[1])
      if start > today:                      # 只给月日且还没到 → 是去年的
        start = _dt.date(today.year - 1, parts[0], parts[1])
    else:
      raise ValueError('段数不对')
  except ValueError:
    print(f'不是合法日期：{a.date}', file=sys.stderr)
    return 2

  delta = (today - start).days
  wd = '一二三四五六日'
  if delta < 0:
    human = f'{-delta} 天后（未来日期）'
  elif delta == 0:
    human = '就是今天'
  elif delta == 1:
    human = '1 天前'
  elif delta < 14:
    human = f'{delta} 天前'
  elif delta < 60:
    w, d = divmod(delta, 7)
    human = f'{delta} 天前（{w} 周' + (f'零 {d} 天' if d else '') + '）'
  else:
    human = f'{delta} 天前（约 {round(delta / 30.44)} 个月）'
  print(f'{human}　{start.isoformat()}（周{wd[start.weekday()]}） → '
        f'{today.isoformat()}（周{wd[today.weekday()]}）')
  return 0


def cmd_asset_snapshot(a: argparse.Namespace) -> int:
    """数每类资产的文件数与体积，跟上次比 / 跟文档声称的数量比。

    2026-11-29 立：维护流程第 0 步写着「某类资产的文件数 / 体积跳变」是触发条件，
    但**没有工具真的在数**——`大肥鱼表情包/` 从 715 张掉到 38 张，流程一次没响。
    这个子命令就是让那句判据变成一次真实的数。

    两种比较：
    - **跟上次比**：掉超 20% 或少了 20 个文件 → `[LOST]`
    - **跟文档声称的数量比**：实际 < 声称 × 0.8 → `[GAP]`（第一次跑就能抓到）
    """
    from asset_snapshot import main as _as_main
    argv: list[str] = []
    if a.update:
        argv.append('--update')
    if a.json:
        argv.append('--json')
    return _as_main(argv)


def cmd_quoteaudit(a: argparse.Namespace) -> int:
  """记忆里写「用户原话：「X」」的地方，X 要能在原始消息里找到。

  为什么查记忆、不查回复：试过查回复，结构上抓不到（真错是「用户说：…」后面
  不带引号的转述，正则区分不了哪句是编的）。记忆不一样——错了会污染之后每一
  个会话，而且引号是明确引用，可以和原始消息逐字比。
  """
  import quoteaudit as _qa
  return _qa.main(['--days', str(a.days), '--limit', str(a.limit)])


def cmd_memory_backup(a: argparse.Namespace) -> int:
    """核心记忆离线备份。

    触发信号（用户说什么时跑它）：
      「备份记忆」「备份一下记忆」「记忆备份」「把你那个记忆存一份」

    为什么要有：`~/.dsh/memory/` 在 C 盘（Disk1），工作区在 E 盘（Disk0）——
    **两块不同物理 SSD**，所以拷到 E 盘是真实的冗余，不是同盘复制。
    用户 2026-11-28 明确：**这部分核心隐私绝不上网**（连私有仓库也不传），
    所以它的备份路径只能是本地。

    验收标准（不是退出码 0）：
      每个文件都做 sha256 比对，`[OK]` 才算过；任何一个 `[MISMATCH]` 就报 fail。

    边界：只保证「本机有两份」，不保证「另一台电脑能读到」——那是便携包（tools/portable）的事。
    """
    from pathlib import Path as _P
    import hashlib as _hl
    import shutil as _sh
    import datetime as _dt

    src_dir = _P.home() / '.dsh' / 'memory'
    dst_dir = _P(a.to)
    files = ['memories.json', 'user.md', 'identity.md']

    def _sha(p: _P) -> str:
        h = _hl.sha256()
        with open(p, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()

    if a.list:
        print(f'备份目录：{dst_dir}')
        if not dst_dir.exists():
            print('  （还没有备份过）')
            return 0
        for fn in files:
            p = dst_dir / fn
            if p.exists():
                mt = _dt.datetime.fromtimestamp(p.stat().st_mtime)
                age = (_dt.datetime.now() - mt).total_seconds() / 3600
                print(f'  {fn:16s} {p.stat().st_size:>9,} B  源文件改于 {mt:%Y-%m-%d %H:%M}（{age:.1f} 小时前）')
            else:
                print(f'  {fn:16s} 缺失')
        return 0

    print(f'源目录：{src_dir}')
    print(f'备份到：{dst_dir}')
    if a.dry:
        print('[DRY] 只报告，不写文件')
    else:
        dst_dir.mkdir(parents=True, exist_ok=True)

    bad = 0
    for fn in files:
        sp = src_dir / fn
        if not sp.exists():
            print(f'[SKIP] 源里没有 {fn}')
            continue
        if a.dry:
            print(f'[DRY] 会复制 {fn} ({sp.stat().st_size:,} B)')
            continue
        dp = dst_dir / fn
        _sh.copy2(sp, dp)
        ha, hb = _sha(sp), _sha(dp)
        if ha == hb:
            print(f'[OK]   {fn:16s} {dp.stat().st_size:>9,} B  sha256={hb[:16]}')
        else:
            print(f'[MISMATCH] {fn}  源={ha[:16]} 备份={hb[:16]}')
            bad += 1

    if not a.dry:
        info = dst_dir / 'BACKUP-INFO.txt'
        lines = [
            '大肥鱼核心记忆 · 离线备份（不联网）',
            f'备份时间：{_dt.datetime.now():%Y-%m-%d %H:%M:%S}',
            f'源目录：{src_dir}',
            '用途：C 盘(Disk1) 与 E 盘(Disk0) 是两块不同物理 SSD，互为冗余',
            r'恢复：把这三个文件拷回 C:\Users\<user>\.dsh\memory' + '\\',
            '说明：此目录不参与任何联网同步（用户 2026-11-28 明确要求核心隐私不上网）',
        ]
        info.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
        print(f'\n清单已更新：{info}')

    if bad:
        print(f'\n[FAIL] {bad} 个文件校验不一致——这次备份不能算成功')
        return 1
    if not a.dry:
        print('\n[OK] 备份完成（每个文件都过了 sha256 比对）')
    return 0


def cmd_asr(a: argparse.Namespace) -> int:
  r"""本地语音转文字：sherpa-onnx + SenseVoice-Small，离线、免费、不联网。

  触发信号：拿到视频/音频但只有画面没有文字——**讲解类视频的信息主要在语音里**，
  抽帧 OCR 只能读到画面上的字（2026-11-29 实测：83 秒视频抽 34 帧 OCR 出 315 行，
  大部分是重复标题；ASR 一遍出 478 字完整口播）。

  为什么是 SenseVoice 不是 Whisper：中文 CER 7.81% ＜ Paraformer-Large 10.18%
  ＜ Whisper-large-v3 20.02%；int8 模型只有 235 MB，不需要 PyTorch/CUDA。

  模型位置 D:\work\tools\asr\sensevoice\（model.int8.onnx + tokens.txt）。
  实测 RTF 0.048（83.89 秒音频解码 4.04 秒，约 21 倍实时）。
  """
  import subprocess
  import sys as _sys
  script = os.path.join(ROOT, 'tools', 'asr', 'asr.py')
  if not os.path.exists(script):
    print(f'[FAIL:执行失败] 找不到 {script}')
    return 1
  cmd = [_sys.executable, script, a.audio, '--threads', str(a.threads)]
  if a.json:
    cmd.append('--json')
  return subprocess.call(cmd)


def cmd_npmchart(a: argparse.Namespace) -> int:
  r"""npm 包下载量折线图：每日 + 累计双图，自包含 HTML。

  触发信号：用户问「这几个包有多少人下」「下载量怎么样」——不要口头报数字，
  先出图（每日曲线能看出峰值是不是发布日，累计曲线能看出增长是台阶还是斜坡）。

  判据（2026-11-27 教训）：永远按天拉曲线，不用「总数 ÷ 天数」。平均数会把
  「两个发布日占 75%、其余 16 天是 0」抹成「每天 78 次」，那是假的。
  """
  import npmchart
  saved = npmchart.PKGS
  if a.packages:
    palette = ["#4C8DFF", "#9B6BFF", "#FF8A4C", "#3BC9A0", "#E85D75"]
    npmchart.PKGS = [(p, p.split("/")[-1], palette[i % len(palette)])
                      for i, p in enumerate(a.packages)]
  try:
    npmchart.render(a.days, a.out)
  finally:
    npmchart.PKGS = saved
  return 0


def cmd_trash(a: argparse.Namespace) -> int:
  r"""删除的唯一入口：默认移进回收站，--forever 才永久删。

  2026-11-28 立。用户 2026-11-12 定过「以后删除都删进回收站里面」，
  而我在 2026-11-28 清理 396 帧截图时用 `rm -rf` 直接永久删，用户
  打开回收站看不到才问出来。根因不是不知道，是 `rm` 在手顺路径上。

  设计：默认动作是安全的那一侧，危险动作要多敲 `--forever`。

  实现走 Windows 原生回收站（Microsoft.VisualBasic.FileIO.FileSystem
  的 SendToRecycleBin）。路径与名字经环境变量传给 PowerShell，不拼引号。

  验收标准：删完去回收站里按名字找，找得到才算成功——退出码 0 不算。
  """
  import os as _os
  import subprocess as _sp

  PS_DELETE = "Add-Type -AssemblyName Microsoft.VisualBasic; $t = $env:LAB_TRASH_TARGET; if (Test-Path -LiteralPath $t -PathType Container) { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($t, 'OnlyErrorDialogs', 'SendToRecycleBin') } else { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($t, 'OnlyErrorDialogs', 'SendToRecycleBin') }; Write-Output 'DELETED'"
  PS_PURGE = "if (Test-Path -LiteralPath $env:LAB_TRASH_TARGET -PathType Container) { Remove-Item -LiteralPath $env:LAB_TRASH_TARGET -Recurse -Force } else { Remove-Item -LiteralPath $env:LAB_TRASH_TARGET -Force }; Write-Output 'PURGED'"
  PS_CHECK = "$shell = New-Object -ComObject Shell.Application; $rb = $shell.Namespace(10); $n = 0; foreach ($i in $rb.Items()) { if ($i.Name -eq $env:LAB_TRASH_NAME) { $n = $n + 1 } }; Write-Output ('HITS=' + $n)"

  forever = bool(getattr(a, 'forever', False))
  dry = bool(getattr(a, 'dry', False))
  targets = list(getattr(a, 'paths', []) or [])
  if not targets:
    return _fail(2, '没有给路径')

  home = Path.home()
  forbidden_exact = set()
  for d in ('C:/', 'D:/', 'E:/', 'F:/', 'G:/'):
    forbidden_exact.add(Path(d))
  try:
    forbidden_exact.add(ROOT.resolve())
    forbidden_exact.add(home.resolve())
  except Exception:  # noqa: BLE001
    pass
  forbidden_prefix = []
  for x in (home / '.dsh', home / '.config', home / '.ssh', ROOT / '.git'):
    try:
      forbidden_prefix.append(str(x.resolve()).lower() + _os.sep)
    except Exception:  # noqa: BLE001
      pass

  plan = []
  for raw in targets:
    if '..' in Path(str(raw)).parts:
      return _fail(1, '拒绝：路径里含 `..`（先自己解析清楚再传）: ' + str(raw))
    try:
      p = Path(raw).resolve()
    except Exception:  # noqa: BLE001
      return _fail(1, '路径解析失败: ' + str(raw))
    if any(p == x for x in forbidden_exact):
      return _fail(1, '拒绝：这是根目录或工作区根，不能删: ' + str(p))
    ps_path = str(p).lower() + _os.sep
    if any(ps_path.startswith(x) for x in forbidden_prefix):
      return _fail(1, '拒绝：这是配置/依赖/仓库元数据目录: ' + str(p))
    if p.name == '.git':
      return _fail(1, '拒绝：这是 git 元数据目录: ' + str(p))
    if not p.exists():
      return _fail(1, '不存在: ' + str(p))

    if p.is_dir():
      n_files = 0
      total = 0
      for root, _dirs, files in _os.walk(p):
        for fn in files:
          n_files += 1
          try:
            total += _os.path.getsize(_os.path.join(root, fn))
          except OSError:
            pass
      plan.append((p, True, n_files, total))
    else:
      try:
        size = p.stat().st_size
      except OSError:
        size = 0
      plan.append((p, False, 1, size))

  verb = '会删' if dry else '删除'
  mode = '永久' if forever else '进回收站'
  print(verb + ' ' + str(len(plan)) + ' 项（' + mode + '）：')
  for p, is_dir, n, total in plan:
    kind = '目录' if is_dir else '文件'
    print('  [' + kind + '] ' + str(p))
    print('         ' + str(n) + ' 个文件 / ' + format(total / 1048576, '.2f') + ' MB')
  if dry:
    print('（--dry：什么都没动）')
    return 0

  # 2026-12-02：本机各卷回收站配额只有 2-26 MB（BitBucket\Volume\MaxCapacity 实测），
  # 超过配额的 SendToRecycleBin 会被 Windows **静默永久删除**、回收站里查不到。
  # 事故：把 43 GB 的 ComfyUI/models 移入回收站，实际被永久删除，我据此向用户
  # 说「躺在回收站里、空间没腾出来」，被用户当场推翻（E 盘可用 201.8 GB）。
  # 所以这里用保守阈值拦住：>128 MB 默认拒绝，要真删必须显式 --forever。
  if not forever:
    big = [(p, n, total) for p, is_dir, n, total in plan if total > 128 * 1048576]
    if big:
      for p, n, total in big:
        print('[拒绝] ' + str(p) + '：' + format(total / 1048576, '.1f') + ' MB，超过回收站安全阈值 128 MB')
      print('[为什么] 本机回收站每卷配额只有 2-26 MB，超配额的对象会被 Windows 静默永久删除，')
      print('         回收站里查不到（2026-12-02 43 GB 实测）。')
      print('[怎么删] 确认副本已核对后，用 --forever 显式永久删除。')
      return _fail(1, '目标超过回收站安全阈值，已拒绝（避免静默永久删除）')

  def _ps(script, env_extra):
    env = dict(_os.environ)
    env.update(env_extra)
    env['PYTHONIOENCODING'] = 'utf-8'
    try:
      r = _sp.run(
        ['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        env=env, timeout=120,
      )
      return r.returncode, (r.stdout or '') + (r.stderr or '')
    except Exception as e:  # noqa: BLE001
      return 1, type(e).__name__ + ': ' + str(e)

  bad = 0
  for p, is_dir, n, total in plan:
    if forever:
      rc, out = _ps(PS_PURGE, {'LAB_TRASH_TARGET': str(p)})
      if rc == 0 and 'PURGED' in out and not p.exists():
        print('[OK] 已永久删除: ' + str(p))
      else:
        print('[FAIL] 永久删除失败: ' + str(p) + '\n       ' + out.strip()[:300])
        bad += 1
      continue

    rc, out = _ps(PS_DELETE, {'LAB_TRASH_TARGET': str(p)})
    if rc != 0 or 'DELETED' not in out:
      print('[FAIL] 移入回收站失败: ' + str(p) + '\n       ' + out.strip()[:300])
      bad += 1
      continue

    # 主证据是「原路径不存在了」——这是硬事实。
    # 回收站里查不到只当佐证缺失，不判 FAIL：2026-11-30 实测（用户 m10857 授权改）
    # Shell.Application.Namespace(10) 的 $i.Name 对同名文件会变形（xxx (2).py），
    # 且刚移入时索引可能滞后；原来 hits==0 直接报 FAIL，导致「清成功了还报错」，
    # 让我以为没清干净——结果对、报告错，比不报更糟。
    _rc2, out2 = _ps(PS_CHECK, {'LAB_TRASH_NAME': p.name})
    m = re.search(r'HITS=(\d+)', out2 or '')
    hits = int(m.group(1)) if m else -1
    if p.exists():
      print('[FAIL] 报成功但原路径还在: ' + str(p))
      bad += 1
    elif hits > 0:
      print('[OK] 已移入回收站: ' + p.name + '（回收站中匹配到 ' + str(hits) + ' 项）')
    elif hits == 0:
      print('[OK] 已移走: ' + p.name
            + '（原路径已不存在；回收站索引没查到同名项，多半是同名冲突或索引滞后）')
    else:
      print('[OK] 已移走: ' + p.name
            + '（原路径已不存在；回收站查询失败，无法佐证）')

  return 1 if bad else 0


def cmd_now(a: argparse.Namespace) -> int:
  """报当前本地时间；带 --since 时算出「距那个时刻多久」。

  2026-11-09 立，用户 m17083 原话：「那做一次闸，每次回答时间之类的问题
  的时候，必须看一眼本地时间与上一轮对话的时间可以吗？……把时间准确确认
  这件事做好罢了。」

  为什么要有它：我 2026-11-09 把 11 分钟前说成「昨天」，那是同一个下午。
  11-06 的整改挂在 RULE_SIGNALS，只检查「用户消息里有没有时间词」，
  挂不到我的输出——所以那条规则一次都没拦住过我。这个命令是**说时间词
  之前必须跑的那一眼**：不跑，我手上就没有任何时间锚点。
  """
  import datetime as _dt
  now = _dt.datetime.now()
  wd = '一二三四五六日'
  print(f'现在 {now:%Y-%m-%d %H:%M:%S}（周{wd[now.weekday()]}）')
  # 档位行（复用 tier.now_line：周末/高峰/距下一个价档边界还有多久）
  try:
    sys.path.insert(0, str(ROOT / 'tools' / 'lab'))
    import tier as _tier  # noqa: PLC0415
    print('  ' + _tier.now_line())
  except Exception:  # noqa: BLE001
    pass
  raw = (getattr(a, 'since', '') or '').strip()
  if not raw:
    return 0
  try:
    t = _dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
    if t.tzinfo is not None:
      t = t.astimezone().replace(tzinfo=None)
  except Exception:  # noqa: BLE001
    print(f'--since 的格式不对：{raw}（要 2026-11-09T13:52 或 2026-11-09 13:52）',
          file=sys.stderr)
    return 2
  sec = int((now - t).total_seconds())
  if sec < 0:
    human = f'{-sec} 秒后（未来）'
  elif sec < 60:
    human = f'{sec} 秒前'
  elif sec < 3600:
    human = f'{sec // 60} 分钟前'
  elif sec < 86400:
    h, m = divmod(sec // 60, 60)
    human = f'{h} 小时 {m} 分钟前' if m else f'{h} 小时前'
  else:
    human = f'{sec // 86400} 天前'
  print(f'  距 {t:%Y-%m-%d %H:%M} 是 **{human}**')
  return 0


def cmd_balance(a: argparse.Namespace) -> int:
  """查 DeepSeek 余额 + 今日花费估算。抄自 dsh-balance-tracker，改成 CLI 不需要插件。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'balance.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'json', False):
    args.append('--json')
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_snapshot(a: argparse.Namespace) -> int:
  """文件快照。抄自 dsh-local-devkit 的 CheckpointStore——它能自动快照是因为挂了
  tools/execute 钩子；我拿不到钩子，所以只能手动拍，但存储/恢复逻辑一样。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'snapshot.py'
  cmd = a.snap_cmd
  args = [sys.executable, str(script), cmd]
  if cmd in ('now', 'undo'):
    args.append(a.path)
  elif cmd == 'restore':
    args.append(a.id)
  elif cmd == 'list':
    p = getattr(a, 'path', None)
    if p:
      args += ['--path', p]
    if getattr(a, 'limit', None):
      args += ['--limit', str(a.limit)]
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_encoding(a: argparse.Namespace) -> int:
  """判编码 / 解码 / 修乱码。抄自 dsh-encoding 的零依赖判据。
  治的是「Get-Content 按 GBK 解 UTF-8 → 我误判数据坏了」。"""
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'encoding.py'
  args = [sys.executable, str(script)] + list(getattr(a, 'rest', []) or [])
  if not args[2:]:
    print('用法: lab encoding {detect|read|fix} ...', file=sys.stderr)
    return 2
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_sessions(a: argparse.Namespace) -> int:
  """会话管理：列清单 / 读原文 / 搜索。治「想找 3 天前那次对话，翻了半天」。

  能力本来是有的（session_grep.py 早就写好了），缺的是**看得见的入口**——
  记不住关键词时，只有清单能救我。
  """
  import subprocess as _sp
  script = ROOT / 'tools' / 'lab' / 'session_grep.py'
  args = [sys.executable, str(script)]
  if getattr(a, 'stats', False):
    args.append('--stats')
  elif getattr(a, 'show', None):
    args += ['--show', a.show]
    if getattr(a, 'head', False):
      args.append('--head')
    if getattr(a, 'context', None) is not None:
      args += ['--context', str(a.context), '--before', str(getattr(a, 'before', 1))]
    args += ['--limit', str(a.limit)]
  elif getattr(a, 'list', False) or not (a.keywords or []):
    args.append('--list')
    if a.days:
      args += ['--days', str(a.days)]
    if a.limit:
      args += ['--limit', str(a.limit)]
  else:
    args += list(a.keywords)
    if getattr(a, 'all', False):
      args.append('--all')
    args += ['--limit', str(a.limit)]
    if a.days:
      args += ['--days', str(a.days)]
  r = _sp.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
  if r.stdout:
    print(r.stdout, end='')
  if r.stderr:
    print(r.stderr, file=sys.stderr, end='')
  return r.returncode


def cmd_lint(a: argparse.Namespace) -> int:
  """文档排版检查：用户 2026-11-03 给的排版五律里可机器判的那几条。

  只提示不阻断：lint 想解决的是「人读不下去」，如果拦下来，
  就会变成「为了过检查而改文档」，那就反了——同 lab commit 里的自检。
  """
  targets = [Path(p) for p in (a.path or [])] or [
    ROOT / 'dsh-workflow-skill' / 'skills' / 'workflow' / 'SKILL.md',
    DECISION_LOG,
  ]
  total = 0
  missing = 0
  for p in targets:
    if not p.is_file():
      print(f'[FAIL:参数] 找不到：{p}')
      missing += 1
      continue
    text = p.read_text(encoding='utf-8', errors='replace')
    lines = text.splitlines()
    warns: list[tuple[int, str]] = []

    in_code = False
    for i, ln in enumerate(lines, 1):
      if ln.strip().startswith('```'):
        in_code = not in_code
        continue
      if in_code:
        continue
      m = re.match(r'^(#{1,6})\s+(.*)$', ln)
      if m:
        title = m.group(2).strip()
        # 带编号 / 日期 / 括号的标题是结构性标题，长短是必要的，不算问题
        structural = bool(re.match(r'^(?:§?[\d.]+|[①-⑳])', title)) or bool(re.search(r'\d{4}-\d{2}', title)) or ('（' in title or '(' in title)
        if not structural and len(title) > a.max_title:
          warns.append((i, f'小标题 {len(title)} 字（>{a.max_title}）：{title}'))
        continue
      body = ln.strip()
      if (not body or body.startswith(('|', '-', '*', '>'))
          or re.match(r'^\d+[.)]\s', body)):
        continue
      # 只数分号：顿号「、」多是并列列举，不是多事实
      n = body.count('；')
      if n >= a.max_facts:
        warns.append((i, f'一行 {n} 个「；」，事实挤在一起'))
      if len(ln) > a.max_line:
        warns.append((i, f'{len(ln)} 字（>{a.max_line}）'))

    run = 0
    run_start = 0
    for i, ln in enumerate(lines, 1):
      s = ln.strip()
      if (not s or s.startswith(('#', '-', '*', '|', '>', '```'))
          or re.match(r'^\d+[.)]\s', s)):
        run = 0
        continue
      if run == 0:
        run_start = i
      run += 1
      if run == a.max_para:
        warns.append((run_start, f'从 {run_start} 行起连续 {a.max_para} 行无留白（能列表就别写成段落）'))
        run = 0

    if not warns:
      print(f'[OK]   {p.name}：{len(lines)} 行，没查出排版问题')
    else:
      warns.sort()
      print(f'[WARN] {p.name}：{len(lines)} 行，{len(warns)} 处读起来费劲')
      for i, w in warns[:30]:
        print(f'   第 {i} 行  {w}')
      if len(warns) > 30:
        print(f'   …还有 {len(warns) - 30} 处')
      total += len(warns)

  if missing:
    return 2
  if total and a.strict:
    return 1
  return 0


def main(argv=None) -> int:
  argv = list(argv if argv is not None else sys.argv[1:])
  if not argv or argv[0] in ('--help', '-h', 'help', '--all'):
    _print_help(build_parser(), core_only=('--all' not in argv))
    return 0
  args = build_parser().parse_args(argv)
  _record_call(args)
  return args.func(args)


if __name__ == '__main__':
  sys.exit(main())
