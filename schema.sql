-- =====================================================================
-- SPI WEB Test System / MI RAI  複数校対応スキーマ (v3)
--   適用: python manage.py init-db
--   何度実行しても安全（IF NOT EXISTS）
-- =====================================================================

-- ---------------------------------------------------------------------
-- 学校（テナント）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schools (
    id                  SERIAL PRIMARY KEY,
    code                VARCHAR(32)  NOT NULL UNIQUE,      -- URL用: /s/<code>/  (英小文字・数字・ハイフン)
    name                VARCHAR(100) NOT NULL,             -- 表示名
    theme_color         VARCHAR(7)   NOT NULL DEFAULT '#0d6efd',
    login_message       TEXT         NOT NULL DEFAULT '',  -- ログイン画面に表示する案内文
    logo                BYTEA,
    logo_mime           VARCHAR(32),
    ai_comment_enabled  BOOLEAN      NOT NULL DEFAULT TRUE,  -- 結果画面のAIコメント
    motivation_enabled  BOOLEAN      NOT NULL DEFAULT TRUE,  -- 就職サポート（志望動機作成）
    is_active           BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT schools_code_format CHECK (code ~ '^[a-z0-9][a-z0-9-]{1,31}$')
);

-- ---------------------------------------------------------------------
-- ユーザー
--   role: superadmin（運営者・school_idなし）/ school_admin / teacher / student
--   同じ学籍番号が別の学校にあっても衝突しない (school_id, login_id) で一意
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id                    BIGSERIAL PRIMARY KEY,
    school_id             INTEGER      REFERENCES schools(id) ON DELETE CASCADE,
    login_id              VARCHAR(50)  NOT NULL,
    name                  VARCHAR(100) NOT NULL DEFAULT '',
    password_hash         VARCHAR(255),                    -- NULL = 未設定（ログイン不可）
    role                  VARCHAR(20)  NOT NULL,
    class_id              VARCHAR(50),
    must_change_password  BOOLEAN      NOT NULL DEFAULT TRUE,
    is_active             BOOLEAN      NOT NULL DEFAULT TRUE,
    failed_logins         INTEGER      NOT NULL DEFAULT 0,
    locked_until          TIMESTAMPTZ,
    last_login_at         TIMESTAMPTZ,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT users_role_check CHECK (role IN ('superadmin', 'school_admin', 'teacher', 'student')),
    CONSTRAINT users_school_required CHECK ((role = 'superadmin') = (school_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS users_school_login_uq ON users (school_id, login_id) WHERE school_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS users_superadmin_login_uq ON users (login_id) WHERE school_id IS NULL;
CREATE INDEX IF NOT EXISTS users_school_class_idx ON users (school_id, class_id);

-- ---------------------------------------------------------------------
-- テスト
--   target_class = '*' は全クラス対象
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tests (
    id             BIGSERIAL PRIMARY KEY,
    school_id      INTEGER      NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    name           VARCHAR(200) NOT NULL,
    target_class   VARCHAR(50)  NOT NULL,
    duration_min   INTEGER      NOT NULL DEFAULT 30 CHECK (duration_min BETWEEN 1 AND 600),
    is_published   BOOLEAN      NOT NULL DEFAULT TRUE,
    created_by     BIGINT       REFERENCES users(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS tests_school_idx ON tests (school_id, target_class);

-- ---------------------------------------------------------------------
-- 問題
--   choices: 最大10個の選択肢（CSVの Answer_1〜Answer_10 の位置を保持。空欄は ""）
--   answer : 正解の選択肢番号（1〜10）。登録時に番号へ正規化する
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS questions (
    id           BIGSERIAL PRIMARY KEY,
    test_id      BIGINT   NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    q_no         INTEGER  NOT NULL,
    category     VARCHAR(100) NOT NULL DEFAULT '',
    question     TEXT     NOT NULL DEFAULT '',
    target       TEXT     NOT NULL DEFAULT '',
    choices      JSONB    NOT NULL DEFAULT '[]',
    answer       SMALLINT CHECK (answer BETWEEN 1 AND 10),
    explanation  TEXT     NOT NULL DEFAULT '',
    UNIQUE (test_id, q_no)
);

-- ---------------------------------------------------------------------
-- 受験記録（受験中の解答もここに保存＝サーバー側で管理）
--   status: in_progress / submitted / cheated
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS attempts (
    id              BIGSERIAL PRIMARY KEY,
    school_id       INTEGER     NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    user_id         BIGINT      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    test_id         BIGINT      NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    status          VARCHAR(20) NOT NULL DEFAULT 'in_progress',
    question_order  JSONB       NOT NULL DEFAULT '[]',   -- 出題順（questions.id の配列）
    answers         JSONB       NOT NULL DEFAULT '{}',   -- {"<question_id>": "<選択肢番号>"}
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deadline_at     TIMESTAMPTZ NOT NULL,
    submitted_at    TIMESTAMPTZ,
    score           INTEGER,
    correct_count   INTEGER,
    total_count     INTEGER,
    details         JSONB,                               -- {"labels": [...], "scores": [...]}
    comment         TEXT,                                -- AIコメント
    cheat_reason    VARCHAR(200),
    CONSTRAINT attempts_status_check CHECK (status IN ('in_progress', 'submitted', 'cheated'))
);
CREATE INDEX IF NOT EXISTS attempts_school_idx ON attempts (school_id, submitted_at DESC);
CREATE INDEX IF NOT EXISTS attempts_user_test_idx ON attempts (user_id, test_id, status);

-- ---------------------------------------------------------------------
-- v3.1: 契約（無料体験・有料プラン）と利用上限
--   plan: trial（無料体験）/ paid（有料）/ unlimited（運営者が無期限に設定）
--   max_students / ai_monthly_limit が NULL なら上限なし
-- ---------------------------------------------------------------------
ALTER TABLE schools ADD COLUMN IF NOT EXISTS plan             VARCHAR(20) NOT NULL DEFAULT 'trial';
ALTER TABLE schools ADD COLUMN IF NOT EXISTS expires_at       TIMESTAMPTZ;
ALTER TABLE schools ADD COLUMN IF NOT EXISTS max_students     INTEGER;
ALTER TABLE schools ADD COLUMN IF NOT EXISTS ai_monthly_limit INTEGER;
ALTER TABLE schools ADD COLUMN IF NOT EXISTS contact_name     VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE schools ADD COLUMN IF NOT EXISTS contact_email    VARCHAR(254) NOT NULL DEFAULT '';
ALTER TABLE schools ADD COLUMN IF NOT EXISTS contact_phone    VARCHAR(30)  NOT NULL DEFAULT '';
ALTER TABLE schools ADD COLUMN IF NOT EXISTS signup_ip        VARCHAR(64);
DO $$ BEGIN
    ALTER TABLE schools ADD CONSTRAINT schools_plan_check CHECK (plan IN ('trial', 'paid', 'unlimited'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- 有料プランの申し込み（請求書・振込 → 運営者が入金確認して有効化）
CREATE TABLE IF NOT EXISTS billing_requests (
    id            BIGSERIAL PRIMARY KEY,
    school_id     INTEGER     NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    plan_key      VARCHAR(10) NOT NULL,
    months        INTEGER     NOT NULL,
    amount        INTEGER     NOT NULL,           -- 税込金額（円）
    billing_name  VARCHAR(200) NOT NULL DEFAULT '',  -- 請求書の宛名
    note          TEXT        NOT NULL DEFAULT '',
    status        VARCHAR(20) NOT NULL DEFAULT 'pending',
    requested_by  BIGINT      REFERENCES users(id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    paid_at       TIMESTAMPTZ,
    CONSTRAINT billing_status_check CHECK (status IN ('pending', 'paid', 'cancelled'))
);
CREATE INDEX IF NOT EXISTS billing_school_idx ON billing_requests (school_id, created_at DESC);

-- AI利用回数（月ごと）
CREATE TABLE IF NOT EXISTS ai_usage (
    school_id  INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    month      DATE    NOT NULL,
    count      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (school_id, month)
);
