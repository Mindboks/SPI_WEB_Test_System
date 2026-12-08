# MI RAI / SPI WEB Test System — v3.1.0（複数校対応・有料プラン対応版）

先生がCSVをアップロードするだけで、学生がブラウザで受験できる学校向けのWeb CBTです。
1つのシステムを複数の学校で使えます。学校ごとにURL・アカウント・データを分けて管理します。

## URL の構成
| URL | 内容 |
|---|---|
| `/` | サービス紹介（トップページ）。学校コードを入力してログインへ進む |
| `/s/<学校コード>/login` | 学校ごとのログイン（学生・先生共通）。例: 浦和専門学校 `https://cbtsy.com/s/h111310700041/login` |
| `/s/<学校コード>/student/` | 学生マイページ（受験・結果・就職サポート） |
| `/s/<学校コード>/admin/` | 管理画面（テスト登録・結果・学生CSV・学校設定） |
| `/platform/` | 運営者画面（学校の追加・停止、入金確認・期間延長） |
| `/pricing` `/signup` | 料金ページ、無料体験の申し込み（学校が自分で登録） |
| `/terms` `/privacy` `/legal` | 利用規約・プライバシーポリシー・特定商取引法の表記（下書き） |

## 契約の流れ
1. 学校が `/signup` から申し込む → すぐに学校専用ページができ、30日間の無料体験（学生30名・AI月100回まで）
2. 学校管理者が管理画面「プラン・お支払い」から有料プラン（1・3・6・12ヶ月）を申し込む
3. 運営者が請求書を送り、入金を確認したら運営者画面で「入金確認」→ 利用期間が延長される
4. 期限が切れると新しいテストの登録・受験は止まり、結果の閲覧・CSV出力だけできる

金額・上限は [`core/plans.py`](core/plans.py) の1ファイルで変更できます。

## 権限
| 権限 | できること |
|---|---|
| 運営者 (superadmin) | 学校の追加・停止、最初の学校管理者アカウントの発行 |
| 学校管理者 | 先生の権限すべて ＋ 先生/管理者アカウントの管理、学校設定（名前・ロゴ・色・機能のON/OFF） |
| 先生 | テストCSVの登録・公開・削除、結果の閲覧・CSV出力、学生CSVの取り込み・パスワード再発行・削除 |
| 学生 | 自分のクラスのテストの受験、自分の結果の閲覧 |

## CSV形式
- **問題CSV**: `test_number, test genre, test questions, target, Answer, Answer_1〜Answer_10, Test explanation`
  `Answer` には正解の番号（1〜10）か、選択肢と同じ文字を書きます。登録時に番号へ変換・チェックします。
- **学生CSV**: `学籍番号, 氏名, クラス, 初期パスワード（空欄なら自動発行）`
- どちらも管理画面からサンプルCSVをダウンロードできます。UTF-8 / Shift_JIS のどちらでも読み込めます。

## 技術構成
- Python 3.12 / Flask / PostgreSQL 16 / gunicorn / Caddy（自動HTTPS）/ Docker Compose
- AI: Google Gemini（`GEMINI_API_KEY` が未設定なら定型コメントを表示）。氏名などの個人情報は送りません
- DB設計: [`schema.sql`](schema.sql)　配備手順: [`deploy/README.md`](deploy/README.md)

## ファイル構成
```
app.py               起動・共通設定
core/                DB接続 / 認証・CSRF / CSV読込・採点 / AI
views/               public（トップ）/ platform（運営者）/ school（ログイン）/ student / staff（管理画面）
templates/           画面
schema.sql           テーブル定義
manage.py            init-db / create-superadmin / create-school
scripts/migrate_from_render.py   旧システム(Render)からのデータ移行
tests/               自動テスト
```

## 開発・テスト
```bash
pip install -r requirements.txt pytest
# テスト専用DBを指定（中身は毎回消えるので本番DBは絶対に指定しない）
TEST_DATABASE_URL=postgresql://... pytest -q
# 開発サーバー
APP_ENV=development DATABASE_URL=postgresql://... python manage.py init-db
APP_ENV=development DATABASE_URL=postgresql://... python app.py
```

## 別のPC（学校PCなど）で作業を始める
作業中のブランチは `feature/multi-school` です（`main` は Render で動いている旧版なので、公開の準備ができるまで混ぜないこと）。

1. 必要なもの: [Git](https://git-scm.com/)、[Python 3.12 以降](https://www.python.org/)、VS Code（Claude Code 拡張）
2. 取得:
   ```bash
   git clone https://github.com/Mindboks/SPI_WEB_Test_System.git
   cd SPI_WEB_Test_System
   git switch feature/multi-school
   python -m venv venv
   venv\Scripts\activate          # Mac/Linux は source venv/bin/activate
   pip install -r requirements.txt
   ```
3. 画面を動かして確認したいときは PostgreSQL が必要です（[公式インストーラー](https://www.postgresql.org/download/windows/) か Docker Desktop）。
   用意できたら下の「ローカルで画面を確認する」の手順で起動します。
4. 作業の終わりに `git add -A && git commit -m "..." && git push`、もう一方のPCでは始める前に `git pull`。
   **両方のPCで同時に編集しない**こと（先に pull、終わったら push）。
5. `.env`（パスワード・APIキー）は GitHub に上げません。必要なPCで `.env.example` をコピーして作ります。

## ローカルで画面を確認する（デモデータ）
VS Code の Go Live（Live Server）は HTML をそのまま表示するだけなので、このアプリ（Python）は動きません。
PostgreSQL を用意したうえで、次のように起動してください。
```bash
APP_ENV=development DATABASE_URL=postgresql://.../spi_demo python scripts/seed_demo.py   # デモデータ作成（DBの中身は作り直し）
APP_ENV=development DATABASE_URL=postgresql://.../spi_demo PORT=5000 python app.py
```
ブラウザで http://127.0.0.1:5000 を開きます。デモのパスワードは全員 `demo1234` です。
