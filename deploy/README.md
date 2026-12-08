# VPS への配備手順（Xserver VPS / Ubuntu 24.04 想定）

アプリ・PostgreSQL・Caddy（HTTPS証明書を自動取得）を Docker で1台のVPSに載せます。
DBのポートは外部に公開しません。

## 0. 事前に用意するもの
- VPS（メモリ2GB以上、Ubuntu 24.04、SSH鍵でログインできる状態）
- 独自ドメイン `cbtsy.com`（バリュードメイン）。下の「DNS設定」を済ませておく
- VPSのパケットフィルターで 22 / 80 / 443 番ポートを開放

## DNS設定（バリュードメイン）
1. バリュードメインにログイン →「ドメイン」→「ドメインの設定操作」→ `cbtsy.com` の「DNS/URL」
2. ネームサーバーがバリュードメインのもの（`ns1.value-domain.com` 等）になっていることを確認
3. DNS設定欄に次の2行を入れて保存（`xxx.xxx.xxx.xxx` は VPS の IP アドレス）
```
a @ xxx.xxx.xxx.xxx
a www xxx.xxx.xxx.xxx
```
反映には数分〜数時間かかります。反映後に起動すると、HTTPS証明書が自動で取得されます。

## 1. Docker のインストール
```bash
sudo apt update && sudo apt -y upgrade
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER   # いったんログアウトして入り直す
```

## 2. アプリの配置
```bash
sudo mkdir -p /opt/spi && sudo chown $USER /opt/spi
git clone <このリポジトリのURL> /opt/spi
cd /opt/spi
cp .env.example .env
# ランダムな値を生成して .env の POSTGRES_PASSWORD と SECRET_KEY に貼る
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
nano .env
```

## 3. 起動と初期化
```bash
docker compose up -d --build
docker compose exec app python manage.py init-db
docker compose exec app python manage.py create-superadmin <運営者ID>
```
`https://cbtsy.com/` にトップページが表示されれば成功です。

## 4. 既存データ（Render）の移行 — 1回だけ
Render 側は **読み取り専用** で接続するので、旧データは変更されません。
Render の管理画面で DB の「External Database URL」をコピーして実行します。
```bash
# まず dry-run（何も書き込まずに件数だけ確認）
docker compose exec app python scripts/migrate_from_render.py \
  --old "<RenderのExternal URL>" \
  --school-code h111310700041 --school-name "浦和専門学校" --dry-run
# 問題なければ --dry-run を外して本実行
```
移行後:
- 旧「先生」アカウントは「学校管理者」になります
- 全員、旧パスワードで1回ログインした直後に新しいパスワードの設定を求められます
- 「パスワード未設定（要再発行）」と表示された学生は、管理画面から再発行してください
- 新しい環境で動作を確認できたら、Render のサービスとDBを停止します

## 5. バックアップ（毎日）
```bash
chmod +x deploy/backup.sh
crontab -e
# 追記:
30 3 * * * /opt/spi/deploy/backup.sh >> /opt/spi/backups/backup.log 2>&1
```
バックアップは `/opt/spi/backups/` に14日分保存されます。
**VPSが故障したときに備えて、ときどき手元のPCなど別の場所にもコピーしてください。**

復元するとき:
```bash
gunzip -c backups/spi_YYYYMMDD_HHMM.sql.gz | docker compose exec -T db psql -U spi -d spi
```

## 6. 更新（新しいバージョンを反映）
```bash
cd /opt/spi && git pull
docker compose up -d --build
docker compose exec app python manage.py init-db   # テーブル追加があっても安全
```
