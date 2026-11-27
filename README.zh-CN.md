# 本地 AI 邮件分级 + Telegram 每日推送

[日本語](README.md)

一个默认本地运行、零付费 API 依赖的邮件分级系统。它通过 IMAP 获取未读邮件，先用规则判定，再结合 Ollama 的结果分级。推理失败时保留规则结果，配置 Telegram 后可发送日报和 P1 即时提醒。

## 适用场景

- 多邮箱统一收敛未读邮件
- 本地 AI 邮件优先级分级
- 求职 / 面试 / 合同 / 安全邮件优先关注
- 钓鱼风险启发式检测
- 通过 Web 面板复核结果并持续学习你的偏好

## 离线演示模式

在项目根目录按下文安装 `requirements.txt` 中的依赖后，即可体验合成邮件的分类和复核，无需准备真实邮箱、Telegram Bot 或 Ollama。

```bash
python main.py demo
```

演示数据与启动流程如下。

- 程序先读取指定或默认的 `.env` 和环境变量，解析账户配置并创建配置中的数据与导出目录。账户 JSON 格式错误会在这一步中断启动。
- 随后切换到虚构账户和独立数据库 `demo/demo_mail_digest.db`，清空 Telegram 发送配置。程序从 `demo/sample_emails.yaml` 加载 18 封中、日、英合成邮件，用规则完成分类，无需连接 IMAP、Telegram 或 Ollama。
- 基础规则默认从 `rules.yaml` 读取，演示中的规则变更写入 `demo/rules.generated.demo.yaml`。
- 新建的演示数据库有 2 条人工修正和 0 条规则建议。在“学习统计”页运行学习后，可以查看根据修正生成的建议。

常用演示参数：
```bash
python main.py demo --reset        # 重置并重新播种演示数据库
python main.py demo --no-web       # 仅播种数据，不自动启动 Web 面板
python main.py demo --lang zh      # 指定 Web 面板语言（默认: ja，可选: zh, ja）
python main.py demo --host 0.0.0.0 # 自定义监听地址（默认: 127.0.0.1）
python main.py demo --port 8765    # 自定义监听端口（默认: 8765）
```
启动后在浏览器打开 [http://127.0.0.1:8765](http://127.0.0.1:8765) 即可进入 Web 面板体验。

## 技术选型

- Python 3.11+
- 推荐环境：Python 3.12
- Python 3.11 兼容
- Python 3.13 可以尝试，但不是默认推荐环境
- sqlite3
- IMAP
- Ollama
- FastAPI + Jinja2
- requests

## 功能清单

- 多邮箱 IMAP 抓取，默认只处理未读邮件
- SQLite 去重、通知状态、人工修正和规则学习记录
- Ollama 模型优先级路由
- 规则引擎兜底分类
- VIP 发件人 / 域名加权
- 求职专项识别
- 钓鱼 / 欺诈风险评分与触发原因
- Telegram 每日摘要 + 可选 P1 即时推送
- 本地 Web 面板查看、筛选、修正、导出、管理规则（支持中日双语界面）
- 在 CLI 或 Web 面板运行学习，按近期人工修正生成规则建议
- 用同一批人工修正比较规则改动前后的分类结果，并检查未修正样本的分类变化
- 规则更新后，按扫描条件从 IMAP 重新获取并分类邮件
- 开箱即用的离线演示模式（`demo`）
- 作品集提交包构建与敏感信息扫描工具（`tools/make_submission_zip.py`）

## 快速开始

### Windows 一键启动

如果你在 Windows 上，最省事的方式是直接运行：

```powershell
py start.py
```

也可以双击：

```text
start.bat
```

如果你想继续用 PowerShell 脚本，正确写法是：

```powershell
.\start.ps1
```

它会自动：

- 创建 `.venv`
- 安装依赖
- 运行首次配置向导
- 初始化数据库
- 启动 Web 面板

向导会询问 Telegram 通知参数、Ollama 地址、可选的 API 密钥和模型名。只有启用 Telegram 通知时才需要填写 Bot Token 与 Chat ID。模型名有默认值。

上述入口使用 `%LOCALAPPDATA%\SharedProjects\local_ai_mail_digest` 下的 `.env`、虚拟环境和 `data`。首次运行 `py start.py` 或 `start.bat` 时，会优先复制项目根目录已有的 `.env`。`start.ps1` 则从 `.env.example` 创建本机配置。若已运行向导，请编辑本机的 `.env`，并在 `/accounts` 检查已入库的示例账户。

### 1. 安装 Ollama 并准备模型

先确认 Ollama 中已有主模型，并准备一个轻量 fallback 模型：

```bash
ollama list
ollama pull phi4:latest
```

把 `.env` 里的 `PRIMARY_MODEL` 与 `MODEL_PRIORITY_LIST` 第一项设为 `ollama list` 显示的精确标签；项目模板默认使用 `qwen3.8:27b-q5`。

### 2. 创建虚拟环境

```bash
cd local-ai-mail-digest
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Linux / macOS:

```bash
source .venv/bin/activate
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
```

### 4. 配置环境变量

复制并编辑配置：

```bash
cp .env.example .env
```

Windows PowerShell 也可以用：

```powershell
Copy-Item .env.example .env
```

- 需要 Telegram 通知时填写 `TELEGRAM_BOT_TOKEN` 和 `TELEGRAM_CHAT_ID`。
- 使用模型时，`PRIMARY_MODEL` 和 `FALLBACK_MODEL` 可保留默认值，也可以按已安装的模型调整。`OLLAMA_API_KEY` 仅在所选服务需要认证时填写。
- `UI_LANG` 控制 Web 面板的语言，可选 `zh` 或 `ja`，默认 `zh`。

在首次启动前，把示例账户替换为自己要使用的邮箱，并删除或禁用其余示例。模板中的第一个账户默认启用。`python main.py web` 允许环境中没有邮箱账户，可在[账户管理页面](http://127.0.0.1:8765/accounts)添加或编辑账户。`scan`、`daily-run` 等命令在打开数据库之前会检查环境配置，其中至少要有一个账户。

如果你想把扫描范围固定在某个日期之后，可以在 `.env` 里加入：

```env
SCAN_SINCE_DATE=2026-01-01
```

常见 IMAP 服务器：

- Gmail: `imap.gmail.com:993`
- Outlook.com 的 IMAP 需要 OAuth2。当前程序使用密码或应用专用密码执行 IMAP LOGIN，暂不支持 Outlook.com。
- QQ 邮箱: `imap.qq.com:993`
- 企业邮箱: 按你服务商提供的 IMAP 参数填写

### 5. 初始化数据库

```bash
python main.py init-db
```

### 6. 执行一次扫描

```bash
python main.py scan
```

### 7. 发送一次摘要

```bash
python main.py digest --refresh
```

### 8. 启动本地 Web 面板

```bash
python main.py web
```

默认访问：

- [http://127.0.0.1:8765](http://127.0.0.1:8765)

## 模型路由策略

系统不会把模型写死成单模型，而是走优先级路由：

1. 读取 `MODEL_PRIORITY_LIST`
2. 通过 Ollama 的 `/api/tags` 查询指定服务上已安装的模型
3. 如果 `USE_STRONGEST_AVAILABLE=true`，优先选择列表中排位最高且已安装的模型
4. 如果机器 CPU / 内存超过阈值，或上一次主模型推理超过 `MODEL_DEGRADE_LATENCY_SECONDS`，优先降级到 `FALLBACK_MODEL`
5. 如果 Ollama 调用失败或模型输出非法 JSON，自动回退到规则引擎

推理请求发送到 `OLLAMA_BASE_URL`（默认 `http://127.0.0.1:11434`），包含账户名和邮箱地址、发件人、主题以及最多 3,000 字的正文等信息。将地址改为其他主机后，该主机会收到这些字段。

### 高负载程序运行时暂停 AI 分类

默认进程列表为空。配置后，扫描在开始以及处理下一封邮件前检查目标进程。检测到目标时会等待，并尝试卸载已配置且驻留的 Ollama 模型。进程退出后继续扫描，依赖这次扫描的日报可能推迟。

```dotenv
PAUSE_WHEN_PROCESS_RUNNING=true
PAUSE_PROCESS_NAMES=game.exe,video_editor.exe
PAUSE_CHECK_INTERVAL_SECONDS=15
```

已发出的模型请求会先结束。需要检测多个进程时，用英文逗号分隔进程名。

## 多邮箱配置方式

当前实现支持两种方式：

- 推荐：在 `.env` 中使用 `MAIL_ACCOUNT_1_*`、`MAIL_ACCOUNT_2_*`
- 可选：使用 `MAIL_ACCOUNTS_JSON`

示例已经写在 `.env.example` 里。

启动时按邮箱地址把环境配置中尚未入库的账户加入数据库，已入库账户的 IMAP 设置、VIP 名单等可在 Web 面板修改。扫描时先读取数据库里已启用的账户。如果数据库没有账户，或者所有账户都已停用，就使用环境配置里仍启用的账户。要停用某个账户，请同时核对 Web 面板及环境配置中的启用状态。

## CLI 命令

### 离线演示模式

```bash
python main.py demo
python main.py demo --reset --lang ja
python main.py demo --no-web
```

### 初始化数据库

```bash
python main.py init-db
```

### 扫描未读邮件

```bash
python main.py scan
```

只扫描 `2026-01-01` 之后的邮件：

```bash
python main.py scan --since 2026-01-01
```

限制拉取的新邮件数量（跳过已分类邮件后最多下载最新的 N 封）：

```bash
python main.py scan --limit 50
```

抓取所有邮件而不是仅未读：

```bash
python main.py scan --all
```

禁用 P1 即时推送：

```bash
python main.py scan --no-send-p1
```

直接删除残留的假账号：

```bash
python main.py delete-account --email you@gmail.com --email you@outlook.com
```

扫描机制说明：

- 邮箱始终以只读模式打开，邮件在服务器端保持未读状态。
- 常规扫描会先批量拉取匹配邮件的 Message-ID 标头，跳过数据库中已分类的邮件，仅对新邮件下载完整内容。若邮件缺少 Message-ID 或标头获取失败，出于可靠性考虑会完整下载该邮件，不在存疑时跳过。
- `--limit N` 作用于跳过已分类邮件之后，即最多下载 N 封最新的新邮件。
- 加上 `--reclassify` 时，本次从 IMAP 重新拉取的邮件中也包括先前已分类的邮件。
- IMAP 连接超时时间为 60 秒，避免无限等待。
- 容错处理：单个邮箱出现网络、登录或搜索失败时，记录日志后继续扫描后续邮箱；单封邮件在分类或入库时失败会被记录并跳过，不中断其他邮件的处理。

### 发送日报

```bash
python main.py digest --refresh
```

按日期范围过滤：

```bash
python main.py digest --from-date 2026-01-01 --to-date 2026-01-02
```

日报的日期范围（`--from-date`、`--to-date`、定时任务晨报与晚报、默认日期标签）均基于 `.env` 中配置的 `APP_TIMEZONE` 时区计算，而非 UTC。系统在查询数据库时会将本地自然日的起止时间转换为对应的 UTC 时间点进行比对，确保跨天边界准确。

### 一次完成扫描 + 日报

```bash
python main.py daily-run
```

按日期边界执行一次完整流程：

```bash
python main.py daily-run --since 2026-01-01
```

### 规则学习

只生成建议：

```bash
python main.py learn --days 7
```

生成建议并在有建议时写入生成规则文件：

```bash
python main.py learn --days 7 --apply
```

### 评估分类准确率

改规则之前先跑一次，改完再跑一次，用同一批样本比较：

```bash
python main.py evaluate
```

它把两类标签分开算，不混为一谈：

- **强标注**：你在 Web 面板手动改过等级的邮件。修正值就是真值。
  这批样本天然偏向「系统判错的那些」，所以它的准确率**不是**系统在整个收件箱上的准确率，
  只能用来横向比较改动前后。
- **弱标注**：分类完成 N 天以上、你一直没有去改的邮件。这不是真值，只代表「你当时没有反对」。
  唯一用途是回归检测：如果一次规则改动把大量这种邮件翻转了，说明它动到了你本来满意的部分。

报告里会给出：

- 改动前 / 改动后两张混淆矩阵，以及各等级的 precision / recall
- 修好 / 仍然判错 / 被改坏 三个计数
- 仍然判错的具体样本，附上导致判错的规则命中和权重
- 全库的 P1 / P2 / P3 分布（用来发现「什么都判成 P2」这类偏置）

常用参数：

```bash
python main.py evaluate --days 30              # 只看最近 30 天的修正
python main.py evaluate --with-model           # 连模型一起评估（慢很多，且不可复现）
python main.py evaluate --no-accepted          # 跳过弱标注回归检查
python main.py evaluate --json --output report.json
```

默认仅使用规则。用相同的样本、规则与配置重复评估，可以对照每个样本的结果。

### 重新分类符合扫描条件的邮件

`--reclassify` 重新访问 IMAP，并保留当前的筛选范围。默认只取未读邮件，`--all` 可包含已读邮件。`--since` 或配置的起始日期以及 `--limit` 仍然生效。只在本地数据库中留存的邮件不在这次扫描范围内。

```bash
python main.py scan --reclassify
```

重新分类会自动关闭本次 P1 即时推送。
旧的分类记录不会被删除，只是 `is_latest` 置 0，历史仍然可查。

### 导出

```bash
python main.py export --format csv
python main.py export --format json
```

## Web 面板能力

- 查看历史邮件分类结果
- 按时间 / 账户 / 等级 / 风险筛选
- 查看每封邮件的判断原因、规则命中详情、钓鱼触发原因
- 手动修改等级与风险
- 多语言 UI：支持中日双语界面（由 `.env` 中 `UI_LANG=zh|ja` 控制，通过 `ui_i18n.py` 提供国际化文案）
- 管理邮箱账户、IMAP 参数和账户级 VIP / 白名单 / 黑名单
- 管理全局 VIP / 白名单 / 黑名单
- 查看每周修正统计
- 触发规则学习
- 导出 CSV / JSON
- 跨站请求防护：对 POST、PUT、PATCH、DELETE，先检查 `Origin`，缺少时才使用 `Referer`。按协议、主机和有效端口与目标地址对比，不匹配时返回 403。两个标头都缺少时放行。反向代理应保留面板所见的协议与 `Host`。
- 输入参数校验：非法输入（未知规则列表、空值、未指定账户名的账户级规则、非法等级或风险值）返回 400 与错误提示，而非服务端错误
- 账户级联删除：在面板中删除邮箱账户时，会同步级联清理该账户已存储的邮件、分类结果、推送记录与人工修正记录

## 关键词计分方式

匹配边界由代码决定。命中后的组内计分方式在 `rules.yaml` 的 `scoring` 中配置。

**1. 英文关键词按词边界匹配**

对于纯 ASCII 关键词，如果开头或结尾是字母、数字或下划线，代码就在对应一侧加上 `\b`。中日文关键词使用子串匹配。
所以 `sale` 不再命中 `sales@partner.co.jp` 或 `Salesforce`，`like` 不再命中 `liked`，
但 `Weekly Sale` 和 `follow-up` 照常命中。

关键词也不再拿发件地址去比对（`classification_text()` 不含 `sender_email`）。
发件地址仍然驱动 VIP / 白名单 / 黑名单 / `sender_weights` 这些专门的规则。

**2. 同一组关键词不再无上限叠加**

```yaml
scoring:
  keyword_scoring_mode: diminishing   # diminishing | group_max | sum
  keyword_repeat_step: 0.5
  keyword_group_cap: 2.0
```

- `diminishing`（默认）：首个命中给全额权重，同组后续命中各加 `keyword_repeat_step` 倍，
  整组上限 `keyword_group_cap` 倍。多一条证据仍然加分，但不会碾压其他信号。
- `group_max`：每组最多计一次分。
- `sum`：旧行为，每命中一个关键词就加一次分。

例如，同组关键词的基础权重为 16，命中两项时，`sum` 得 32 分。按上面的默认参数，`diminishing` 得 24 分，命中三项后达到 32 分的上限。加分与减分都按这个倍数计算。可在 `tests/test_keyword_scoring.py` 核对输入和预期结果。

改动会不会让你的分类结果变化？会。改完之后跑：

```bash
python main.py evaluate            # 看修好/仍错/被改坏三个计数
python main.py scan --reclassify   # 对符合扫描条件的邮件应用新规则
```

## 规则回归测试

`tests/fixtures/classification_cases.yaml` 里是一组带标注的合成邮件，
每一条都写明它在防哪个已经量测过的缺陷。

```bash
pytest tests/test_rules_regression.py -v
```

这些是合成样本，**通过率不是准确率**，它只是一道闸门：
以后改规则时如果把已经修好的缺陷改回去，这里会红。
要查看规则改动对自己的邮件有何影响，可用 `python main.py evaluate` 对照同一批修正记录，并查看未修正样本的回归结果。

标了 `known_gap` 的用例是已知还没修好的，会显示成 xfail，并写明卡在哪里。
此前标注的两个已知缺陷 `colleague_mail_mentioning_a_brand` 与 `newsletter_with_tracking_links` 当前已通过；目前仅 `logistics_update` 仍保留为已知缺陷（xfail）。

### 钓鱼启发式规则特性

- 链接按主机名去重。普通外部链接的加分合计最多 16 分。IP 链接（每个不同主机 +22）与 Punycode 链接（每个不同主机 +20）另行计分。
- 正文链接如果指向邮件中提及品牌的官方域名，不计入外部链接。
- 品牌冒充判定要求发件域名存在，且不属于配置的该品牌官方域名。满足这一前提时，发件人显示名或地址出现品牌名会加 18 分。如果品牌只出现在主题或正文，还需要强风险信号（如可疑附件或 Reply-To 域名不一致）或仿冒品牌的链接才加分。最终风险等级取决于总分。
- 提示：部分合法发件域名的主机名包含品牌名但未在官方列表中时（例如 `googlegroups.com`、`amazonaws.com`），可能会被识别为发件域名与品牌不匹配；可在 `rules.yaml` 的 `brand_domains` 中将此类域名补充至对应品牌下。

## 规则学习说明

通过 `python main.py learn --days 7` 或 Web 面板的学习按钮运行。若要每周执行，请自行添加每周触发的任务。一次学习会：

- 统计你最近 7 天的人工修正
- 汇总经常被上调 / 下调的发件人、域名、关键词
- 生成 sender/domain/keyword 的权重建议
- 关键词建议生成具备确定性（deterministic），结果稳定可复现
- 有新建议时替换旧的待处理建议。没有修正样本或没有新建议时保留现状
- 指定 `--apply` 或在 Web 面板选择应用时，将本次建议合入生成规则

学习规则计分特性：

- 学习生成的 `keyword_weights` 中正向权重与负向权重会作为两个独立组分别计分，负向关键词命中不再放大正向关键词的衰减倍数。

默认基础规则在：

- [`rules.yaml`](./rules.yaml)

直接运行时，应用学习建议或在 Web 面板添加规则后，默认会在项目根目录写入 `rules.generated.yaml`。这是运行时文件，可能包含发件人和域名。

## Telegram 推送内容

P1 即时通知和日报都会发送发件人、主题、账户名和分类理由。自由文本理由可能包含邮件正文中的信息。日报单列求职邮件，其余按 `P1 / P2 / P3` 分组。日报还展示以下内容：

- 时间、分类等级和处理建议
- 欺诈风险
- 今日统计
- 今日最值得关注摘要

推送去重与重试机制：

- 摘要消息分片若被记录为失败（failed）或跳过（skipped，例如 Telegram 尚未配置或网络故障），下一次执行同一摘要时会重新发送；仅当消息成功发送（sent）后才会记录去重。
- 错误日志和数据库中保存的错误信息均会自动脱敏，去除 Telegram Bot Token。

## 定时执行

详细请看：

- [`scheduler.md`](./scheduler.md)

Windows 注册脚本 `register_windows_tasks.ps1` 会注册每天 08:00 的晨报、19:00 的晚报，以及每 15 分钟一次的扫描（从注册日零时起持续一天）。要让扫描长期运行，请把它的触发器改为“每天”，设置每 15 分钟重复、持续 1 天。

任务使用 `%LOCALAPPDATA%\SharedProjects\local_ai_mail_digest` 下的 `.env` 和 `data`。这个目录在首次运行 `setup_this_pc.ps1` 或 `start.bat` 时创建，账户配置请写在这个目录的 `.env` 中。

需要开机补跑时，另行把 `python main.py startup-catchup` 加入登录任务。它先扫描，再按配置时区尝试发送当天已经到点的晨报和晚报。也可以在自己的调度器中设置每小时执行 `python main.py scan`、每天定时执行 `python main.py digest --refresh`。

## Docker

先在项目根目录准备 `.env`（见上面的配置步骤）。`.dockerignore` 会将 `.env` 和运行时数据排除在构建上下文之外。要使用宿主机上的 Ollama，请将 `OLLAMA_BASE_URL` 设为容器能访问的服务地址。容器中的 `127.0.0.1` 指向容器自身。

构建镜像：

```bash
docker compose build
```

启动 Web 面板后，通过宿主机的 `http://127.0.0.1:8765` 访问。两个服务共享 `data/` 和 `exports/`，生成规则保存在宿主机的 `data/rules.generated.yaml`。首次启动时无需预建此文件。若要沿用项目根目录中已有的生成规则，请先将其复制到 `data/`。

```bash
docker compose up -d web
```

执行一次日报：

```bash
docker compose run --rm daily-run
```

## 提交包打包与敏感信息扫描

项目提供了专用的作品集打包与敏感信息扫描工具 `tools/make_submission_zip.py`：

```bash
# 执行扫描并打包为 dist/local_ai_mail_digest.zip
python tools/make_submission_zip.py

# 仅预检扫描，不生成实际 zip
python tools/make_submission_zip.py --dry-run
```

- 按目录、文件名和扩展名筛选收录内容。`.env`、数据库、导出目录、项目根目录的 `rules.generated.yaml` 和演示生成规则都排除在外。
- 工具检查收录文件中符合特定格式的 Telegram Bot Token、私钥头、部分 API 密钥与个人主目录路径。在指定的配置或 Markdown 文件中，也会检查敏感字段的值，允许空值、`changeme` 等已知占位值。
- 命中阻断规则时返回退出码 1。普通邮箱地址不属于这些阻断规则。可用 `--dry-run` 查看待收录文件清单。

## 目录结构

```text
local-ai-mail-digest/
├── main.py
├── config.py
├── email_fetcher.py
├── classifier.py
├── rules_engine.py
├── model_router.py
├── phishing_detector.py
├── telegram_notifier.py
├── webapp.py
├── storage.py
├── prompts.py
├── models.py
├── runtime_guard.py
├── weekly_learning.py
├── evaluation.py
├── export_utils.py
├── demo_mode.py
├── ui_i18n.py
├── setup_wizard.py
├── start.py
├── start.bat
├── start.ps1
├── run_scheduled_job.ps1
├── register_windows_tasks.ps1
├── rules.yaml
├── rules.generated.yaml  （添加规则或应用学习建议时生成）
├── scheduler.md
├── README.md
├── README.zh-CN.md
├── .env.example
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── demo/
│   └── sample_emails.yaml
├── docs/
│   └── DESIGN.ja.md
├── tools/
│   └── make_submission_zip.py
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── detail.html
│   ├── accounts.html
│   ├── rules.html
│   └── stats.html
└── tests/
    ├── conftest.py
    ├── test_*.py（单元测试与回归测试）
    └── fixtures/
        └── classification_cases.yaml
```

## 运行测试

在项目根目录激活虚拟环境，运行 `python -m pip install -r requirements.txt` 后，以下两种方式都可执行同一套测试。

```bash
pytest
python -m pytest
```

测试把默认 `.env` 的查找位置改为临时路径，结束后恢复环境变量。规则回归测试会读取项目根目录的 `rules.yaml` 及已存在的 `rules.generated.yaml`，可在新克隆的工作目录复现公开规则的结果。

## 注意事项

- Gmail 通常需要应用专用密码
- QQ 邮箱或企业邮箱请按服务商提供的 IMAP 登录方式设置
- 默认只抓取未读邮件，不做“最近 24 小时”限制；邮箱以只读模式访问，邮件在服务器端保持未读
- 单个邮箱故障或单封邮件处理失败不中断整体扫描流程；IMAP 连接设有 60 秒超时
- 如果 Ollama 没启动，系统仍会使用规则引擎继续工作
- SQLite 使用 WAL 模式，后台扫描写入时，Web 面板可以并发读取。锁等待上限为 5 秒。数据库保存正文预览和正文（`MAX_EMAIL_BODY_CHARS` 默认 4,000 字）。备份时停止 Web、扫描和调度任务，关闭数据库连接后复制数据库及仍存在的 WAL 等配套文件。运行中需要一致快照时，使用 SQLite 在线备份 API（Python 的 `sqlite3.Connection.backup`）。
- 当前没有做附件 OCR，但数据结构已经预留附件信息
- IMAP 密码存储：在 Web 面板中登记的邮箱密码明文保存在 SQLite 数据库中（设计前提为单人本地使用，依赖操作系统用户权限进行隔离保护）

## 后续扩展方向

- 更完整的线程聚合和未读状态回写
- 多用户 / 多 Telegram 频道
- 本地规则编辑器
- OCR / PDF 附件摘要
- 更细粒度的求职阶段标签

---

这是使用 AI 编程辅助完成的个人作品。
