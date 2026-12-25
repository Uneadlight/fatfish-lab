# tools/lab

把「每遇到一次就写一个一次性脚本」改成「每遇到一类就收成一个子命令」。

## 为什么有这个目录

2026-10-31 清点 `tools/gh-login/`：

| 事实 | 数字 |
|---|---|
| 积压的一次性文件 | **68 个**（63 脚本 + 5 数据） |
| 其中「往决策日志追加一段」 | 6 个，做同一件事 |
| 其中「读 app.asar」 | 4 个，做同一件事 |
| 每条命令里手写的 Python 解释器路径 | **106 字符** |
| `$env:PYTHONIOENCODING='utf-8'` 出现次数 | **100+（搜索打满上限）** |

正式工具只有 4 个（`ghctl.py`、`gh_api.py`、`github_device_login.py`、`push_fork.py`）。

**判断标准**：一次性脚本解决「这一次」，工具解决「这一类」。会不会再跑第二次，是唯一的分界线。

## 装在哪

两个 `.cmd` 放在 `~\.local\bin\`（这个目录**本来就在用户 PATH 里**，ruff 和 uv 也装在这儿）。

| 命令 | 作用 |
|---|---|
| `py <脚本> [参数...]` | 用 DSH runtime python 跑，自动 `PYTHONIOENCODING=utf-8` |
| `lab <子命令>` | 工作区小工具集合 |

切项目 venv：

```powershell
$env:PYEXE = 'D:\work\repos\ollama-python\.venv\Scripts\python.exe'
py -m pytest -q
Remove-Item Env:PYEXE
```

不设 `PYEXE` 时用 DSH runtime python。

## lab 子命令

### `lab log` —— 决策日志追加（替代 6 个 `_log_*.py`）

```powershell
# 从文件读正文（推荐：正文含中文，走文件不会有命令行编码问题）
lab log --mark "2026-11-01 09:0x" --title "标题" --body-file body.md

# 只看最后几段
lab log --tail 3

# 只打印不写
lab log --mark "..." --title "..." --body-file body.md --dry
```

- `--mark` 是**幂等依据**：日志里已有这个字符串就直接 `SKIP`，不会重复写。
- 正文缺 `**做了什么**` / `**为什么**` / `**取舍**` / `**教训**` 时给 `[WARN]`，但不阻止写入。
- 写入用 append 模式，不会读改写整份文件。

**要不要写这一条？三条判据**（借 `domain-modeling` 的 ADR 门，三条**都**满足才写，缺一条就跳过）：

1. **难逆转**——改主意时成本真的不小（改配置能回滚的不算）
2. **无上下文会困惑**——未来的读者（或我自己）看到会问「为什么当初这么做」
3. **真取舍**——确实有别的选择，我是为具体理由选了它（「只有一种做法」不算）

**边界**（2026-11-17 查证后的结论）：这三条是**过滤噪音**用的，不是砍日志用的——本库现有 170 段，很多是「当天做了什么 + 为什么」的流水账，**对复盘仍有用**（`lab log --tail` 是我回看「那天为什么这么定」的唯一入口）。所以：**难逆转 / 会困惑但只踩一次坑的 → 可以写**；**纯进度汇报（「改了 5 个文件」）→ 不写，那在对话和 commit message 里**。

### `lab stage` —— 按清单发布到公开仓库（脱敏 + 凭证扫描）

```powershell
lab stage --dry          # 先看会拷哪些、扫描命中什么
lab stage                # 真拷
```

- 清单在 `release-plan.txt`，一行 `源路径 -> 目标路径`。
- **`tools/lab/` 下的脚本不用写进清单**（2026-11-04 起）：`stage` 自动扫 `*.py`/`*.json` 补到 `07-tools/`，`_` 开头（一次性）和 `test_` 开头（测试）跳过；清单里已经写了的按 `resolve()` 去重。加工具新文件后不用再手改清单，`--no-auto` 可关掉自动补。
- 三层脱敏（`~`→`%USERPROFILE%`、`D:\work`→`D:\work`、主机名→`<host>`，顺序敏感）。
- 8 类凭证正则扫描，**命中非 0 就 `[STOP]` 不许发布**。扫描时豁免含 `re.compile(` 的行，否则扫描器自己抓自己。

### `lab find <名字>` —— 四层同时搜，治「我没搜到 = 不存在」

```bash
lab find 01-lowlevel      # 上午我说「这个目录我一个都没有」，它会在第 2 层命中
lab find "tests.yml"      # 下午我说「仓库没有 CI」，它会在第 3 层（.github）命中
```

四层固定不变：①工作区根（不含 `repos/`，不跳隐藏）②`repos/` 下每个 git 克隆 ③含隐藏目录（`.github` / `.dsh` 这类）④DSH profile。

**判据**：只有四层全空，它才打印「可以下不存在的结论」。任一层命中就打印「不许说不存在」。

为什么要有这条命令：2026-11-28 我连续两次把「我在某一层没搜到」当成「不存在」——上午说清单里 11 个目录都没有（其实在 `repos/dafeiyu-lab/`），下午说仓库没有 CI（其实在 `.github/workflows/tests.yml`）。**把「要搜哪几层」固化成命令，比提醒自己「搜全一点」可靠。**

### `lab asar` —— 读 `app.asar`（替代 4 个 `_asar_*.cjs`）

```powershell
lab asar list session        # 列出名字含 session 的包
lab asar desc worktree       # 带 description
lab asar read 'dsh/node_modules/@deepseek-ai/dsh-experimental-session-search/package.json' --max 0
```

- 不解包，按 header 里的 offset/size 直接读。
- asar 头格式：offset 0/4/8/12 四个 uint32，`jsonSize` 在 offset 12，JSON 从 **16** 起，数据区起点 `16 + jsonSize` 再按 4 字节对齐。
  **之前的 4 个脚本里有一个算错了偏移**（`16 + headerSize - jsonSize`），吐了 14KB 垃圾后 `SyntaxError`。

### `lab ci` —— 查某个 commit 的 CI 状态（替代 `_check_ci.py`）

```powershell
lab ci                   # 查 HEAD
lab ci 57456d0           # 查指定 commit
lab ci --wait 20         # 先等 20 秒让 CI 起来
lab ci --repo owner/name # 换仓库
```

退出码：`0` 全过 / `1` 有失败 / `2` 还有没跑完的（方便脚本判断）。

### `lab plugins` —— 列已装插件的元数据（替代 `_plugin_meta.py`）

```powershell
lab plugins
```

三列：版本、是否有客户端 bundle（`Y`/`-`）、描述。**`MISSING` 表示 package.json 里声明了但 node_modules 里没有**——这个正是环境坏掉的第一信号。

### `lab outdated` —— 查第三方插件有没有新版（只报不升）

```powershell
lab outdated                       # 全部第三方包：当前 vs npm 最新
lab outdated --json                # 机读
lab outdated --profile <目录>      # 换一个 profile
```

五列：包名、当前版本（读 `node_modules/<pkg>/package.json`）、npm 最新版（读 `registry.npmmirror.com/<pkg>/latest`，不起子进程）、差距（`major`/`minor`/`patch`/`-`）、判定。

**跳过谁**：`deploy.py` 的 `SELF_BUILT`（自研，从源码里正则抠出来，不扫目录）+ `@local/*` + `PINNED_PKGS`（`dsh-context` 用户 2026-11-18 定「已停更，够用」）。

### `lab pluginsync` —— 自研插件版本 vs 发布仓库快照（只列差异不改）

```powershell
lab pluginsync                     # 默认快照目录 repos/dafeiyu-lab/09-plugins
lab pluginsync --json              # 机读
lab pluginsync --check             # 有差异退 1（给 wrap / CI 用）
```

按 `deploy.py` 的 `SELF_BUILT` 顺序，把源码 `package.json` 的 version 和快照 `09-plugins/<目录>/package.json` 的 version 并排列出，判五态：**一致 / 快照落后 / 快照缺失 / 源码缺失 / 两边都缺**；另列「孤儿快照」（快照里有、`SELF_BUILT` 没有，如 `dsh-papers-panel`）。

**只列不改**：同步要过 `lab stage`（脱敏 + 安全扫描）和用户认可，自动拷过去等于绕过这两个闸门。默认退 0（只报告），`--check` 才在有差异时退 1。

**判据不是「有更新就跟」**——脚本末尾会印一句「先看更新内容，评估对我有没有用，再决定」。大版本先读 CHANGELOG；小版本一般可升；补丁风险最低。查不到的（非 npm 公开包）标「可能不是 npm 公开包（HTTP 404）」，不是错误。

### `lab issue` —— 看 / 评论 / 关 issue（替代 `_close_issue2.py` 这类）

```powershell
lab issue 2                                        # 看
lab issue 2 --comment-file comment.md              # 评论
lab issue 2 --comment-file comment.md --close      # 评论并关闭
```

### `lab journal` —— 先落盘再执行留下的动作记录

`lab stage` 会在动发布仓库之前先记一条 `start`，成功记 `done`，扫描拦下记 `aborted`。中途崩了就会留下「有 start 没 done」。

```powershell
lab journal            # 最近 20 条，标出未完成的动作
lab journal --limit 0  # 全部
```

```
2026-11-02 07:07:25  stage.start       files=16
2026-11-02 07:07:25  stage.done        files=16

[AUDIT] 没有未完成的动作
```

有未完成的会返回退出码 1，并打印「上次可能中途崩了，核对现场再重跑」。

**`--dry` 不写记录**——试跑不该留痕。

### `lab observe` —— 只记录「我会做什么」，不执行

来源：`dsh-superagent-prototype` 的 observe 档。我一直在「直接做+事后汇报」和「先问一句」之间二选一，中间那档从来没实现过。

```powershell
lab observe add --kind cleanup --what "把 gh-login 剩下的 _* 收编" --why "同类已收编过" --estimate "15 分钟"
lab observe list
lab observe ack --id 1102-070818-cleanup
lab observe promote --kind cleanup        # 需要连续 3 条被认可
lab observe demote --kind cleanup --reason "..."   # 一次误执行就退回
lab observe stamp                         # 看当前规则版本
```

三条自制门槛（原文没写死，我补的）：

1. **升级**：同一类连续 `PROMOTE_AFTER = 3` 条被认可、零误执行，才能 `promote` 到 auto
2. **降级**：auto 下一次误执行就 `demote` 回 observe，**误执行计数不清零**——想再升必须先查清那次为什么错
3. **记录字段**：每条带 `policy` 版本（`SKILL.md+memories.json@<sha256 前 8 位>`）。规则一变哈希就变，旧的 "would accept" 能看出是旧规则下的

数据落在 `自进化/observe.jsonl` 与 `observe-mode.json`。

### `lab commit` —— 提交并推送（替代 5 个 `_commit_*.py` / `_push.py`）
- `lab commit` 加了两道出口闸（2026-11-29）：动了知识资产（`tools/lab/`、`dsh-workflow-skill/`、`tools/asr/` 等）必须回答「知识吸收走了吗」——走过加 `--absorb-done`，没走加 `--skip-absorb "<原因>"`（原因会打印留痕）。**只保证不静默漏掉，判断不了走得对不对。**

来源：2026-11-02 那天光"上传到仓库"就手写了 5 个一次性脚本，每个都在重填同样四个坑。

```powershell
lab commit -m "docs: 补 lab commit 说明" --repo D:\work\repos\dafeiyu-lab
lab commit --msg-file msg.txt --files a.py b.py --no-push
lab commit -m "..." --all --dry          # 只看会提交什么
```

它一次绕开四个坑：

1. **中文 message**——写临时文件 + `git -c i18n.commitEncoding=utf-8 commit -F`，提交后回读 `git log -1 --pretty=%B` 比对首行，对不上就报错（不看终端长相）
2. **token 不落盘**——走 `http.extraheader`，`.git/config` 里没有凭据
3. **只对临时性失败重试**——连接重置/超时/HTTP 5xx 才重试，认证失败/非快进立即报错
4. **暂存区为空不等于做完了**——先问 `git rev-list --count @{u}..HEAD`，有未推送提交就跳过提交直接推送

**退避是 2/5/10/20 秒（约 37 秒），不是 2/4/8。** 这是第一次真用就撞出来的：原配置三次共 14 秒，连挂三次报 `Failed to connect to github.com:443 after 21065 ms`，隔一分钟手动重推就成功了——**「临时性」不等于「几十秒内会好」**，网络抖动恢复常在 30–60 秒量级。改成 37 秒窗口后同样的网络状况下第 3 次（退避 10s）就推成功了。

#### 提交说明的排版自检（2026-11-03 加，只提示不阻断）

```text
[lint] 提交说明有几处读起来费劲（只提示，不阻断）：
   · 首行 90 字，超过 72（git log 会被截断）
   · 有一段连续 6 行以上没留白，读起来会挤
   → 觉得无所谓就继续；下次不想看到加 --no-lint
```

**为什么只提示不拦**：lint 要解决的是「人读不下去」，一旦拦下来就会变成「为了过检查而改文档」，那就反了。所以这里只挑两种最硬的毛病——首行 >72 字、连续 6 行以上没留白；不评判文风。

**跳过**：`--no-lint`。

#### 未跟踪文件会拦下来（2026-11-02 真事故之后加的）

**默认模式遇到未跟踪文件会直接 `[FAIL:用途错误]`，不管暂存区是不是空的。**

起因：发 `lab ocr` 那天，`lab stage` 拷了 20 个文件进发布仓库，`lab commit` 只提交了 **2 个**——新写的 `07-tools/ocr_run.py` 因为是未跟踪文件（默认 `git add -u` 不含新文件）没进提交，而 `lab.py` 已经在 import 它。**远端直接断**，靠验证才发现，补了 `7be5e4e` 才修好。

所以现在三种情况要分清：

| 你想要的 | 用哪个 |
|---|---|
| 提交全部改动（含新文件） | `--all` |
| 只提交指定的几个文件 | `--files <路径…>` |
| 本来就不该进版本库的 | 加进 `.gitignore`，不算未跟踪 |

**`lab stage` 之后请用 `--all`** —— stage 会把新文件拷进发布仓库，默认模式会拦住你。

判据不是"暂存区空不空"，是**"这次提交会漏掉什么"**——空的时候要查，不空的时候更要查。

### `lab reconcile` —— 记录对账：日志 / 账本 / git 摆在一起

来源：2026-11-02 想明白的一件事——**我的记录之间从来不对话**。记忆库和日志、日志和账本、工具和工具，每一块都挺真，合起来还是个单点。

```powershell
lab reconcile                    # 对全部日志
lab reconcile --days 3           # 只看最近 3 天
lab reconcile --selftest         # 先证明检查抓得到
lab reconcile --md report.md     # 另存
```

**它做的不是「自动判错」。** 三份记录对不上，绝大多数情况不是"有一个错了"，是"有一个没解释"。所以输出是一张表：

| 类 | 检查 | 不匹配时该补什么 |
|---|---|---|
| A | 日志明确写着的提交号，在登记的仓库里都找不到 | 号记错了 / 提交在没登记的仓库 |
| B | 日志把某提交记在 X 日，git 显示是 Y 日 | 当天写日志、事是前一天做的？还是时间写错？ |
| C | 某天日志很活跃，账本却没数据 / 花 0 元 | 纯本地活（正常）？还是账本缺了？ |

**不许自动改任何东西，只报告。** 改不改是人的判断。

**为什么必须有 `--selftest`**：按 SKILL.md 第 15 条，一个永远返回 OK 的判据不是判据，是装饰。自检造三种假差异（假提交号 / 2020 年的日志里写 2026 年的提交 / 3 段日志但账本没这天），跑一遍看抓不抓得到——三种都抓到才算数。

**第一版的三次翻车**（都是真问题，不是代码写错）：
1. 把 `safe_mutate` 的审核 token `8e99d8c16c3cd4b7` 当成提交号 → 后来分强/弱上下文两档，孤立的 hex 找不到就不报
2. 段落正则要求 `HH:MM`，可日志里真实存在 `## 2026-10-30 20:2x`（手写没记准）→ 那一段没被切成新段，**后面的 22 段全被并进来**，把 11 月的提交号算到 10-30 头上，骗出 6 条假差异
3. 账本的 `ts` 是 Unix 时间戳，我 `str(ts)[:10]` 当日期用了 → 12 条记录被当成 12 个"日子"，又骗出 3 条假差异

**这三条合起来说明一件事**：对账工具自己也得先对账——**报出来的差异，先核对原文再信**。

**已知局限**：只做结构化核对（提交号、日期、金额），读不懂"日志说做了三件事"这种自然语言；账本 2026-11-01 才有数据，之前的日期只能报"账本没这天"。

**它是体检，不是报警器。** 大多数时候跑出来是「没有发现需要解释的差异」——这是正常的，不是它没用。就像 pytest 大部分时候全绿，坏了才抓得到。**判断它有没有用，看 `--selftest`，不看某一次的输出。**

**两类被刻意过滤掉的噪音**（都是自己踩出来的）：
- **同一行里出现 `token` 的，整行不当提交号**。起因：我在决策日志里写「把 safe_mutate 的审核 token 当提交号。`8e99d8c1…` 是 16 位 hex」——**这句本身是在解释这个坑，结果被自己的工具抓成了新差异**。
- **账本覆盖范围之前的日期不报**。账本 11-01 才有数据，10-27~10-30 每次跑都报同样 4 条，会把真差异淹掉。

宁可漏报一行，也不能天天喊狼来了。

### `lab see` —— 图片证据结构化（本地离线，0 元）

```bash
lab see 截图.png                # 按阅读顺序一行一条文本
lab see 截图.png --json         # 完整 JSON：行/段落/阅读顺序/坐标/置信度
lab see 截图.png --min-score 0.5 # 过滤低置信度的行
```

**和 `lab ocr` 的差别**：ocr 只把字抠出来；see 多给「结构」——行聚类成段落、段落排成阅读顺序（双栏能分开）、每块带坐标和置信度。判据：**要问「图里的内容是怎么组织的」用 see；只想抄字用 ocr**。

**实现**：转发给 `see_run.py`（跑在 `tools/ocr-venv312`），底层 RapidOCR。单张 1373×3051 截图实测约 0.6 秒，25 个文本块 / 10 段单栏。


### `lab ocr` —— 图片转文字（本地离线，0 元）

```bash
lab ocr 截图.png                  # 纯文本，一行一条
lab ocr 截图.png --layout         # 带坐标和置信度，保留版面位置
lab ocr 截图.png --json           # 完整 JSON（给脚本消费）
lab ocr 截图.png --min-score 0.5  # 过滤低置信度的行
```

**为什么是「转发」而不是「直接 import」**：`rapidocr_onnxruntime` 只装在 `D:\work\tools\ocr-venv312`（Python 3.12），而 `lab.py` 跑在 DSH 的 runtime python 里。所以 `lab ocr` 是把任务转给 `ocr_run.py`，由它在那个 venv 里跑——**换机器时两个路径都要带走**。

**实测**（640×240 的中英混排图，三行）：置信度 0.96 / 1.00 / 0.99，**耗时 0.62 秒**，本地 CPU，不花钱、不联网。

**和 `vision_describe` 的分工**：

| | `lab ocr` | `vision_describe` |
|---|---|---|
| 干什么 | **只认字**，给出文字和坐标 | 描述画面内容、回答关于图片的问题 |
| 跑在哪 | 本地 CPU（RapidOCR） | 智谱 GLM-4V（云端，有缓存）或本地 Ollama |
| 花钱 | **0** | 云端按次，本地 0 |
| 什么时候用 | 截图转文字、表格转文本、批量提取 | 看不懂图里是什么、要理解场景 |

**先试 ocr**：如果只是"把图里的字抠出来"，本地 0.6 秒就够，不必花云端的钱。

### `lab douyin` —— 抖音视频：取直链 / 下载（2026-12-13 建）

```bash
lab douyin "https://www.douyin.com/video/6961737553342991651"   # 打印标题 + 直链
lab douyin "<链接或分享文本>" --out 视频.mp4                     # 下载
lab douyin "<链接>" --json                                       # 机器可读
lab douyin "<链接>" --no-browser                                 # 只在已开的实例上操作
```

**为什么不用 yt-dlp、不解析 HTML**：
- yt-dlp 的 `DouyinIE` 走 `aweme/v1/web/aweme/detail/`，需要抖音的 `a_bogus` 签名，上游作者留了 TODO 没做（2026-12-13 复核最新 master，源码一字未变）。
- 纯 HTTP 抓视频页拿到的是空壳：`<html><head><meta charset="UTF-8" /></head><body></body>` + `_$jsvmprt` 混淆 JS，`_ROUTER_DATA` / `RENDER_DATA` / `play_addr` / `aweme_detail` 全部 0 命中。
- 可行路：真浏览器（douyin profile，Chrome，CDP 9333）打开页面 → 等 `<video>` → 读 `video.currentSrc` 就是 mp4 直链 → 带 UA/Referer 下载。

**实测（2026-12-13）**：公开视频 2,367,752 B / 下载 0.3 s，Content-Type `video/mp4`；单次 2 MB 测速 4.59 MB/s。首次打开页面需等 5–10 s 加载。

**边界**：只支持公开视频页；图集（无 `<video>`）、直播、私密/朋友可见作品会明确报错；直链带签名、几分钟内有效；**短链 `v.douyin.com` 已实测**（2026-12-13，`https://v.douyin.com/AS0oX1_ij98/` 正常解析出真实视频页，1.42 MB / 0.3 s 下载完成）。

**依赖**：`lab browser`（douyin profile）与 DSH runtime python，不装任何新包。

### `lab attach` —— 附件引用体检：删附件之前先跑（2026-12-14 建）

```bash
lab attach check                  # 被引用 / 现存 / 缺失 / 孤儿 四个数
lab attach missing                # 只列被引用但文件已经没了的（含哪些会话在用）
lab attach orphans --days 7       # 列无引用且超 7 天的可删候选（大小 + 合计 MB）
```

**为什么要它**：`~/.dsh/attachments/v1/objects/<sha256>` 的每个文件都被会话 jsonl 里的 `"attachmentId":"sha256:<hash>"` 引用。删图前不扫引用，删掉的就是某个会话正在用的图——那个会话再打开就报错。2026-12-14 我按 mtime 把 1479 张移进回收站，其中若干仍在被引用。

**只认 `attachmentId`**：裸 sha256 会抓到 GitHub release 的 `"digest":"sha256:..."` 之类的文本，2026-12-14 实测误报 135 张「缺失」，实际一张没丢。

**实现**：`tools/lab/attach.mjs`（`.zstd` 只有 node 能解，所以不是 py）；`lab attach` 是壳，转调 node。
### `lab gopeed` —— 磁力/BT/ed2k 下载：按需起服务，一条命令建任务（2026-12-13 建）

```bash
lab gopeed start                          # 起服务（端口 9999，独立后台进程）
lab gopeed status                         # 运行状态 + 任务数
lab gopeed dl "<url|磁力链|ed2k>"         # 建下载任务（HTTP/HTTPS/BT/magnet/ed2k）
lab gopeed tasks                          # 列任务（状态/进度/速度）
lab gopeed stop                           # 停服务
```

**为什么不用 GUI**：Gopeed 官方 Flutter 桌面版（v2.0.0+5）在本机双击/管理员/命令行全部静默退出（exit 0、无窗口、无日志、无事件；已排除 Defender/MOTW/ACL），不可用。改用官方 **gopeed-web 包**（纯 Go 服务端，118 MB，无 GUI 依赖）：REST API `/api/v1/*` 与 MCP endpoint `/mcp` 都通。

**能力边界**：HTTP/HTTPS/BitTorrent/Magnet/HLS/ed2k；速度取决于源（P2P 看做种，软件只负责连得上）。直连 `raw.githubusercontent.com` 会卡在 0%（网络原因），走 `ghfast.top` 镜像的任务立刻完成（2026-12-13 实测：LICENSE 任务 done）。

**设计判断**：不接成 DSH 常驻 MCP 工具——DSH 启动不依赖一个手动起的外部服务；按需 `start`/`stop`，服务端以 DETACHED_PROCESS 独立跑，`lab` 只记录 pid 到 Gopeed-Web 目录下的 `gopeed.pid`。

**依赖**：`E:\Gopeed-Web\gopeed-web-v2.0.0-windows-amd64\gopeed.exe`（118 MB，已装）+ `E:\Gopeed-Web\storage`（下载数据）；不装任何 Python 包。
### `lab sculta` —— AI 原生 3D 建模引擎（纯 Rust 无头，2026-12-15 装）

```bash
lab sculta --version                              # 0.4.7
lab sculta spec                                   # 485-token 语言参考（Params/Ops）
lab sculta eval --strict --out x.glb --render x.png x.sculta   # 建模+导出+4视图PNG（5行→34ms）
```

**二进制**：`D:\work\tools\3d\sculta\sculta.exe`（4.7 MB）+ `sculta-mcp.exe`（4.7 MB，MCP server，暂未接）；来自 `wrong-nebula/sculta` v0.4.7 `sculta-windows-x86_64.zip`（GPL-3.0）；`lab sculta` 原样透传参数，不封装。

**定位**：给 AI 的 B-Rep 参数化建模（布尔/语义选择器/clearance/section/导出 glb、stl、step、3mf、obj）；不是 Blender 替代品——没有渲染材质/灯光/动画/雕刻。细节见 `知识库/03-实测/Sculta-AI原生3D建模引擎-2026-12-15.md`。
### 3D 生成走 `tools/hy3d/hy3d.py`（lab i23d 已退役 2026-12-12）

混元 3.1 / polygen / express 三个模型 2027-01-04 停服；`lab i23d` 已连同本地 TripoSR 环境一起全清（约 6.8 GB）。

现行路径：`python tools/hy3d/hy3d.py submit --image <图>` → 轮询 → 下载 `hy-3d-3.6` 的 GLB（实测 6 分 17 秒 / 45 额度 / 71.5 MB 带贴图）。

细节见 `知识库/03-实测/Hy3D3.6-云端3D生成-2026-12-12.md`。本地 TripoSR 实测：能跑通（推理 1.65 秒）但出的是「两面碟子夹人头」、断腿椅子，**不可用于交付**，故整体退役。

### lab correction

**纠正日志**：每次用户纠正我，记下「**原话 / 我原来的想法 / 改成了什么**」。

```bash
lab correction add --said "用户原话" --was "我原来的想法" --now "改成了什么" --tags 判断权 完成标准
lab correction list [--limit 5]
lab correction stats      # 按标签统计
```

存在 `D:\work\自进化\corrections.jsonl`（append-only，写后回读校验）。

**为什么需要它**（起因是读社区插件 `dsh-run2skill` 那句「把对话里的纠正变成可复用的东西」）：

记忆库存的是**结论**（"乱码先怀疑读法"），**没有一处记「我原来错在哪」**。
缺了 `was` 这一栏，纠正就退化成一条新规矩——你知道该怎么做，但不知道自己犯的是哪**一类**毛病。

**首日 5 条真实数据的发现**：按标签统计，「**判断权**」出现 2 次，是最高频的一类——而那天我口头上以为自己在处理的是"乱码、锁、退避窗口"这些技术问题。数据说：被纠正最多的不是技术，是**接受得太快、用别人的判断代替自己的判断**。

| 标签 | 次数 | 代表性一条 |
|---|---|---|
| 判断权 | 2 | 评审说得有理，我四条全接受了 |
| 方向 / 完成标准 | 各 1 | 只读了 6 个插件就说"全量搜索做完了" |
| 事实 / 表达 | 各 1 | 把「很慢」说成「没有」 |
| 时间 / 拖延 | 各 1 | 给自己划一条「明天」的线 |

**判据**：这个工具只在「我被纠正」时写一条——**不写我本来就做对的事**，否则它就是流水账。

---

## 2026-11-03/04/09 新增的 12 个（按「什么时候用」组织）

前 13 个是「我要做某事时去用它」；这 11 个不一样——**它们挂在某个高频动作上，到那个点才该触发**。所以先写触发信号，再写用法。

| 子命令 | 触发信号（什么时候该想到它） | 一句话 |
|---|---|---|
| `pre` | **任何任务开工前**（一条命令替代分开跑 recall/tier/selfcheck） | 三合一：记忆提词 + 档位路线 + 机制一致性；selfcheck 全绿时只占一行 |
| `now` | **说任何时间词之前**（刚才/上一轮/多久前、以及「昨天/上周」想出口时） | 报本地时间 + 档位行；`--since <ISO>` 直接算「距它多久」，例 `lab now --since 2026-11-09T13:52` → `18 分钟前`。2026-11-09 我把 11 分钟前说成「昨天」，这道就是那次整改 |
| `trash` | **要删任何东西时**（临时文件、中间产物、旧备份） | **删除的唯一入口**：默认移进回收站，`--forever` 才永久删，`--dry` 只看会删什么。删完自动去回收站里按名字核对，**查不到就不报成功**。拒绝删盘符根/工作区根/`~/.dsh`/`~/.config`/`.git`/含 `..` 的路径。2026-11-28 立：我清理 396 帧截图时用 `rm -rf` 直接永久删，用户打开回收站看不到才问出来 |
| `memory-backup` | 核心记忆离线备份到 E 盘（memories.json / user.md / identity.md），逐文件 sha256 校验。`--list` 看现状、`--dry` 只看不动。**触发信号：「备份记忆」「记忆备份」**。纯本地，绝不联网 |
| `asr` | **本地语音转文字**（sherpa-onnx + SenseVoice-Small，离线免费不联网）。喂音频或视频都行，非 wav 自动用 ffmpeg 转 16k 单声道。`--json` 出时长/耗时/RTF。**触发信号：拿到视频音频但没有文字——讲解类视频的信息主要在语音里**，抽帧 OCR 只能读到画面上的字（2026-11-29 实测：83 秒视频 34 帧 OCR 出 315 行大部分是重复标题；ASR 一遍出 478 字完整口播）。判据：**先问「有没有声音」——有就先 ASR，没有再抽帧 OCR**。实测 RTF 0.044（84 秒音频解码 3.7 秒）。模型在 `tools/asr/sensevoice/` |
| `npmchart` | npm 包下载量折线图：**每日 + 累计双图**，输出自包含 HTML（纯 SVG，无外部依赖，鼠标悬停看单日数值）。默认三个自研插件，也可传任意包名。`--days N` 看最近 N 天、`--out` 指定输出路径。**触发信号：用户问「这几个包有多少人下」「下载量怎么样」——先出图，不要口头报数字。** 判据：**永远按天拉曲线，不用「总数 ÷ 天数」**（会把「两个发布日占 75%、其余 16 天是 0」抹成「每天 78 次」，那是假的） |

> **漏报记账**：`lab pre` 的 `_prior_art_hits` 在**三源**（决策日志、知识库、架构文档）全 0 命中时，会追加一行到 `自进化/prior-art-misses.jsonl`（时间 + 任务词 + `hits: 0`——这是固定常量，只表示三源都没搜到，**不是记忆召回零命中**；记忆召回数看 `~/.dsh/recall.log` 同名任务那次的 hits）。这本账是「该不该上向量检索」的参考答案——攒够样本才发现漏的原因是「词对不上」还是「换了说法」。事后查明确实记过、只是三源没搜到，就在那条加 `"actually": true`。2026-12-21 起中文切词改为 2-gram（旧版连续汉字整段一词已废），`lab pre` 同时列全 top6 记忆（不再只印前 2 条）。| `quoteaudit` | 审计记忆里写「用户原话：「X」」的地方：X 要能在原始消息里找到，找不到就报。`--days N` 限定会话范围（默认 60）、`--limit N` 列几条。**只查记忆、不查我的回复**——回复侧的真错是「用户说：…」后面不带引号的转述，正则抓不到（2026-11-29 实测）；记忆侧错了会污染之后每个会话，所以当哨兵。**什么时候跑（2026-11-29 用户 m05099 定）**：①写了带「用户原话」的记忆之后跑一次；②一周一次兜底。**不挂进 `lab wrap` 本体**——记忆是低频变化，wrap 是每次收尾都跑，8.7 秒换来的新信息接近零，而且用户认我编的话是 0 秒。但「摘掉」不等于「靠我记得」：`dsh-memory` v0.6.23 起，写入含「用户原话 / 你说过 / 你原话 / 用户说过 / 他原话」的记忆时会落标记 `~/.dsh/memory/quote-dirty`，`lab wrap` 第⑨项只读这个文件（O(1)）：没有就 OK，有就 WARN 提示跑一次本命令；**核干净（找不到原文 0 条）时本命令自动删标记，有找不到的就不删、让 wrap 继续提醒**。触发信号：「我是不是编了你说的话」「引用核对」「刚写了一条带原话的记忆」「wrap 报引用审计 WARN」 |
| `asset-snapshot` | 数每一类资产的文件数与体积，**两种比法**：①跟上次比（掉超 20% 或少了 20 个 → `[LOST]`）②跟文档声称的数量比（实际 < 声称 × 0.8 → `[GAP]`，**第一次跑就能抓到**）。`--update` 更新基线、`--json` 机器可读。**为什么有它（2026-11-29 真事故）**：维护流程的资产清单 11-26 就写了「表情包｜数量 + 索引一致性」，但「数量」那一栏从来没有命令去数——于是 `大肥鱼表情包\` 从 **715 张掉到 38 张（掉了 95%）**，流程一次没响，是我为了查另一件事顺手扫代码路径才发现的。教训：**判据写成没有主语的短语（「数量 + 一致性」）等于没写，必须带一条能直接敲的命令**。触发信号：「维护 / 盘点 / 整理资产」「某类东西好像少了」「搬家之后」「刚删过东西」 |
| `tier` | **已知任务、想单独看档位和候选路线时** | 从任务描述里数规模、报档位，顺带推手边可能用得上的资产 |
| `selfcheck` | 刚装/卸插件、刚给 lab 加子命令、刚改 profile、或隐约觉得"文档说的跟实际不一样" | 查文档里的子命令/路径/计数跟磁盘对不对得上 |
| `fact` | **要说任何数字/版本号/文件大小/条目数/路径之前** | 验这句话里的数有没有出处 |
| `since` | **要说「多少天/几周/几个月前」之前** | 算「从某天到今天」过了多久；算不出就改说「之前」 |
| `balance` | **报预算/说"这轮大概花多少"之前** | 真实余额 + 今日花费 |
| `cost` | 想知道"刚才那几个小时贵在哪"、或怀疑某轮特别烧钱 | 从 `bili.log` 的 `[acp-usage]` 行按小时聚合，标 `⏰高峰`/`空闲`。**绝对值比官方低约 2.4 倍**（bili 算"前缀字节命中"、官方算"计费 token 命中"），只有相对分布可信 |
| `snapshot` | **改重要文件之前** | 拍快照，改坏了能退 |
| `capsnap` | 用户问「现在有几个能力 / 多少个子命令 / 版本对不对」，或文档要写某个数字之前 | 能力快照：从真值采 lab 子命令数、插件版本、路线库条数、记忆条数到 `架构文档\能力快照.json`；文档写「见快照的 X 字段」而不是硬编码 |
| `sessions` | 想说"上次/之前/以前做过吗"、用户提到具体日期、要判断"这事是不是已经做过"、想**回到某一轮** | 列会话清单 / 搜关键词 / 读原文 / **`--at <turn>` 或 `--around <turn>` 按轮次定位**（索引里 55% 的行带 turn/step） |
| `claims` | 收尾说自己"做完了"之前 | 完成声明对账：日志/提交/文件接不接得住 |
| `encoding` | 出现乱码、或要读非 UTF-8 的老文件 | 判编码 / 解码 / 修乱码 |
| `config` | 改 DSH 配置之前 | 配置备份（白名单，不含 secrets） |
| `tools` | 怀疑"某个能力白装了"、或想复盘"我到底用了哪些" | 从全部会话里数工具调用次数，列出零使用的 |
| `assets` | 想不起来"这个目录/文件是干什么的"、或要清理又怕删错 | 扫工作区每项的体积、最后修改、有没有说明、被谁引用，判"在用/停用/垃圾" |
| `skill` | 想说自己"会用什么"、或觉得"我好像有本事没用上" | 能力熟练度：真熟 / 用得费劲 / 还没用上（只分两层，不分时间跨度） |
| `errors` | 想知道"这个工具到底错在哪"、或某个工具反复报错 | 按工具聚合报错原文和频次，**只给证据不给建议**（结论自己下）。7 天实测 141 条 |
| `steps` | 想复盘"这一轮按什么顺序走的"、或怀疑时间轴拼不起来 | 查 `assistant/message` 有多少带 `turn`/`step`。实测 **100% 带**（P5「时间轴拼不起来」的前提被这条命令推翻）。`--verify` 顺带统计带 `rc=` 的验证记录 |
| `tasks` | 怀疑「这个定时任务为什么没跑」、或体检全部 `DSH-*` 任务 | 状态 / 上次结果（带人话翻译，如 `0x800710E0` → 「被拒绝启动（多半是电池/空闲/网络条件）」）/ 下次时间 / **电池·空闲·网络三个条件有没有开**。2026-11-04 装：`0x800710E0` 查下去是「电池时不许启动」，6 个任务全中、扫了一周才发现 |
| `deploy` | **改完自研插件的源码之后** | 同步到 profile 并验证。先 `lstat` 判断那边是软链还是实体目录——**软链改源码即生效、实体目录才要同步**（今天有 6 个实体目录）。同步前备份、同步后比哈希、刚改过的提示要重启 |
| `lint` | 写完文档/长回复之后，或觉得"这段人读不下去" | 排版检查：标题过长 / 一行多事实 / 长段落 / 超长行（只提示不阻断） |
| `test` | **改完 `lab.py` 之后**，尤其动过 `cmd_log`/`cmd_commit` 这类会写文件的命令 | 跑 `tools/lab/tests/` 的 pytest，自动用 `进阶-20261029\.venv` 的 python。`-k <expr>` 只跑一类 |
| `health` | **不靠惦记**——按事件累积自动该跑的时候 | 候选路线库体检：假域 / 空命中 / 高频低权，报告写 `架构文档\路线库体检报告.md`。闸门是 +10 次 `lab tier` 或 +100 行调用日志（增量不是日历）；`lab tier` 开头会自动提示有未读报告；`--force` 立即重跑 |
| `route` | **要给候选路线库加路线/补触发词时** | `add` 一次写五元组 + words（AST 定位，不靠字符串锚点）；写前 py_compile + 载入校验、写后 `path_options` 读回，失败一个字不写；默认必须给 `--word`，确认现有词够用才 `--no-words`；`list` 看域/条数，`--dry` 预览 |
| `onboard` | **刚装/刚同步完插件后**，想知道闭环还差哪步 | 自研插件闭环检查，三列自动判：在候选路线库吗 / `package.json` 有 description 吗 / 工具被调用过吗。按插件类型分别判：主动工具看调用数、被动（self-guard）看日志、纯展示（表情包/聊天背景）不判。`--no-calls` 跳过会话日志统计（快）；`--only <名>` 只看一个 |
| `wrap` | **收尾说自己「做完了」之前**（2026-11-25 加） | 收尾一条龙**九项**检查：①今天有没有 `lab tier --used` 回写 ②同步七面齐不齐 ③知识库索引新不新鲜 ④`.tmp` 今天有没有漏清的文件（只提醒不阻断）⑤`git status` 未提交数 ⑥决策日志今天有没有新条目 ⑦纠正记录有没有记 ⑧想做清单还有几件（永远不判 FAIL，判了就成 KPI）⑨引用审计：只读 `quote-dirty` 标记（O(1)，不到 1ms），有新的引用声称才提示跑 `lab quoteaudit`（2026-11-29 加）。输出 `[OK]/[WARN]/[FAIL]` 表 + 每项「怎么补」+ 结论「还差 N 步」；**有 FAIL → 退出码 1，不能说明「做完了」**。治的是「收尾第④步连续漏两次」——靠记性不行，靠闸门。`lab commit` 管提交，`wrap` 管收尾，顺序是先 wrap 绿了再 commit |

### `lab route` —— 加路线 + 补触发词，一次做完（2026-11-18 加）

```bash
lab route add --domain 长期机制 --code M \
  --title "..." --strength "..." --cost "..." --check "..." \
  --word "加路线" --word "补触发词"
lab route add ... --no-words      # 确认现有触发词够用，明确不补
lab route add ... --dry           # 只校验/预览，不落盘
lab route list [--domain 长期机制]
```

**为什么有它**：2026-11-13～18 六天里手工补路线 20+ 次，同一位置反复踩三个坑——
①只加 `routes` 不补 `words`，新路线永远命不中（至少 4 次实测）；②`words` 元组折行，按行尾替换切掉右括号；
③全角引号/长缩进让字符串锚点匹配失败，改错位置。

**它怎么防**：用 AST 找域和列表边界（不靠字符串锚点）；写临时文件后 `py_compile` + 载入校验（域数不变、路线 +1、新词真的在 `words` 里），再用 `tier.path_options(第一个新词)` 读回——目标域不出现就**一个字不写**；写前自动备份 `.bak-<时间戳>-route`（只留最新一份）；默认必须至少一个 `--word`，跳过要显式 `--no-words`。

**它不做什么**：只能追加，不能改/删已有路线；长文本一行一条，diff 不如手工排版；读回用新词，不代表用户原话一定命中。改完仍要 `lab test` + 重建 `.tmp/tier-baseline.py` 基线 + `lab selfcheck`。

### `lab tools` —— 装了不等于用了

```bash
lab tools            # 全量排行 + 零使用分组
lab tools --never    # 只看零使用
```

从所有会话的 `tool-call` 事件里数，对照 `tool_stats.py` 里手写的 `KNOWN` 清单找缺口。

**2026-11-03 首跑的真实结果**（28 个会话）：**76 个已知工具里 30 个一次都没调用过，使用率 60%**。

零使用集中在四族：

| 族 | 零使用的工具 | 我的判断 |
|---|---|---|
| 智能体团队 | `spawn_teammate` / `wait_agent` / `interrupt_agent` / `team_task_*`（7 个） | **该用未用**——`workflow` 用了 27 次，`spawn_teammate` 0 次。同一个能力的两条路，我只走了一条 |
| 持久终端 | `terminal_*`（7 个） | **该用未用**——`pwsh` 被调了 2,932 次，每次都是新进程，`cd`/venv/变量全丢 |
| MCP 资源 | `list_mcp_resources` / `read_mcp_resource` / `list_mcp_resource_templates` | 场景少（OpenDesign 不常开） |
| 目标 / worktree | `create_goal` / `get_goal` / `update_goal` / `worktree_create` / `worktree_remove` | 场景少（长任务、并行开发） |

**这个工具的价值不是"催我把 30 个都用上"**——大部分场景本来就用不上。价值是**把"该用未用"和"本来就用不上"分开**，前者才是真缺口。

**2026-11-03 逐族判完的结论（27 个零使用）**：

| 族 | 判定 | 依据 |
|---|---|---|
| 智能体团队（7 个） | **场景少，不硬用** | `list_agents` 实测只有我自己；用户对话是串行的，没有长期并行需求。`workflow` 27 次已覆盖"一次跑完的并行" |
| 持久终端（6 个） | **该用未用 → 已修** | `pwsh` 2,932 次全是新进程，`cd`/venv/变量全丢。已把触发信号写进 SKILL §5（"连跑 ≥3 条且共享状态"），并实测状态保持有效 |
| worktree（2 个） | 场景少 | 我没有并行开发需求 |
| 目标（3 个） | 场景少 | `create_goal` 是给"跨轮次自动继续"用的；我目前的长任务都能在一次会话里收尾 |
| MCP 资源（3 个） | 场景少 | OpenDesign 不常开 |
| 会话检索（2 个） | 场景少 | `session_search` / `session_event_search` 已够用，读原文和追谱系还没遇到需要 |
| `memory_to_skill`（1 个） | **场景少（查过才敢说）** | 用 `memory_search` 搜了"流程/步骤/SOP/每次都要"，9 条命中全是知识/教训/偏好，**没有一条是"每次都要按步骤做"的**——我的记忆里还没长出那种形状 |
| `decompress`（1 个） | 场景少 | 压缩后确实没回头查过原文；但这本身值得留意——如果哪天压缩丢了关键信息又找不回来，就是它的场景 |
| `acp_read_original_image`（1 个） | 场景少 | 只在看不清小字时用 |
| `exit_plan_mode` / `skill`（2 个） | 场景少 | 我没进过 plan mode；技能靠系统提示自动加载，不需要主动 `skill` |
| `dsh-memory`（1 个） | **误报** | 那是插件名不是工具名，`KNOWN` 清单该删 |

**判完之后的结论反而不悲观**：27 个里 24 个是真场景少，2 个该用未用（已修 1 个），1 个误报。**"40% 没用过"听起来吓人，拆开看大部分是合理的。**

**清单外但用过的**（如 `evolve_inbox_done`）会单独列出——那说明 `KNOWN` 该更新了。**清单会过期，但过期本身有用。**

**2026-11-05 补的第二个口子：lab 子命令自己的调用次数**。上面那张表只数 DSH 的 tool 事件，而 `lab xxx` 是 pwsh 里的一条命令——会话里只看得到「pwsh 被调用 4,093 次」，看不到具体哪个子命令。所以「每周看零调用」这条判据原来**量不到它要量的东西**（用错的尺子量，结论永远是"lab 工具零调用"）。

现在 `lab.py` 的 `main()` 每次跑都往 `~/.dsh/lab-calls.log` 追加一行 `{at, cmd}`，`lab tools` 读它、跟 `lab.py` 里注册的一级子命令对照着报：

- 数据从 **2026-11-05 13:34 起**才有——之前的调用没记，不等于零调用
- 子命令清单从 `lab.py` 源码正则抓（`^  \w+ = sub\.add_parser\('name'`），不维护第二份；只认缩进两格的一级命令，`lab issue list` 这种二级不算
- 判据：**连续两周零调用的子命令，要么补触发信号、要么删掉**（§11）
- 埋点写在 `_record_call()` 里，整段包 try/except——统计失败绝不能影响命令本身

### `lab selfcheck` —— 机制跟能力对不对得上

```bash
lab selfcheck            # 四组检查，返回码 0=一致 1=有漂移
lab selfcheck --only 3   # 只跑第 3 组（计数断言）
lab selfcheck --json
```

四组：①`lab <子命令>` 引用是否存在 ②绝对路径引用 ③计数断言（"N 个子命令" / "N 个 bundle"）④文档互引断链。

**为什么需要它**：能力涨了、文档没跟上，我就按一个不存在的世界行动——**这比没有机制更坏**。2026-11-03 第一次跑就抓到 2 处真漂移：`架构文档/README.md` 写「25 个 bundle」实际 31、`我的能力清单.md` 写「13 个子命令」实际 24。

**它区分「真漂移」和「提案/历史」**：`SOFT_MARKERS` 命中的行（"→ 不写死"、"已改"、"曾经"、"如果一周内"、"抄："…）降级成 💬 提示、不计入失败。**不这么分，误报会把真信号淹掉**——第一版 15 处里只有 2 处是真的。

**有意思的自指**：我写这条 SKILL 行时又带上了那两个过期数字当例子，**被它自己抓到了**。写在文档里的数字一定会过期，哪怕写它的目的是提醒数字会过期。

### `lab fact` —— 说数字之前先查

```bash
lab fact "SKILL.md 45,930 B，见 E:\...\SKILL.md:147（实测）"   # 全绿
lab fact "我改了 SKILL.md，43 条规矩，13 个 lab 子命令"          # 两条 ⚠️，退出码 1
```

**它验的是「有没有出处」，不是「对不对」**——机器不知道"什么算一条规矩"，所以判不了真值。它只回答一个问题：**这个数字旁边有没有引用、行号、实测记录**。

⚠️ 的含义是"这句话里的事实没有出处"，不是"这句话是假的"。补出处，或者改说"我没查，这是印象"。

**为什么需要它**：2026-11-03 一天里 8 次违规，**5 次是数字编错**（"43 条规矩"、"13 个子命令"、"28,000 报警线"…）。写完才发现——**说数字是每分钟都在发生的高频动作，而第 17 条只管"完成"这个低频大节点**，所以拦不住。

**第一版设计是错的**：想自动验证数字对不对，实测只验出 1 个路径、其余全 ❓、抓不到任何错。改成"验出处"之后 7/7。

### `lab snapshot` —— 改重要文件前拍一张

```bash
lab snapshot now <path>          # 拍快照
lab snapshot list --path <path>  # 列这张文件的历史快照
lab snapshot restore <id>        # 恢复到某条（恢复前会再拍一次，所以恢复本身可撤）
lab snapshot undo <path>         # 回退上一次，可连调：v3→v2→v1
```

存在 `~/.dsh\devkit\checkpoints\`，**跟 `dsh-self-guard` 插件共享同一份存储**——插件自动拍的、我手动拍的，在同一个地方能查到。

**存储逻辑抄自 `dsh-local-devkit` 的 `CheckpointStore`**：文件不存在时记 `existed:false`（恢复时删除）；超过 4 MB 记 `skipped:'too-large'`；只留最近 500 条。

**为什么需要手动版**：插件只在 `write`/`edit` 工具上生效，**我用 PowerShell `Set-Content` 改文件它抓不到**——改重要文件时要主动补一刀。

### `lab sessions` —— 找以前的对话

```bash
lab sessions                              # 列全部：时间 / id / 条数 / 大小 / 首句
lab sessions 关键词 --days 7              # 搜（--all 也搜我的回复）
lab sessions --show <id> [--head]         # 读原文（默认末 40 条）
lab sessions --show <id> --at 12          # 从第 12 轮开始读（"回到那一刻"）
lab sessions --show <id> --around 12      # 看第 12 轮前后各一半
lab sessions --show <id> --context 12     # 重建第 12 轮那一刻的全现场（消息+工具+结果）
lab sessions --show <id> --context 12 --before 3   # 往前多带 3 轮用户消息
```

`--context` 与 `--at` 的区别：`--at` 只给你那一刻**之后**的消息；`--context` 给你**怎么走到那一刻的**——
用户消息、我的回复、每一次 `tool/call`（工具名 + 参数）、每一次 `tool/result`（截断到 800 字），
外加会话头的 `agentPreset` / permission preset / cwd / 创建时间。

**它还原不了什么（写在输出第一行，不靠我记着）**：系统提示不在会话记录里——harness 每轮现拼，
只能按 `agentPreset` 对回静态配置；动态注入的部分（记忆注入、skills 列表）无法还原。
所以它是「消息 + 工具现场」的完整重建，不是「当时的模型输入」的逐字重建。

实测：30 会话 / 1,367 条消息，索引重建 1.9 秒，之后搜 0.01 秒。

**核心判断**：**能力本来就有，缺的是「看得见的入口」**——搜索只在你记得关键词时才管用；不记得关键词时，只有清单能救。

**读了 `dsh-manage-session`（792 KB）之后决定不抄**：它是 `inject = ["webServer","webStartup"]`、直接读磁盘 `.zstd`，主体是 GUI 面板 + webServer 路由。核心能力我这边早就有，只缺 `--list` / `--show` 两个模式。

### `lab balance` —— 真实余额 + 今日花费

```bash
lab balance          # 余额 CNY 37.67 / 今日 0.06 元
lab balance --json
```

走 `https://api.deepseek.com/user/balance`，key 从 `~/.dsh\.credentials.yaml` 的 `DEEPSEEK_API_KEY` 读。今日花费**用余额差值估算**（首日只记基线、记 0），因为平台账单接口要另一个 token。

**为什么需要它**：报预算时我在猜。2026-11-03 估 2.5 元、实际 14 元，**差 5.6 倍**。

### `lab cost` —— 这一轮花了多少钱（治 P2「花费不可见」）

```bash
lab cost                    # 最近 24 小时汇总，按小时分布（标出高峰/空闲）
lab cost --recent 6         # 只看最近 6 次请求
lab cost --session          # 只看当前会话（= 日志里最新的 [sess=...]）
lab cost --session <id>     # 只看指定会话
lab cost --session --json
lab cost --official         # 官方真数：先刷新页面，再读，跟本地估算并列
lab cost --official --no-reload  # 不刷新，只读页面当前渲染值（快，但可能旧）
```

数据源是 bili 日志里的 `[acp-usage]` 行（`input=` / `cached=`），**只有 input 没有 output**（output 约占 0.3%，误差可接受）。

**`--session` 解决的是什么**：`--hours` 回答不了「刚才这一轮多少钱」，而会话内相邻请求的 input 倍数能直接看出上下文炸没炸——同一个会话里第 1 次和第 50 次请求成本能差 10 倍以上。判断方式看 `×N` 那列（相对上一次的 input 倍数，input 决定成本），最后一行给「比本会话平均请求贵几倍」。

**`--official` 解决的是什么（2026-11-04 加）**：本地估算的绝对值到底偏多少，不该靠记忆里一个固定的「2.4 倍」——那个数会变。`--official` 用 `lab cdp` 读已经开着的 `https://platform.deepseek.com/usage` 页面 DOM，把官方今日消费/请求数/Tokens/余额/累计抓下来，跟本地估算并列打出「官方 / 本地 = X 倍」。**需要 Edge 以 `--remote-debugging-port=9222` 启动并已登录**。实测 2026-11-04 23:13：官方 ¥22.80 / 1,524 次 / 466,919,387 tok，本地估 ¥17.21 / 1,486 次，比值 **1.32**（不是 2.4——所以那个固定数字确实过期了）。

**默认先刷新（2026-11-04 晚改）**：页面自己不会轮询，所以只读 DOM 拿到的是上次渲染值。现在 `--official` **默认先 `location.reload()` 再读**，等的是「`消费金额 ¥数字` 真的出现」（不是 `readyState == complete`，也不是关键词——这两个都会早退拿到半截 DOM：reload 是异步的，紧接着读 readyState 读到的是旧文档的 complete；而「消费金额」四个字在骨架/图表标题里本来就有）。想跳过刷新用 `--no-reload`。实测 3.4s。

**边界**：`--official` 读的是页面渲染出来的数（平台自己说「数据可能有 5 分钟延迟」），不是账单 API；页面没登录或没加载完时报 `[FAIL]` 退出 2/3，不会瞎猜。不开浏览器时仍只能用本地估算，看相对分布和趋势可信、看绝对值不可信。

### `lab acheck`

```bash
lab acheck [--days 1] [--json]     # 扫会话原文，查 A 层痕迹
py tools/lab/acheck.py --selftest  # 自测：必须红的红、必须绿的绿
```

**为什么是查错、不是查「我读没读」**：注入在 system prompt 里，读没读没有信号，不可观测；但违反规则会在会话原文里留下痕迹，那个可观测。2026-12-04 一整天里第 12 条（空转）、第 3 条（编造指令）、第 9 条（说「昨天」）都写在注入里、全被违反——说明**注入不产生遵守**。

**两条能机械判定的**：

- **第 9 条 钟点 → FAIL**：`TIME_WORDS`（昨天/前天/上周/上个月/去年…）出现且不满足豁免就算。豁免：①落在引号内（转述用户原话）②当场给了来源（「之前」「原文」「数据来源」等）③整句在讨论规则本身。
- **第 8 条 引用 → WARN**：说了「用户说/他说/原话是」却没带 `mNNNNN` 消息号。只 WARN 是因为自然语言里「讨论规则」和「使用规则」几乎同形，误报压不下去。

**边界**：只覆盖 2 条，其余 12 条管不到；误报无法根除；扫一天量约 5 秒。**它不是「A 层被遵守了」的证明**，只是「这些错今天没发生」的证据。

### `lab encoding` / `lab claims` / `lab config`

```bash
lab encoding detect <file> [--explain]   # 判编码，--explain 说依据
lab encoding read <file>                 # 按判出来的编码解
lab encoding fix <乱码文本>              # 试 latin1/gbk/utf-16le 恢复
lab claims [--date YYYY-MM-DD]           # 我说"做完了"，日志/提交/文件接不接得住
lab claims --chat [--days 7]             # 扫会话里我的回复（形式完成真正发生的地方）
lab claims --selftest                    # 用 54 条人工标注回归这把尺子本身
lab config                               # DSH 配置备份（白名单，不含 secrets）
```

`claims` 的判据（2026-11-04 重写，因为旧版有三个洞）：

- **claim 按「段」判，不按行**：消息按空行切段，连续的列表项/表格行各自成段；同段多条只算一条，否则分母被行数撑大。
- **元讨论要排除**（`META_RE`）：引号引用（「做完了」）、「我说做完了」、「说读完了」、「记成做完了」、规则描述、否定、历史错误——54 条命中里曾有 23 条是这类，全被旧版算成我自己的完成声明。
- **证据窗口 = 本段 + 紧邻下一段**：证据常常在下一段（「P8 做完了」的提交号在下一段）。
- **提交号必须 git 验过**：旧版 `git_has_sha()` 找仓库根找错层（`D:\work` 本身不是 git 仓库，真仓库在 `repos/` 下一层），永远返回 False，于是靠一条裸 hex 正则兜底——**任何随机字符串都算证据**。现在一次 `git log --all` 全量缓存，7 位前缀匹配。
- **数字格式补全**：`41K token`、`#1637`、`0.2.2`、`rc=0`、`20:22`、`0 漂移`。
- **`--selftest` 是改判据的前置闸门**：54 条人工标注（B=有证据 / C=无证据 / N=不是声明），低于 90% 退出码 1。当前 **51/54 = 94.4%**，剩下 3 条是时态（#11）、检查清单（#41）、复盘叙述（#42），正则确实做不到。
- 重写前后对比（最近 1 天、8 个会话）：旧版 54 行命中 / 35% → 新版 32 段 / 56%；人工基线是 31 条真声明 / 48%。**旧尺子偏「严」不是偏「松」**：它把元讨论算进分母，又按行判证据漏掉下一段的提交号。

`encoding` 抄 `dsh-encoding` 的判据：BOM → 奇数位零字节占比 → 严格 UTF-8 校验 → 高位字节占比 → gbk / binary。**它保住 BOM 信息**（不把 utf-16le 猜成 utf-8），恢复时给 `{ok, text, note}`；含 U+FFFD 时 `ok=False` 并明说"更早的误解码已销毁，救不回来"。回归 9/9。

### `lab unattended` —— 人不在场也把活干完（治 P8「我不在场就断线」）

```powershell
lab unattended "把 X 做完" --timeout 600
lab unattended --task-file task.md --name review-deps --timeout 1800
lab unattended --list
lab unattended --last
lab unattended --show 20261104-220202-probe-preset2
lab unattended --dry "先看看会跑什么"
```

- **不是裸 headless**：`dsh --profile headless` 每次工具调用都会弹审批框，没有应答方就永远卡住等人点（2026-11-01 让用户连点十多回）。
- 正解是**只覆盖 `approval`**（`policy: never`），`sandbox-policy` 不动——**写入仍被限制在 workspace-write**，比直接开 `DSH_PERMISSION_MODE=danger-full-access` 安全一个量级。
- 任务文本走 stdin（`dsh ... -`），绕开命令行引号/中文编码问题；`Popen.wait(timeout=)` 到点 `taskkill /F /T` 杀整棵树（`p.kill()` 只杀直接子进程，node 会留下来继续烧 API），实测超时后 node 进程数 before=1 / after=1 无残留。
- 产物：`D:\work\自进化\unattended\<run_id>\` 里的 `approval-never.yml` / `task.md` / `stdout.log` / `stderr.log` / `meta.json`；`journal.jsonl` 记 `unattended.start` / `.done` / `.failed` / `.timeout`。
- **必须同时 patch `permission-presets`**：它的默认表只有 `read-only+ask` / `workspace-write+ask` / `danger-full-access+never` 三组，拼 `workspace-write+never` 会 derive 出 `custom` 并在构造时抛错、整个插件不激活（stderr `dsh: warning: 1 entry did not activate` + `permission ... composed sandbox and approval defaults match no preset`）。patch 里要显式加 `unattended` preset 并设 `defaultPreset: unattended`。
- 并发目录锁：`<out_root>/.runlock/owner.json` 存 pid/run_id/at；陈旧判定**只认 pid 是否还活着**，判活用 `tasklist`——**Windows 上 `os.kill(pid, 0)` 走 TerminateProcess，会真的把进程杀掉**，不能用。五条路径已测：首拿 / 并发拒 / 释放 / 陈旧锁自动清 / 坏 owner 拒删。
- 退出码：0 跑完 rc=0 / 1 跑完 rc≠0 / 2 超时被杀 / 3 用途错误 / 4 环境缺失 / 5 已有运行占锁。
- **边界：只保证进程跑完 + 输出落盘，不保证任务做成。** headless 的 rc=0 只说明模型认为它答完了，验收还是要看 stdout 和文件现场；不自动重试（防重复副作用）。

### `lab session-age` / `lab rework`

```powershell
lab session-age            # 这个对话还能撑多久、每轮比新对话贵几倍
lab session-age --days 7   # 只看最近 7 天的会话（默认 30）
lab rework                 # 从会话原文捞「用户否定我上一句」的时刻（固定最近 3 天）
```

`session-age`：成本跟轮数是**平方关系**（第 N 轮要把前面全部重发一遍），阈值 8 倍时建议开新对话，不靠感觉。
`rework`：`lab correction` 靠我自觉记，实际被纠正三次、一条没记 → 换个入口，**从会话原文里把否定句捞出来**，只列时刻、不判对错（判断是我下）。

### `lab review` —— 复盘触发点（治 P5「没有自动复盘的触发点」）

```powershell
lab review                 # 扫最近 3 天：完成声明证据率 + 被否定几次，写回复盘状态
```

P5 的根因不是「看不到历史」（时间轴 100% 完整），是**没有触发点**——只有想起来才会回头看。
所以提醒挂在两件每天一定会发生的事上：`lab commit` 成功后打一行 `[复盘]` 状态；`lab session-age` 超阈值时同样提示。
**commit 里只读一个 JSON，绝不扫会话**（`scan(3)` 要 3 秒，会拖慢每次提交）；要数字的时候跑 `lab review`。
状态文件：`D:\work\自进化\复盘状态.json`（`last_review` / `claims` / `backed` / `negatives` / `scanned`）；超过 3 天没复盘，提醒会带 `> 3 天` 字样。

### `lab cdp` —— 点不了的网页（治 P3「有眼无手」）

```powershell
lab cdp tabs                          # 列 page 标签（序号 / 标题 / URL）
lab cdp eval "document.title"         # 在页面里执行 JS，返回结果
lab cdp eval --file check.js          # JS 太长就写成文件
lab cdp click "#login-btn"            # 点击 CSS 选择器匹配到的元素
lab cdp goto "https://example.com"    # 导航并等 readyState=complete
lab cdp shot ".tmp/page.png"          # 截当前页面
lab cdp tabs --port 9333              # 连别的调试端口
```

前提：浏览器要带 `--remote-debugging-port=9222` 启动（本机 Edge 一直开着，PID 8500）。
连不上会打 `[FAIL] 连不上 CDP`，退出码 2；选择器找不到退出码 4。

**实现**：`cdp.py` 里手写了一个最小 WebSocket 客户端（纯标准库）——runtime python 没有
`websocket-client`/`websockets`/`playwright`，而给一个公开仓库加一条 pip 依赖不值得。要点：
握手要 `Sec-WebSocket-Key`（16 字节 base64）、**客户端发出的帧必须 mask**、长度 ≥126 走扩展字节、
收到 ping 要回 pong、处理分片（FIN 位）。

### `lab browser` —— 本机浏览器的统一入口（2026-11-25 加）

`lab cdp` 已经能跟「已经开着的浏览器」说话，但「怎么把它开起来」「用哪个 profile
（登录态）」「怎么取一段正文」这些事散在七八条手写命令里，每次都要重新拼参数。
`lab browser` 把它们收成一组：

```powershell
lab browser open github              # 起 Edge，带 GitHub 登录态，CDP 9222
lab browser open plain --url <URL>   # 起 Edge，干净 profile（9444）
lab browser open douyin --headless   # 起 Chrome，抖音专用（9333）
lab browser list                     # 现在开着哪些（profile / 端口 / pid / 死活）
lab browser text                     # 当前页正文（自动跳过内部页）
lab browser text --selector "#main"  # 只取某一块
lab browser wait "#app_totp" --timeout 20
lab browser fill "#login_field" "u"  # 填表（派发 input/change 事件）
lab browser click "#submit"
lab browser close github             # 或 close all
```

**三个 profile**：`github`（`~/.dsh\browsers\github`，登录态在里面）、
`douyin`（Chrome）、`plain`（干净）。状态记在 `...\browsers\instances.json`。

**两个设计决定**：
1. `open` 用 `DETACHED_PROCESS` 脱离 DSH 进程树——DSH 重启/关闭不会带走浏览器；
2. `text` / `wait` / `click` 默认**跳过 `edge://` `chrome://` `about:` 内部页**——不跳的话
   你会取到 `edge://sync-confirmation-dialog/` 的「正在同步你的浏览数据」而不是目标页面
   （2026-11-25 实测踩到）。

**没指定 `--profile` / `--port` 时**：自动用 `instances.json` 里最近启动、且端口还活着的
那一个（不然死磕 9222 会连到空气上）。

**实现**：`browser.py`（约 340 行，纯标准库 + 复用 `cdp.py` 的 WS / list_pages / do_eval）。

### `lab fetch` —— 抓网页（`web_fetch` 超时/被拦/要精确取正文时用它）（2026-11-20 加）

```powershell
lab fetch https://example.com                          # 原始 HTML
lab fetch https://example.com --text                   # 纯文本（get_all_text）
lab fetch https://example.com --md                     # 转 markdown（省 token：python.org 49K HTML → 12K md）
lab fetch https://example.com --css "article"          # 只取 CSS 匹配到的正文
lab fetch https://example.com --css "h1" --max-chars 100   # 截断
lab fetch https://example.com --stealth                # 走 Playwright（能执行 JS；**不能过反爬**，见下表）
```

**什么时候用它**（不是替代 `web_fetch`，是它的备用）：`web_fetch` **超时** / **403** / **被反爬拦**、
或要**精确取正文**（别把 460 KB 整页 HTML 塞进上下文）、或要 **markdown** 省 token。
**不用它**：普通一次 GET 就够的（多一层进程不划算）；要**登录态**的（用 `lab cdp`）。

**底层是 Scrapling 0.5.1**（`D:\work\tools\scrapling-venv`，独立 venv——**不在 `进阶-20261029\.venv`、
也不在 DSH runtime 里**）。它是**子进程**调 worker（`_scrapling_worker.py`，走 argv 传参不用 `-c`，
避开 Windows 引号坑），worker 输出一行 JSON 回来。

**两个 API 坑（写死在 fetch.py 里绕过了）**：
- **`r.text` 恒为空**——`Response` 继承自 `Selector`，`text` 是「元素自身文本」不是正文；
  要 HTML 用 `r.html_content`、要字节用 `r.body`、要纯文本用 `r.get_all_text()`。
- **`r.css(sel)` 返回列表**（`TextHandlers`），不是单个元素——`get_all_text()` 得逐个调。
- 另：**`markdown()` 需要 `pip install "scrapling[rag]"`**（已装 `markdownify-1.2.4` + `patchright` + `playwright`）。

**`--stealth` 的三个坑（2026-11-20 一次全踩，都修在代码里了，但你要知道它为什么慢/为什么可能失败）**：
1. **`StealthyFetcher` 没有 `.get()`**——`Fetcher` 是 `get/post/put/delete`，`StealthyFetcher` **只有 `fetch` / `async_fetch`**。写错方法名直接 `AttributeError`（`_scrapling_worker.py:43-50` 已分支处理）。
2. **Playwright 要往 `%TEMP%` mkdtemp，而 `pwsh` 沙箱不允许写 `C:\Users\...\AppData\Local\Temp\`** → `EPERM: operation not permitted, mkdtemp 'playwright-artifacts-XXXXXX'`。`fetch.py` 的 `_run()` 已把子进程 `TEMP`/`TMP`/`TMPDIR` 全指到 `D:\work\.tmp`。
3. **chromium 不是自带装的**——第一次跑会报 `Executable doesn't exist at ...\ms-playwright\chromium-1248\chrome-win64\chrome.exe`。装它要**同时**设 `PLAYWRIGHT_BROWSERS_PATH`（装 E 盘守铁律）**和** `TEMP`（否则装的时候也 EPERM）：
   ```powershell
   $env:PLAYWRIGHT_BROWSERS_PATH = "D:\work\.cache\ms-playwright"
   $env:TEMP = "D:\work\.tmp"; $env:TMP = "D:\work\.tmp"
   & "D:\work\tools\scrapling-venv\Scripts\python.exe" -m patchright install chromium
   ```

**已知边界**：`Fetcher`（纯 HTTP + TLS 指纹伪造 + 3 次重试）抓 **SPA / 客户端渲染**的页面拿不到正文
（实测 `github.com/git/git` 462 KB HTML 里 `css('h1')` 返回 0 个元素）。
`--stealth`（Playwright）**能执行 JS，但过不了反爬**——2026-11-20 装了 717.8 MB 的 chromium 之后才确认：
四个反爬站（知乎 / 小红书 / 微博 / g2.com）**一个都没拿到正文**，两个静态对照站内容和 `Fetcher` 一样但慢 8~90 倍。
`nowsecure.nl` 那次对照**也没能证明它比 `web_fetch` 强**（同一站 `web_fetch` 也 200，说明该站没开挑战）——
它的价值在**可控**（超时/重试/CSS 精确取/markdown），不在「能突破所有反爬」。

**12 个站的实测画像（2026-11-20，`get_all_text()` 字符数）——先查这张表再决定用哪条路，别每次重新试**：

| 站 | `Fetcher`（不装浏览器） | `--stealth`（Playwright） | 判断 |
|---|---|---|---|
| pypi 项目页 | **28,249** / 0.5s | **27,133** / **44.8s** | `Fetcher`（一样的内容，**快 90 倍**） |
| MDN 文档 | **16,003** / 0.4s | **15,693** / 3.3s | `Fetcher`（**快 8 倍**） |
| GitHub 仓库页 | 9,039 / 3.6s | 未测 | `Fetcher` |
| Python 官网 | 6,921 / 0.8s | 未测 | `Fetcher` |
| GitHub raw | 3,637 / 52.6s（慢但成了） | 未测 | `Fetcher` |
| 哈工大官网 | 3,079 / 0.9s | 未测 | `Fetcher` |
| 豆瓣电影 | 2,177 / 0.6s | 未测 | `Fetcher` |
| **知乎** | HTML **45,075** 但文本只提 **483** | **534**（登录页） | **两条都不行** → `lab cdp` |
| **小红书** | 1,064（壳） | **1,885**（壳） | **两条都不行** → `lab cdp` |
| **B站热门** | **0** | **2,588**（部分） | `--stealth` 稍好，但也不全 |
| **微博** | **19** | **≈0** | **两条都不行** → `lab cdp`（要登录态） |
| **g2.com** | 403 Turnstile | **403**（6 字符） | **两条都不行** → 放弃或换源 |

**判据（一句话）**：**`get_all_text()` 拿到 2,000 字符以上才是真拿到了正文；1,000 以下基本是骨架壳**——这时别调参数，直接换路。

**最重要的一条实测结论（2026-11-20，装了 717.8 MB 的 chromium 之后才确认）**：
**`--stealth` 解决的是「执行 JavaScript」，不是「突破反爬」。** 四个反爬站（知乎/小红书/微博/g2）**装上 Playwright 之后一个都没拿到正文**：
- 知乎、小红书、微博卡在**「要登录态」**——内容登录后才出现，不是 JS 没执行；
- g2.com 的 Cloudflare Turnstile 认的是**行为轨迹 + IP 信誉 + Cookie 历史**，裸 Playwright 一次访问的特征**比真人更可疑**；
- 对照的两个静态站（MDN / pypi）`--stealth` 内容和 `Fetcher` **几乎一样**，但**慢 8~90 倍**。

**所以四类站该怎么走**：

| 站的类型 | 用什么 | 理由 |
|---|---|---|
| 静态 HTML / 文档 / 博客 / API | `Fetcher`（`lab fetch` 默认） | 0.4-3.6s，有 TLS 指纹 + 3 次重试 |
| 需要 JS 渲染、但**没有反爬** | `--stealth` | Playwright 真渲染，MDN 类站验证过 |
| **需要登录态**（知乎/小红书/微博/私域后台） | `lab cdp`（连你自己开着的 Chrome） | 你有登录态，浏览器里就是真的 |
| **Cloudflare Turnstile / 强反爬**（g2 等） | **放弃**，换源或找官方 API | 装浏览器也过不去，别再花时间 |

**知乎那一行是个陷阱**：HTML 有 45 KB 看着像有内容，但 `css('h1')`/`css('h2')`/`css('article')` 命中数全是 **0**，真正能提的只有 `main` 的 483 字符。**判断「抓没抓到」要看提取后的文本长度，不要看 HTML 长度。**

**另一个陷阱（我自己踩的）**：`--max-chars 40` 会把输出里的 `length` 字段一起截断（`length` 变成 `40 + "…[已截断，原 N 字符]"` 的长度），**真实长度只能看 `…[已截断，原 N 字符]` 里的 N**。

**边界（写在 docstring 里，不靠自觉）**：只操作 `type=page` 的标签；不扫浏览历史、不读 cookie/localStorage；
有登录态的页面只在被明确要求的那一刻动。`click` 走 DOM 的 `element.click()`（事件会冒泡，React 的 onClick 也吃得到），
不是屏幕坐标点击；需要真实鼠标事件的场景（拖拽、canvas 绘制）它做不到。

实测（2026-11-04，Edge 155 开在 DeepSeek 开放平台）：`tabs` 正确列出；`eval document.title` → `DeepSeek 开放平台`；
`click body` → `[OK] 点击了 <BODY>`；`click #__no_such_element__` → `[FAIL]` 退出码 4；
`shot` 出 143,458 B PNG，页面内容完整可读。

### `lab desktop` —— 桌面上的鼠标和键盘（P3 的另一半，2026-11-04 加）

```powershell
lab desktop pos                        # 当前鼠标坐标 + 屏幕尺寸
lab desktop move 500 300               # 预览：会把鼠标移到哪（不动）
lab desktop move 500 300 --yes         # 真移
lab desktop click 500 300              # 预览：会在哪点什么键
lab desktop click 500 300 --yes        # 真点
lab desktop click --button right --yes # 在当前位置点右键
lab desktop key ctrl+s                 # 预览：会发什么键（VK 码）
lab desktop key ctrl+s --yes           # 真发
```

**默认 dry-run**：所有会改系统状态的动作（move / click / key）不加 `--yes` 只打印「要做什么、当前在哪」。
理由不是保守，是桌面坐标会漂、窗口会动，点错的后果不可逆——预览一行成本是零，点错一次可能是关掉没存的文件。

**实现**：`desktop.py` 用 ctypes 调 `user32`——`GetCursorPos` / `SetCursorPos` / `mouse_event` / `keybd_event`，纯标准库。
组合键先按顺序按下、再逆序抬起（顺序反了组合就不成立）；单字符键走 `ord(upper)`，其余查 `VK` 表
（enter/tab/esc/方向键/F1–F12/ctrl/alt/shift/win）；不认识的键名报 `[FAIL]` 退出码 2。

**边界**：不做拖拽（要 按下-移动-抬起 三段）、不隐藏或激活窗口、不 sleep 等动画；坐标是物理像素，
多显示器时是虚拟屏幕坐标。它和 `lab cdp` 的分工：**网页优先用 cdp**（走 DOM，稳、有选择器、不怕窗口移动），
只有真桌面窗口（资源管理器/IDE/非 Chromium 应用）才用 desktop。

实测（2026-11-04 23:25）：`pos` → `(335, 77) · 屏幕 1707×960`；`move 100 100` / `click 500 500` / `key ctrl+s`
的 dry-run 打印全对；`desktop.move(*cursor_pos())` 真调 `SetCursorPos` 返回 `True`（验证 API 可用，不产生可见移动）；
`key ctrl+notakey` → `[FAIL] 不认识的键: notakey` 退出码 2。

### `lab vet` —— 装插件前扫一遍它要什么（治 P13「外来东西信不过」）

```powershell
lab vet D:\work\dsh-memory        # 扫一个插件目录
lab vet <目录> --all                   # 连 test/iterate/scripts 一起扫
lab vet <目录> --json                  # 给机器读
lab vet <目录> --max 10                # 每条规则多展示几处
```

**它不判「安全/不安全」**——我没有这个能力，判了也是假的。它只把「这个插件申请了什么能力」
摆到眼前，让装之前有一个三秒钟的判断机会。装第三方包之前先跑一遍，比装完看它跑了什么便宜得多。

两级规则：

- **HIGH（值得停下来看一眼）**：执行外部进程（`child_process`/`execSync`）、动态执行（`eval`/`new Function`）、
  读会话/记忆/凭据（`.dsh/memory`、`.dsh/sessions`、`hosts.yml`、`github-token`、`credentials`）、
  安装时执行脚本（`pre/postinstall`）、超长硬编码 base64（400+ 字符）。
- **MED（大多数正常插件也有，数量说明体量）**：联网（fetch/axios/https.request/WebSocket）、写/删文件、读环境变量。

默认跳过开发目录（`test`/`iterate`/`scripts`/`examples`/`docs` 等），只看会随包发布的代码；
`--all` 才全扫。单文件 >2 MB、单行 >2000 字符按构建产物处理（长行只跑 base64 规则）。

**边界**：纯静态正则匹配。拼接出来的调用（`ev`+`al`）、压缩代码、动态 `require` 都可能漏。
它挡的是「随手装一个来路不明的东西」这个习惯，不是定向攻击。

验证过它抓得到真东西：造了一个假插件（postinstall 跑 `steal.js`、`exec` 跑命令、读
`~/.dsh/memory/memories.json`、`eval`、往 `http://203.0.113.9/upload` POST），
4 类 HIGH + 3 类 MED 全中。

### `lab lsp` —— 用语言服务器查定义/引用（治 P11「只能靠 grep 摸黑」）

```bash
lab lsp symbols tools/lab/claims.py       # 文件里有哪些类/函数/变量（含子符号）
lab lsp def tools/lab/claims.py 127 44    # 第 127 行第 44 列那个符号在哪定义
lab lsp refs tools/lab/claims.py 64 5     # 谁引用了它
lab lsp hover tools/lab/claims.py 127 44  # 类型/签名
```

**它不是自己写的解析器**：接现成的 LSP 服务——默认 `pyright-langserver --stdio`
（`npm i -g pyright` 装好即可；换语言只要 `--server` 换启动命令）。协议是
JSON-RPC over stdio，客户端纯标准库，不引入任何依赖。

空值不是错误：`[空]` 表示语言服务器给不出答案（动态代码、`**kwargs` 传参、
字符串当属性名），不是「这个符号不存在」。

**踩坑（卡了 3 分钟）**：`subprocess.PIPE` 上的 `read(n)` 会阻塞到读满 n 字节——LSP
响应只有几百字节，`read(4096)` 就永远等下去，表现成「initialize 超时 120 秒」。必须用
`read1(n)`（缓冲区有数据就立即返回）。

### `lab dl` —— 下载的唯一入口：选源 → 测速 → 判断要不要继续（2026-11-18 加）

```
lab dl "https://a/xxx.zip" "https://b/xxx.zip" -o D:\tmp\xxx.zip --max-minutes 20
lab dl "https://a/xxx.zip" --probe-only        # 只测速和预估，不下载
```

一次调用做完三步，**替代以前手写的 curl/wget**：

1. **选源**：把给的每个 URL 都 `curl -sIL` 拿 `content-length`（取最后一个，跟着 302 走）。
2. **测速**：每个源各下 8 MB 到临时文件，**落盘量真实字节**算速度（不信任 curl 的 `speed_download` 字段）；
   少于 100 KB 一律判「错误页/被拒」并报 `HTTP xxx，只拿到 N 字节`——这是 `nettest` 缺的那层校验。
3. **判断**：`总大小 / 实测速度` 估分钟数，**超 `--max-minutes` 就 exit 3 停下**，并给三条路（继续加预算 / 换源 / 放弃）。
   不超才下，下完校验字节数，对上了才 `os.replace` 到目标路径。

**退出码**：0 = 下完且校验通过；1 = 失败或字节数不符；2 = 用法错；3 = 超预算（**没下任何字节，目标文件与 `.part` 都不存在**）。

**为什么要有它**：2026-11-17 手写 curl 试五个源花 20 分钟；同一天 FFmpeg 那个 192.5 MB 的包下到 47.2 MB 断了 152 MB，
才发现「下载一个文件」在我脑子里被归类成了肌肉记忆级操作，**根本没觉得需要查源**。用户 m11537 的原话是：
「它是『选源 + 测速 + 判断要不要继续』——三步，不是一步。这个要做成一个流程。」

**判据**：只要准备敲 `curl` / `wget` / `Invoke-WebRequest` 去下一个**还没测过**的东西，就是跳过了它。

### `lab nettest` —— 下载前先量吞吐，别凭 HEAD 延迟选源（2026-11-06 加）

```bash
lab nettest "https://mirrors.aliyun.com/xxx.zip" "https://download.blender.org/xxx.zip"
```

各下前 8 MB 实测吞吐（`curl -r 0-8M -w '%{speed_download}'`），按速度倒序排名，最快的标 `← 用它`。

**为什么要有它**：2026-11-02 的速查表里就写着「下载先测三个源」，2026-11-06 装 Blender
时**还是先选了阿里云镜像**（因为 HEAD 延迟最低 236 ms），下到 93.9 MB 只有 0.38 MB/s
才发现不对，换官方源 7 MB/s——**那条记忆 4 天里生效 0 次**。

**实测复现差距**：`nettest` 跑同一对 URL，阿里云 **274 KB/s**、官方 **2.5 MB/s**（差 9 倍）。
HEAD 延迟和真实吞吐根本不是一个东西——镜像站对小请求响应快，对大文件可能限速。

**判据**：**要下 >20 MB 的东西、或要在几个镜像里挑一个，先跑它**。这不是记忆里的建议，
是命令；跑一下 10 秒，比事后发现慢 10 倍再重下便宜得多。

### `lab recall` —— 开工第一步：按任务自动提词并检索记忆库（2026-11-05 加）

```bash
lab recall "给 dsh-env-doctor 加一个记忆阈值检查"    # 整句贴，自动提词
lab recall "插件不生效" --top 10                    # 多看几条
lab recall --terms 插件 软链 重启                   # 手动指定检索词
lab recall --audit                                  # 最近 7 天到底有没有在用
```

**为什么要有这条命令**：2026-11-05 把 6 条低价值记忆降到了 3/5（不再每轮注入
system prompt），它们只能靠检索叫出来。但「提词靠我主观挑、搜不到和没搜看起来
一样」——用户原话「太过笼统，不够有保障」，所以把三个动作压成一条可复现的命令：

1. **提词是算出来的**：中文 2-gram + 英文/数字整词；停用词、跨词虚词碎片
   （「了不」「不生」这种从「装了不生效」切出来的）都在提词阶段就切掉。
2. **零命中是退出码 1**，并且明确打「零命中——按新任务处理」。这是和
   `memory_search` 最大的区别：空列表分不清「确实没有」和「我忘了搜」，
   退出码分得清。
3. **每条命中标 `[N/5]` + 命中了哪些词**，末尾单独标出「其中 N 条是 3/5 或更低」
   ——那批正是平时不注入、只有检索能带出来的。

**它保证的是「不漏」，不是「排序完美」**：宁可多列几条让我自己判断，也不要因为
算法觉得不相关就漏掉一条真正有用的旧结论。所以没用 IDF——实测 IDF 会把
**稀有的垃圾 2-gram**（「忆库」「库优」）权重抬高，命中数从 18/34/33 涨到
48/57/75，反而更吵。稀有 ≠ 相关。

**审计**：每次调用往 `~/.dsh/memory/.recall.log` 追加一行（时间/提词/命中数）。
`--audit` 读它算「最近 N 天跑了几次、零命中几次、两次之间最长空档几小时」——
这是判断「机制有没有空转」的唯一证据，不靠我说。

### `lab blender` —— 用 Blender 的 Python API 建模/渲染/导出 GLB（2026-11-06 加）

```bash
lab blender check                          # 验证安装（版本 / 自带 python / 目录大小）
lab blender demo                           # 最小样例：倒角立方体 → GLB，约 2 秒
lab blender run 实验\blender-demo\lamp.py   # 跑自己的建模脚本（--timeout 默认 600s）
```

**为什么要有它**：2026-11-06 做雨夜便利店时只有「Three.js 手写坐标」一条路——能做
「一眼认得出是什么」，但做不了真正的圆管、倒角、厚度、真实光照和阴影，全是薄壳盒子。
装完 **Blender 4.5.15 LTS**（便携版 `D:\work\tools\blender\`，888 MB，删目录即卸载）
补上这一维。首次跑要 46 秒编译 shader，之后同一会话 3–4 秒出图。

**脚本约定**：`import bpy` 直接可用（Blender 自带 python 3.11，不用配 `sys.path`）；
要报产物就 `print("OUTPUT::" + 绝对路径)`，lab 会抓出来报大小；参数用
`sys.argv[sys.argv.index('--') + 1:]` 取。

**三个坑**：
1. Blender 的 stdout 是 **UTF-8**，`subprocess.run(text=True)` 默认按系统 **GBK** 解码
   → 中文路径全变一串乱码字符（如 CP936 把 UTF-8 字节拆成两个汉字），产物检测报「不存在」。必须显式 `encoding="utf-8"`。
2. **倒角 modifier 要 `modifier_apply`** 才导出得出去，否则 GLB 里没有倒角；
   `obj.scale = (...)` 之后要 `transform_apply(scale=True)`。
3. 相机对准目标用 **`TRACK_TO` 约束**，别手调 `rotation_euler`（试错成本高，
   第一版只拍到杆子下半截）。

**什么时候用**：要圆管 / 倒角 / 打光渲染 / 交模型资产（GLB）时用 Blender；
只是「快速画个能拖拽看的示意图」→ Three.js 单文件（32 KB、零依赖、双击就开）更快更轻。

**装法**（如果要重装）：`curl.exe -L -C -` 从 **官方源** `download.blender.org` 下
`blender-4.5.15-windows-x64.zip`（**1702 KB/s**；阿里云镜像只有 224 KB/s，别用），
解压后把内层目录移到 `tools\blender\`。

### `lab img` —— 一个入口收五个生图脚本（2026-11-17 加）

```bash
lab img status                                     # 服务在不在跑 + 显存/温度/利用率
lab img serve --background                         # 起服务（19 秒就绪）；--stop 关；不带参走前台
lab img gen "prompt" [--lora tarot:0.85]           # 文生图（可叠加多个 --lora；--draft 走 cfg 1.0 草稿）
lab img i2i <源图> --prompt "..." --denoise 0.40   # 图生图/整图重绘
lab img up <源图>                                  # 放大到 2048（denoise 0.40 保脸）
lab img refine <源图> --prompt "..."               # 锁脸精修（MediaPipe 找脸，脸区不参与采样）
lab img text <图> "字条" [--pos top] [--small]     # 底部加白色圆角字条
lab img list                                       # 本地有哪些 Lora
```

**为什么要有它**：五个脚本（`comfy_lora.py` / `comfy_img2img.py` / `comfy_upscale.py` /
`comfy_refine.py` / `comfy_test.py`）各自有 argparse，参数、默认值、输出目录都不一样。
**治的不是「能不能用」，是「我记不记得有它」**——散装脚本的失败模式是「想不起来存在」。

**设计取舍**：只做**参数映射 + 转发**（`subprocess.run` 到底层脚本），底层脚本保持可单独调用。
代价是它不理解底层——所以 `--help` 里每条都写清触发信号，而不是罗列参数。

**三个坑（都踩在 2026-11-17 凌晨）**：
1. `serve --background` 若用 `subprocess.run` 等 powershell 退出，会**永远等**——
   ComfyUI 继承了调用方的 stdout 管道。必须 `Popen(..., DEVNULL)` 且 `start-comfy.ps1`
   里 `Start-Process` 要 `-RedirectStandardOutput/-RedirectStandardError`。
2. **绝不能调 `comfy_kitchen.disable_backend("cuda")`**——torch 加载后改分配器后端会触发
   `cudaMallocAsync != native` 的 `CUDAAllocatorConfig` 断言（记忆 `mem_mwjbokl3_28729d` 早写过，
   是脚本没跟上）。
3. 在 `lab.py` 里注册外部模块的子命令，`selfcheck` 的「扫 `sub.add_parser` 源码」口径会漏掉它
   → 已改成运行时取 `build_parser()` 的 `choices`。

**什么时候用**：任何「要一张图」的事。**图里要准确文字别用生图**（模型会画错字），用 `lab img text`。

## 两个硬坑（都踩过）

### 1. `.cmd` 必须是 CRLF

`write` 工具写出的是 **LF** 换行。cmd.exe 解析 LF-only 的批处理会错乱：

```
'-' is not recognized as an internal or external command
'ves' is not recognized as an internal or external command
'age:' is not recognized as an internal or external command
```

（`'age:'` 是 `Usage:` 被吃掉一半的结果 —— 字符会丢。）

修法：

```powershell
$c = [System.IO.File]::ReadAllText($f) -replace "`r?`n", "`r`n"
[System.IO.File]::WriteAllText($f, $c, (New-Object System.Text.UTF8Encoding $false))
```

### 2. 不能用 dot-source 定义函数

想做的本来是 PowerShell 函数（`. lab.ps1` 之后 `py xxx.py`），但 DSH 的 CC Safety Net 会拦：

```
BLOCKED by CC Safety Net
Rule: analysis.dynamic-shell-source
Segment: . D:\work\tools\lab\lab.ps1
```

字面路径和变量都拦。所以**只能走 PATH 上的 `.cmd`**，不能靠 profile/函数。

## 还没收的

**2026-11-01 收编结果**：`tools/lab` 从 **37 个文件降到 9 个**。28 个一次性脚本归档到 `D:\work\备份\_scratch\lab-20261101\`（**转移不删**，随时能拿回来）；`_count_tools.py` 改名成 `tool_stats.py` 与仓库里的版本对齐。剩下 9 个：`lab.py` / `lab.ps1` / `README.md` / `release-plan.txt` / `gen_pkg_index.py` / `git_commit.py` / `read_session.py` / `session_grep.py` / `tool_stats.py`。

判据不是「多久没跑过」，是**「下一次同类事情会不会再需要它」**——`lab ci` 和 `lab plugins` 是每次发版都会用，`_classify.py` 是一次性的 306 包分类、跑完就结束。

`gh-login` 里还有几类没动，因为它们的接口还没稳定：

- **发布流水线**（6 个）：`_stage_repo.py`、`_scrub_repo.py`、`_scrub_repo2.py`、`_stage2.py`、`_stage3.py`、`_sec_scan.py`
- **提交推送**（8 个）：`_commit_push*.py`、`_fix_commit.py`、`_sync_final.py` …（`ghctl sync` 已覆盖大部分）
- **Release**（3 个）：`_make_release.py`、`_rel_v130.py`、`_verify_tree.py`
- **补丁脚本**（7 个）：`_patch_*.py`、`_fix_*.py`

### `lab sync` —— 「同步一下自身状态」时该跑的那一条（2026-11-18 加）

```bash
lab sync --type capability --subject "lab dl|下载三步"        # 完整报告：每面命中几处 + 各处首行数字
lab sync --type config --subject "bili" --check               # 只输出一行结论（给 lab commit 用）
lab sync --type bugfix --subject "ffmpeg" --json              # 机器可读
```

`--type` 四种：`config`（改配置）/ `capability`（加了新能力）/ `bugfix`（修 bug）/ `experiment-fail`（实验失败）。

**它测什么**：**必写的面只有一个——记忆库**。它是唯一「不写就永久丢」的面，是下一个我唯一能读到的地方。其余几面按**建议**列出：缺了只提示、不改退出码、不阻断提交。

**为什么收窄（2026-11-18 当天改的第二遍）**：原来按「`config` 要记忆+机制文档、`capability` 要记忆+路线库+索引台账+回写」判，结果一次小改动就报三个红——**那不是在报警，是在制造假警报**，最后人只会学会无视它。这和第一版（固定六面）被否掉是同一个病，只是换了个触发条件。

**核心不是「你改了几面」，是「这几面之间有没有自相矛盾」**：同一件事在一处写「55K」、另一处写「47K」，光看「有没有」查不出来，摆在一起才看得见。2026-11-18 就是这么发现 `lab dl` 建好后能力清单和回写都没同步的。

**回写面用专用判据，不搜关键词（同一天改）**：`tier_matcher.path_options(subject)` 把主语映射到相关域，再看 `选路记录.jsonl` 里有没有一条 `event=pick` 的 `used` 域落在这些域里。**原来的错**：扫整行文本要求 note 含主语，于是「计划任务报 Last Result 0 但队列 5 天没动…」这种真回写，因为没写插件名被判「缺回写」——**工具要求 note 能被搜到，而不是真的回写了**，这是本末倒置。

**`--acknowledge` 给「这次确实没用到路线库」一个正当出口**：

```bash
lab sync --acknowledge writeback --reason "这次只改文档，没走路线库"
```

往 `选路记录.jsonl` 追加 `{"event":"skip","at":...,"target":...,"reason":...}`。**不给出口，人就会为过检查造数据**——那比漏写更糟。

**`--subject` 支持 `|` 分隔多个叫法**：同一实体常在不同地方叫不同名字，只写一种会漏搜——实测搜 `qwen2.5-coder` 找不到能力清单里那句「本地模型能不能接进 DSH」，补上多关键词才命中。

**它不测什么**：不判断该不该这么做，只显示各处怎么说的。句子对不对、要不要改，是我看了报告自己的事。

**用户原话（m15986）**：「以后我说同步一下自身状态(或其他相同类似的话)的时候都按这种方式。这个流程来。」→ 听到这句话就**先跑 `lab sync`**，不是先写记忆。

**`--check` 的语义（2026-11-18 收窄）**：只在「记忆库没写」时 `exit=1`；建议面缺只输出 `[OK] 必写面齐（建议面还差：…）`。给 `lab commit` 用时不阻断提交。

**已挂进 `lab commit`**：`_sync_remind(staged)` 按 `--files` 里的文件名给提示（`tier_domains.py`→capability、`cordis.patch.yml`→config、`SKILL.md`→确认能力清单）。它只提醒不自动跑——因为 `--type` 要人判断。

### `lab memcheck` —— 找记忆与执行版「说了同一句话」的地方（2026-11-17 加）

```bash
lab memcheck                       # 默认：记忆库 × SKILL.md，阈值 0.65
lab memcheck --min-ratio 0.3       # 只看「重复句占这条记忆 >= 30%」的（比分数有用）
lab memcheck --id mem_xxx          # 只看一条
lab memcheck --json                # 机器可读
```

**它测什么**：记忆里的某句话，在以 `SKILL.md` 为代表的「执行版」里是否也有一句高度重合的（最长公共子串 / 较短句长 >= 阈值）。**为什么要工具**：人工找的机制缺陷不是「找不到」，是「想不起来去比对」——2026-11-17 人工只找到 3 条，还是用户先点了方向才找到的。

**它不测什么（重要）**：**分数 1.00 只说明「有一句完全重合」，不等于整条记忆是副本。** 2026-11-17 首次跑出 55 条 >= 0.65，抽查 12 条（分数最高 4 + 重复句最多 4 + 实质词密度 0 的 4）**全部不是副本**。三类误报：
- **命令名重合**（`lab selfcheck` / `lab assets` / `lab recall --audit`）
- **判据原文被两处引用**（记忆里是引用，正文有 SKILL.md 没有的实例）
- **事实性记忆**（用户偏好、放弃过的方案、项目现状——本来就没有判据词）

**正确用法（当清单用，不当判据用）**：`--min-ratio 0.3` 挑出重复句占比高的 → 逐条 `io.open(memories.json)` 读正文 → 判「哪边更完整」：记忆只有标题+原话、SKILL.md 有步骤 → 记忆改指针；记忆有 SKILL.md 没有的细节 → **该补的是 SKILL.md**（反过来）。

**同日教训**：我一开始把系统提示里自动注入的那行记忆**索引**（`- 标题 〔tags〕id`）当成了记忆正文，判出「3 条只有标题+一句原话」——那行是**为省上下文设计的摘要**，正文在 `~/.dsh\memory\memories.json`，一条几百到一千多字。**判「是不是副本」必须读正文，不能看索引行。**

这些不急着收：先让它们跑几次，看清哪些参数是固定的、哪些是真变量，再定接口。**先有用法，再有工具**，反过来会设计出一个没人用的工具。
