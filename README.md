# ローカル AI メールトリアージ（Local AI Mail Digest）

外部の有料 API に依存せず、メールの分類をローカルで完結させるメールトリアージシステムです。（取得は IMAP、通知は Telegram を使用）

[简体中文](README.zh-CN.md)

---

## 概要

本システムは、日々の受信トレイを整理し、重要メールの見落としを防ぐためのローカルファーストな自動トリアージ基盤です。

- **取得と解析**：複数のメール口座から IMAP 経由で未読メールを取得し、ヘッダーおよび本文を解析します。
- **ハイブリッド分類**：決定論的なルールエンジンとフィッシング検知ヒューリスティクスで初判を行った後、ローカル LLM（Ollama）により重要度（P1 / P2 / P3）を総合判定します（推論失敗時はルールに自動フォールバック）。
- **通知と永続化**：結果を SQLite に保存し、最優先（P1）メールの即時プッシュおよび 1 日の要約ダイジェストを Telegram へ送信します。
- **改善ループ**：ローカル Web パネルで判定理由を確認・手動修正でき、修正履歴から週次でルール改善案を生成します。
- **ローカル処理**：外部の有料 AI API は不要であり、既定の設定ではメール本文が外部サーバーへ送信されることはありません（分類はローカルの Ollama 上で行われ、Telegram にはダイジェスト・通知テキストのみ送信されます）。

---

## 3 分で試す（デモモード）

実メール口座や Telegram、ローカル LLM（Ollama）の準備がなくても、架空のサンプルデータを用いて 3 分で主要機能を体験できるオフラインデモモードを搭載しています。

### 起動手順

1. **仮想環境の準備と依存パッケージのインストール**
   ```bash
   python -m venv .venv
   ```

   - Windows (PowerShell):
     ```powershell
     .venv\Scripts\Activate.ps1
     ```
   - macOS / Linux:
     ```bash
     source .venv/bin/activate
     ```

   ```bash
   pip install -r requirements.txt
   ```

2. **デモの起動**
   ```bash
   python main.py demo
   ```

3. **ブラウザで確認**
   ブラウザで [http://127.0.0.1:8765](http://127.0.0.1:8765) を開きます。

### デモモードで確認できる内容

- **実用的なサンプルデータ**：架空のメール 18 件（日本語・英語・中国語が混在）が投入されます。
- **多様なシナリオ**：採用面接の日程調整やエージェントからのスカウト、業務の設計レビュー、技術週刊誌やセール情報、PayPal を装った高リスクなフィッシング詐欺例が含まれます。
- **手動修正と学習統計の例**：あらかじめ手動修正のサンプルが登録されており、Web パネルの「学習統計」タブで修正傾向やルール提案を確認できます。
- **日本語 UI**：Web パネルは既定で日本語表示（`ja`）されます。

### 安全性の保証

- **本番 DB の完全保護**：デモデータはすべて `demo/demo_mail_digest.db` に保存され、本番データベース（`data/mail_digest.db`）や `.env` の口座設定には一切アクセスしません。
- **ルールの隔離**：基本ルール（`rules.yaml`）は読み取り専用として扱われ、デモ中のルール変更は `demo/rules.generated.demo.yaml` にのみ記録されます。
- **外部通信ゼロ**：Telegram 送信は無効化され、IMAP 接続や Ollama への問い合わせは行われません。全メールはルールエンジンにより決定論的かつ安全に即時分類されます。

デモ環境の再初期化や言語切り替えも可能です：
```bash
python main.py demo --reset        # デモ DB をリセットして再構築
python main.py demo --lang zh      # UI 言語を中国語に切り替え
python main.py demo --no-web       # データ投入のみ行い Web サーバーは起動しない
```

---

## 主な機能

- **マルチアカウント IMAP 受信**：複数メールボックスを順に処理し、既定では未読状態を維持したままスキャン。
- **ルール ＋ LLM ハイブリッド判定**：高速かつ決定論的なルール処理と、文脈を汲み取るローカル LLM の協調。
- **フィッシング詐欺の独自検知**：Reply-To 不一致、Punycode、直接 IP リンク、ブランド偽装などをヒューリスティクス解析。
- **Telegram 連携**：P1 メールの即時プッシュ通知、および朝夕の定期日報ダイジェスト送信。
- **ローカル Web パネル**：判定結果一覧、重要度・リスクの絞り込み、詳細な判定根拠の閲覧、ワンクリック手動修正。
- **手動修正からの週次ルール学習**：ユーザーの修正傾向から送信者・ドメイン・キーワードの重み案を自動算出。
- **再現可能な精度評価ハーネス**：強ラベル（手動修正）と弱ラベル（未修正データ）を分離した混同行列の測定。
- **提出用パッケージ自動作成**：トークンや個人パスの混入を防ぐシークレットスキャン付き zip 生成ツールを付属。

---

## アーキテクチャ

システム全体の処理フローは以下のとおりです。

```mermaid
flowchart TD
    A["IMAP サーバー群"] -->|未読メール取得| B["email_fetcher.py"]
    B -->|EmailMessage| C["classifier.py"]
    C -->|送信者・本文・リンク| D["phishing_detector.py (フィッシング判定)"]
    C -->|VIP / キーワード / 減衰スコアリング| E["rules_engine.py (ルールエンジン)"]
    D -->|PhishingAssessment| E
    E -->|初判スコア・タグ| C
    C -->|プロンプト構築| F["model_router.py"]
    F -->|優先度順モデル選択（高負荷・遅延時は軽量モデルへ）| G["Ollama (ローカル LLM)"]
    G -.->|JSON 判定結果| C
    G -.-|Ollama 停止・タイムアウト・不正な JSON| H["ルールエンジンへ安全フォールバック"]
    H -.-> C
    C -->|安全マージ| I["storage.py (SQLite / WAL)"]
    I -->|P1 即時プッシュ / 毎日ダイジェスト| J["telegram_notifier.py"]
    I -->|可視化・手動修正・アカウント管理| K["webapp.py (Web パネル)"]
    K -->|ユーザーの手動修正| L["weekly_learning.py"]
    L -->|重み提案 / rules.generated.yaml| E
```

### 主要モジュール一覧

| モジュール | 役割 |
| :--- | :--- |
| [`main.py`](main.py) | CLI エントリポイントおよび各サブコマンドのディスパッチ・引数解析 |
| [`email_fetcher.py`](email_fetcher.py) | IMAP 経由でのメール受信、ヘッダー解析、エンコーディング判定、本文・リンク抽出 |
| [`rules_engine.py`](rules_engine.py) | スコアリングと単語境界・減衰マッチングに基づく決定論的ルール分類 |
| [`phishing_detector.py`](phishing_detector.py) | 送信ドメイン、不審リンク、偽装指標を評価するフィッシング検知ヒューリスティクス |
| [`model_router.py`](model_router.py) | ローカル Ollama モデルの探索、優先度選択、高負荷時の安全なフォールバック |
| [`classifier.py`](classifier.py) | ルール判定、フィッシング判定、LLM 推論の実行と安全マージ規則の適用 |
| [`storage.py`](storage.py) | SQLite（WAL モード）によるメール、判定履歴、通知状態、修正記録の永続化 |
| [`telegram_notifier.py`](telegram_notifier.py) | Telegram への P1 即時通知および日報ダイジェスト送信（トークン脱敏・リトライ対応） |
| [`webapp.py`](webapp.py) | FastAPI / Jinja2 によるローカル Web パネル（CSRF 防止ミドルウェア搭載） |
| [`weekly_learning.py`](weekly_learning.py) | ユーザーの手動修正履歴に基づくルール重み提案の週次弱学習 |
| [`evaluation.py`](evaluation.py) | 強ラベル（修正履歴）と弱ラベル（未修正データ）を分離した混同行列と回帰評価 |
| [`demo_mode.py`](demo_mode.py) | 外部依存ゼロで動作する独立オフラインデモ環境の構成とサンプル投入 |
| [`ui_i18n.py`](ui_i18n.py) | Web パネルの日中多言語対応（メッセージカタログおよびロケール切り替え） |
| [`tools/make_submission_zip.py`](tools/make_submission_zip.py) | ポートフォリオ提出用 zip の生成と機密情報・個人パスの自動スキャン |

---

## 設計で重視した点

1. **ローカル優先とプライバシー保護** ([`classifier.py`](classifier.py), [`model_router.py`](model_router.py))
   メール本文は外部クラウド API へ送信せず、端末上の Ollama インスタンスで処理します。Ollama が停止していてもルールエンジンで分類を継続します。
2. **ルール＋LLM＋人間による協調判断** ([`classifier.py`](classifier.py), [`prompts.py`](prompts.py))
   LLM に単独で最終判断を委ねず、ルール判定結果を安全マージします。求職・VIP・高リスクフィッシング判定は P3 への降格を禁止し、不確実な場合は保守的に P2 に寄せる安全弁を設けています。
3. **判定の説明可能性（Explainability）** ([`rules_engine.py`](rules_engine.py), [`storage.py`](storage.py))
   ブラックボックスなスコアだけでなく、ヒットした個別ルール（加減点）、フィッシングトリガー理由、モデルの要約理由をすべてデータベースに保持し、Web パネル上で可視化します。
4. **モデル優先度ルーティングと高負荷時の退避** ([`model_router.py`](model_router.py), [`runtime_guard.py`](runtime_guard.py))
   インストール済みモデルから優先度順に最適なものを選択し、CPU / メモリ逼迫時や応答遅延時は軽量モデルへ自動降格します。また、指定プロセス（ゲーム等）稼働時は推論を一時停止して VRAM を解放します。
5. **厳密な評価設計（強ラベルと弱ラベルの分離）** ([`evaluation.py`](evaluation.py))
   手動修正メール（強ラベル：偏りがあるため絶対精度ではなく改定前後の比較用）と、一定期間放置されたメール（弱ラベル：回帰検知用）を明確に分けて評価します。テストの通過率は「再発防止ゲート」であり、全体の分類精度とは区別しています。
6. **運用上の耐障害性** ([`main.py`](main.py), [`email_fetcher.py`](email_fetcher.py), [`telegram_notifier.py`](telegram_notifier.py))
   特定口座のエラーが他口座のスキャンを阻害しない障害分離、未分類メールのみ本文を取得する I/O 最適化、タイムゾーンを考慮した日報範囲計算、送信失敗メッセージの再送制御を徹底しています。
7. **多層防御セキュリティ** ([`webapp.py`](webapp.py), [`telegram_notifier.py`](telegram_notifier.py), [`tools/make_submission_zip.py`](tools/make_submission_zip.py))
   ローカル Web パネルへの CSRF / クロスサイトリクエストの拒否、ログおよび DB からの Bot Token 自動脱敏、成果物 zip 化時の秘密情報・個人環境パスの自動検査を備えています。

※設計判断の背景や数式、詳細な仕様については [docs/DESIGN.ja.md](docs/DESIGN.ja.md) をご参照ください。

---

## 技術スタック

- **言語**：Python 3.11+（推奨: Python 3.12）
- **Web フレームワーク**：FastAPI, Uvicorn, Jinja2
- **データベース**：SQLite3（WAL モード有効）
- **メール通信**：標準ライブラリ `imaplib`, `email`
- **AI / 推論**：Ollama（REST API）
- **HTTP / HTML 解析**：requests, BeautifulSoup4
- **設定・データ**：PyYAML, python-dotenv
- **システム監視**：psutil
- **テスト**：pytest
- **コンテナ**：Docker, Docker Compose（任意）

---

## 実運用のセットアップ

実際のメールアカウントや Telegram と連携して稼働させる手順です。

### 1. 環境変数の設定
`.env.example` をコピーして `.env` を作成します：
```bash
cp .env.example .env
```
主要な設定項目：
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: 通知送信先の Telegram 情報
- `PRIMARY_MODEL`, `FALLBACK_MODEL`: Ollama 上のモデル名（例: `qwen3.8:27b-q5`, `phi4:latest`）
- `UI_LANG`: Web パネルの表示言語（`ja` または `zh`、既定値: `zh`）
- `APP_TIMEZONE`: 日報の日付範囲に使うタイムゾーン（既定値: `Asia/Tokyo`）

### 2. データベースの初期化と起動
```bash
# データベースの初期化
python main.py init-db

# Web パネルを起動してアカウントを追加
python main.py web
```
ブラウザで [http://127.0.0.1:8765/accounts](http://127.0.0.1:8765/accounts) を開き、Gmail や Outlook などの口座情報（IMAP ホスト、ポート、アプリパスワード）を登録します。  
※`.env` に記載したアカウントはデータベースに未登録の場合のみ取り込まれます。既存アカウントの変更や有効化／無効化は Web パネル側の設定が優先されます。

### 3. スキャンと日報の実行
```bash
# 未読メールを 1 回スキャン
python main.py scan

# 蓄積された未読メールから日報を送信（直前にスキャンを実行）
python main.py digest --refresh

# スキャンと日報を一括実行
python main.py daily-run
```

### 4. 定期実行の設定
- **Windows**：付属の [`register_windows_tasks.ps1`](register_windows_tasks.ps1) を実行することで、定期スキャン（15分間隔）および朝夕の日報送信タスクをタスクスケジューラに一括登録できます。
- **Docker**：`docker compose up -d web` で Web パネルを常駐させ、cron 等から `docker compose run --rm daily-run` を定期実行します。

※各コマンドのオプションや詳細な設定手順については [README.zh-CN.md](README.zh-CN.md) も併せてご参照ください。

---

## CLI コマンド

[`main.py`](main.py) で提供されているサブコマンド一覧です。

| コマンド | 概要と主なオプション |
| :--- | :--- |
| `demo` | 仮想サンプルを用いて外部接続なしで動作するオフラインデモを起動（`--reset`, `--no-web`, `--lang ja\|zh`, `--host`, `--port`） |
| `init-db` | SQLite データベースおよび必要なテーブル・インデックスを初期化 |
| `scan` | IMAP よりメールを取得して分類・保存（`--limit N`, `--all`, `--no-send-p1`, `--since YYYY-MM-DD`, `--reclassify`） |
| `digest` | 集計されたメールの日報ダイジェストを Telegram へ送信（`--refresh`, `--from-date`, `--to-date`, `--all-status`, `--label`） |
| `scheduled-digest` | 定期タスク用の朝報（前日分）または夕報（当日分）を送信（`--kind morning\|evening`） |
| `startup-catchup` | PC 起動時にスキャンを実施し、電源断等で未送信だった朝報・夕報があれば補完送信 |
| `daily-run` | スキャンと日報送信の一連フローをまとめて 1 回実行（`--limit N`, `--since YYYY-MM-DD`） |
| `learn` | 直近の手動修正履歴を集計し、ルールの重み調整提案を生成（`--days N`, `--apply`） |
| `evaluate` | ユーザーの修正履歴（強ラベル）と未修正データ（弱ラベル）を用いて精度と回帰を検証（`--days N`, `--with-model`, `--json`, `--output FILE`） |
| `export` | 分類結果をエクスポート（`--format csv\|json`, `--output FILE`） |
| `delete-account` | 指定したメールアドレスのアカウント設定および関連履歴データを削除（`--email ADDR`） |
| `web` | ローカル管理用 Web パネルを起動（`--host HOST`, `--port PORT`） |

---

## テスト

リグレッションテストおよび各モジュールの単体テストを実行します：

```bash
pytest
```

- **テストスイートの構成**：
  - 各モジュール（ルールエンジン、フィッシング検知、分類器、ストレージ、Telegram 通知、Web パネル、週次学習、提出用 zip パッケージャ等）の単体テスト。
  - `tests/fixtures/classification_cases.yaml` に定義された合成メールによるルール回帰テスト。
- **環境隔離**：
  - 全テストは [`tests/conftest.py`](tests/conftest.py) により開発環境の `.env` やローカルデータから隔離された一時ディレクトリ上で実行されます。
- **既知の課題の管理**：
  - 回帰テスト内で `known_gap` が付与されたケースは `xfail`（期待される失敗）として処理されます。
- **実データの精度評価**：
  - 合成テストの通過率はシステム全体の正確度ではありません。ユーザー自身の実環境における分類精度を測定するには、`python main.py evaluate` を使用します。

---

## 既知の制約と今後の展望

- **物流通知の分類閾値（`logistics_update`）**：`base_score`（50点）が P2 の閾値（45点）を上回っているため、減点シグナルのない物流状況通知が P2 に留まる既知のギャップ（`known_gap`）が存在します。今後、実運用での手動修正データを蓄積した上で閾値のキャリブレーションを行う予定です。
- **添付ファイルの解析範囲**：添付ファイルの拡張子による危険度判定は行っていますが、PDF や画像の OCR による本文抽出・要約は行っていません。
- **P1 即時通知の再送制限**：P1 メールの即時プッシュが Telegram API の障害等で規定リトライ回数を超えて失敗した場合、後続のスキャンで再送は行われません（日報ダイジェストには通常通り掲載されます）。
- **ブランドを含む正当ドメインの扱い**：`brand_domains` に未登録の正当なサブドメイン（例: `googlegroups.com`, `amazonaws.com`）は、送信ドメイン不一致として判定される場合があります（`rules.yaml` への追加登録で回避可能）。
- **多言語表示の仕様**：Web パネルの操作画面、タグ、標準的なルール理由は [`ui_i18n.py`](ui_i18n.py) により表示時に日本語化されますが、ローカル LLM が生成した自由記述の理由や未定義のテキストは、モデルの出力言語（中国語プロンプト起因の中国語等）のまま表示されます（データベースには原文がそのまま保持されます）。
- **IMAP パスワードの保存**：Web パネルで登録したパスワードは SQLite に平文で保存されます（ローカル単独利用が前提で、OS のユーザー権限で保護されます）。

---

## ディレクトリ構成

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
    ├── test_*.py（単体テスト・回帰テスト）
    └── fixtures/
        └── classification_cases.yaml
```

---

個人開発プロジェクトです（AI コーディング支援を活用）。
