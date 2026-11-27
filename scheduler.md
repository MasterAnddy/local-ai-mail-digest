# 定时任务说明

本项目推荐把两个命令拆开运行：

- 每小时扫描一次：`python main.py scan`
- 每天固定时间发送一次日报：`python main.py digest --refresh`

如果你更喜欢一次完成，也可以直接每天执行：

- `python main.py daily-run`

## Linux / macOS `cron`

先确认项目目录，例如：

```bash
cd /path/to/local_ai_mail_digest
```

编辑 crontab：

```bash
crontab -e
```

示例：

```cron
# 每小时扫描一次未读邮件，并对 P1 立即推送
0 * * * * cd /path/to/local_ai_mail_digest && /usr/bin/python3 main.py scan >> logs/scan.log 2>&1

# 每天 20:30 发送摘要，发送前再刷新一次
30 20 * * * cd /path/to/local_ai_mail_digest && /usr/bin/python3 main.py digest --refresh >> logs/digest.log 2>&1
```

## Windows 任务计划程序

建议建两个任务。

### 任务 1：每小时扫描

- 程序：`python`
- 参数：`main.py scan`
- 起始于：`C:\path\to\local_ai_mail_digest`
- 触发器：`每天`，`重复任务间隔 1 小时`

### 任务 2：每天发送日报

- 程序：`python`
- 参数：`main.py digest --refresh`
- 起始于：`C:\path\to\local_ai_mail_digest`
- 触发器：`每天 20:30`

如果你使用虚拟环境，可以把程序改成：

- `C:\path\to\local_ai_mail_digest\.venv\Scripts\python.exe`

## Docker

### 启动 Web 面板

```bash
docker compose up -d web
```

### 手动执行一次日报

```bash
docker compose run --rm daily-run
```

### 用宿主机调度 Docker

Linux `cron` 示例：

```cron
0 * * * * cd /path/to/local_ai_mail_digest && docker compose run --rm daily-run python main.py scan
30 20 * * * cd /path/to/local_ai_mail_digest && docker compose run --rm daily-run python main.py digest --refresh
```

## 推荐策略

- 稳定优先：`每小时 scan` + `每天 digest --refresh`
- 如果只想简单部署：`每天 daily-run`
- 如果 Telegram 刷屏太多：把扫描任务改成 `python main.py scan --no-send-p1`
