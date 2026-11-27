# 本地 AI 邮件分级 + Telegram 每日推送

[日本語](README.md)

一个默认本地运行、零付费 API 依赖的邮件分级系统。它会通过 IMAP 抓取未读邮件，优先使用 Ollama 本地模型分类，失败时自动回退到规则引擎，并通过 Telegram 发送日报和可选的 P1 即时提醒。

## 适用场景

- 多邮箱统一收敛未读邮件
- 本地 AI 邮件优先级分级
- 求职 / 面试 / 合同 / 安全邮件优先关注
- 钓鱼风险启发式检测
- 通过 Web 面板复核结果并持续学习你的偏好

## 离线演示模式（3 分钟免配置体验）

如果您只想快速体验效果，无需配置任何真实邮箱账号、Telegram Bot 或本地 Ollama 实例，可直接运行离线演示模式：

```bash
python main.py demo
```

演示模式特性与安全保证：
- **零外部依赖**：内置 18 封涵盖日、英、中三语的合成邮件样本（`demo/sample_emails.yaml`），包含招聘面接、猎头スカウト、合同审查、高危钓鱼欺诈、社交通知等多种典型场景。
- **数据库完全隔离**：演示数据与配置仅写入 `demo/` 目录下的独立 SQLite 数据库（`demo/demo_mail_digest.db`），绝不触碰生产数据库（`data/mail_digest.db`）或覆盖 `.env` 中的账户配置。
- **规则隔离**：演示模式下的规则修改与学习建议仅写入 `demo/rules.generated.demo.yaml`，基础规则 `rules.yaml` 严格保持只读，不影响生产规则文件。
- **零网络与外部调用**：启动时自动清空 Telegram Token 与 Chat ID，不发起 IMAP 邮件拉取，不连接本地或远端 Ollama 模型，所有邮件通过规则引擎确定性完成初判与评分。
- **内置人工修正样例**：预置典型人工修正记录（如将スカウト邮件上调至 P1、将自动化通知下调至 P3），便于直接预览学习统计页面。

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
- 每周根据人工修正生成 `rules.generated.yaml`
- 用人工修正记录评估分类准确率（混淆矩阵 + 回归检测）
- 改完规则后可对历史邮件重跑分类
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

首次向导默认只要求你填写：

- Telegram Bot Token
- Telegram Chat ID
- Ollama 地址
- 可选的 LLM API Key
- 主模型 / fallback 模型

邮箱账户可以随后在 Web 面板的 `/accounts` 页面里添加，不必手改 `.env`。

### 1. 安装 Ollama 并准备模型

先确认 Ollama 中已有主模型，并准备一个轻量 fallback 模型：

```bash
ollama list
ollama pull phi4:latest
```

把 `.env` 里的 `PRIMARY_MODEL` 与 `MODEL_PRIORITY_LIST` 第一项设为 `ollama list` 显示的精确标签；项目模板默认使用 `qwen3.8:27b-q5`。

### 2. 创建虚拟环境

```bash
cd local_ai_mail_digest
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

必须填写：

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `PRIMARY_MODEL`
- `FALLBACK_MODEL`

可选填写：

- `OLLAMA_API_KEY`
- `UI_LANG=zh`（Web 面板界面语言，可选 `zh` 或 `ja`，默认 `zh`）

如果你不想手工编辑邮箱账户，可以先只填上面这些字段，然后：

1. `python main.py web`
2. 打开 [http://127.0.0.1:8765/accounts](http://127.0.0.1:8765/accounts)
3. 在页面里添加 Gmail / Outlook / QQ / 企业邮箱账户

如果你想把扫描范围固定在某个日期之后，可以在 `.env` 里加入：

```env
SCAN_SINCE_DATE=2026-01-01
```

常见 IMAP 服务器：

- Gmail: `imap.gmail.com:993`
- Outlook: `outlook.office365.com:993`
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
2. 通过 Ollama `/api/tags` 探测本地已安装模型
3. 如果 `USE_STRONGEST_AVAILABLE=true`，优先选择列表中排位最高且已安装的模型
4. 如果机器 CPU / 内存超过阈值，或上一次主模型推理超过 `MODEL_DEGRADE_LATENCY_SECONDS`，优先降级到 `FALLBACK_MODEL`
5. 如果 Ollama 调用失败或模型输出非法 JSON，自动回退到规则引擎

这套策略比“盲目自动探测最强模型”更稳，因为真正的“最强”由你的配置顺序定义。

### 高负载程序运行时暂停 AI 分类

当检测到配置的高负载程序（例如游戏或视频剪辑软件）运行时，系统会保持后台静默并暂停邮件 AI 分类；程序退出后自动继续，不会漏掉原计划的晨报或晚报。默认配置的进程列表为空（即默认不暂停）。相关配置如下：

```dotenv
PAUSE_WHEN_PROCESS_RUNNING=true
PAUSE_PROCESS_NAMES=game.exe,video_editor.exe
PAUSE_CHECK_INTERVAL_SECONDS=15
```

扫描过程中检测到目标程序启动时，当前正在执行的单次模型请求会先结束，随后暂停。可以在 `PAUSE_PROCESS_NAMES` 中配置需要检测的进程名称，多个程序用英文逗号分隔。

## 多邮箱配置方式

当前实现支持两种方式：

- 推荐：在 `.env` 中使用 `MAIL_ACCOUNT_1_*`、`MAIL_ACCOUNT_2_*`
- 可选：使用 `MAIL_ACCOUNTS_JSON`

示例已经写在 `.env.example` 里。

`.env` 中的邮箱账户仅在数据库中尚不存在该邮箱地址时插入。已有记录不会被 `.env` 或扫描覆盖，因此在 Web 面板 `/accounts` 中所做的修改（启用状态、VIP / 白名单 / 黑名单、IMAP 设置等）始终优先生效。如需修改已有账户，请在 Web 面板中编辑；仅修改 `.env` 不会更新已入库的账户。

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
- 若需要全量重新拉取并重新分类，可执行 `python main.py scan --reclassify`。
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

直接写入 `rules.generated.yaml`：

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

默认是 **rules-only**：不调用 Ollama。这样评估可复现、几秒钟跑完，
而且分级结果本来大部分就是规则层决定的。

### 重跑历史邮件的分类

规则改完之后，旧邮件不会自动重新分类。要重跑：

```bash
python main.py scan --reclassify
```

这个模式会**自动关闭 P1 即时推送**，避免几个月前的邮件重新触发一遍 Telegram 轰炸。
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
- 跨站请求防护：状态变更请求（POST 等）若 `Origin` 或 `Referer` 属于其他站点，直接返回 403 拒绝，防止外部网页向本地面板跨站提交表单；未携带此类标头的非浏览器请求（如 curl）正常放行。比对依据 `Host` 请求头，若在面板前配置反向代理必须保留并透传 `Host`
- 输入参数校验：非法输入（未知规则列表、空值、未指定账户名的账户级规则、非法等级或风险值）返回 400 与错误提示，而非服务端错误
- 账户级联删除：在面板中删除邮箱账户时，会同步级联清理该账户已存储的邮件、分类结果、推送记录与人工修正记录

## 关键词计分方式

关键词匹配有两条规则，都在 `rules.yaml` 的 `scoring` 里可调：

**1. 英文关键词按词边界匹配**

纯 ASCII 关键词会被包上 `\b`，中日文关键词保持子串匹配（中日文没有词边界可锚定）。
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

为什么要改：旧的 `sum` 让命中「数量」压过命中「重要性」。
一封促销信可以叠出 -234 分的权重，把 +18 的 VIP 加权彻底淹没；
而一封面试信同时命中 `面试` 和 `面试邀请`，同一个信号被算了两次。
同样一封 VIP 发来的促销信，权重总和从 -198 降到 -52。

改动会不会让你的分类结果变化？会。改完之后跑：

```bash
python main.py evaluate            # 看修好/仍错/被改坏三个计数
python main.py scan --reclassify   # 确认无误后再重跑历史邮件
```

## 规则回归测试

`tests/fixtures/classification_cases.yaml` 里是一组带标注的合成邮件，
每一条都写明它在防哪个已经量测过的缺陷。

```bash
pytest tests/test_rules_regression.py -v
```

这些是合成样本，**通过率不是准确率**，它只是一道闸门：
以后改规则时如果把已经修好的缺陷改回去，这里会红。
真实准确率仍然只能靠 `python main.py evaluate` 跑你自己的修正记录。更新规则后推荐运行评估命令对比实际修正效果。

标了 `known_gap` 的用例是已知还没修好的，会显示成 xfail，并写明卡在哪里。
此前标注的两个已知缺陷 `colleague_mail_mentioning_a_brand` 与 `newsletter_with_tracking_links` 当前已通过；目前仅 `logistics_update` 仍保留为已知缺陷（xfail）。

### 钓鱼启发式规则特性

- 外部链接按独立域名（host）去重计分，并设有外部链接总分上限封顶，避免含大量第三方追踪链接的电子报等邮件被误判为高风险。
- 正文链接如果指向邮件中提及品牌的官方域名，不计入外部链接。
- 品牌冒充判定：若品牌仅在正文或主题中被提及，必须同时伴随强风险信号（威胁措辞、付款威胁、IP 链接、Punycode 链接、可疑附件、Reply-To 域名不一致，或链接域名仿冒该品牌）才计入品牌冒充；若品牌直接出现在发件人显示名或发件邮箱地址中，则依旧直接判定。
- 提示：部分合法发件域名的主机名包含品牌名但未在官方列表中时（例如 `googlegroups.com`、`amazonaws.com`），可能会被识别为发件域名与品牌不匹配；可在 `rules.yaml` 的 `brand_domains` 中将此类域名补充至对应品牌下。

## 规则学习说明

这不是训练大模型，而是做可解释的弱学习：

- 统计你最近 7 天的人工修正
- 汇总经常被上调 / 下调的发件人、域名、关键词
- 生成 sender/domain/keyword 的权重建议
- 关键词建议生成具备确定性（deterministic），结果稳定可复现
- 每次规则学习会自动替换之前待处理（pending）的建议，避免重复堆积
- 可选写入 `rules.generated.yaml`

学习规则计分特性：

- 学习生成的 `keyword_weights` 中正向权重与负向权重会作为两个独立组分别计分，负向关键词命中不再放大正向关键词的衰减倍数。

默认基础规则在：

- [`rules.yaml`](./rules.yaml)

学习出来的新增规则在：

- [`rules.generated.yaml`](./rules.generated.yaml)

## Telegram 推送内容

日报会按 `P1 / P2 / P3` 分组展示，并包含：

- 发件人
- 主题
- 时间
- 所属邮箱
- 分类等级
- 理由
- 欺诈风险
- 今日统计
- 今日最值得关注摘要

推送去重与重试机制：

- 摘要消息分片若被记录为失败（failed）或跳过（skipped，例如 Telegram 尚未配置或网络故障），下一次执行同一摘要时会重新发送；仅当消息成功发送（sent）后才会记录去重。
- 错误日志和数据库中保存的错误信息均会自动脱敏，去除 Telegram Bot Token。

## 定时执行

详细请看：

- [`scheduler.md`](./scheduler.md)

推荐调度方式：

- 每小时 `python main.py scan`
- 每天固定时间 `python main.py digest --refresh`（晨报/晚报等定时任务均以配置的 `APP_TIMEZONE` 时区计算日期窗口）

## Docker

构建：

```bash
docker compose build
```

启动 Web：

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

- **自动文件过滤**：自动排除 `.git`、`.venv`、`data/`、`exports/`、`logs/`、真实 `.env` 凭证、SQLite 数据库文件（`*.db*`）等开发临时及私密内容，仅打包白名单内的源代码与必要文档。
- **严格安全扫描**：打包前逐行扫描所有文件，检测是否存在 Telegram Bot Token、私钥证书、真实 API Key、配置文件未脱敏密码，以及本地开发者的个人绝对路径（用户主目录路径等）。
- **零泄漏保证**：若检测到任何敏感数据或未替换占位符，打包流程将立即中止并返回退出码 1，确保分享与提交时的绝对隐私安全。

## 目录结构

```text
local_ai_mail_digest/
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
├── rules.generated.yaml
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

```bash
pytest
```

## 注意事项

- Gmail 通常需要应用专用密码
- Outlook / QQ 邮箱也建议优先使用应用专用密码
- 默认只抓取未读邮件，不做“最近 24 小时”限制；邮箱以只读模式访问，邮件在服务器端保持未读
- 单个邮箱故障或单封邮件处理失败不中断整体扫描流程；IMAP 连接设有 60 秒超时
- 如果 Ollama 没启动，系统仍会使用规则引擎继续工作
- SQLite 数据库采用 WAL 模式，支持 Web 面板在后台扫描写入时并发读取。数据库同目录下会生成 `mail_digest.db-wal` 与 `mail_digest.db-shm` 文件；备份或拷贝数据库时，需先停止应用或确保同时复制这三个文件
- 当前没有做附件 OCR，但数据结构已经预留附件信息
- IMAP 密码存储：在 Web 面板中登记的邮箱密码明文保存在 SQLite 数据库中（设计前提为单人本地使用，依赖操作系统用户权限进行隔离保护）

## 后续扩展方向

- 更完整的线程聚合和未读状态回写
- 多用户 / 多 Telegram 频道
- 本地规则编辑器
- OCR / PDF 附件摘要
- 更细粒度的求职阶段标签
