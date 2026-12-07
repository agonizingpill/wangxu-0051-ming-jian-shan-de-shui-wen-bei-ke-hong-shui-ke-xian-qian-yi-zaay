-- 040_method_selection.sql
-- 估高法比选：签卡地点/迟到标记、比选工作表留存、全网选法的版本化策略。

-- 往次签卡按河街/山口分组；迟到记录以 late 标记或比选截止时间剔除。
ALTER TABLE inscription_cards ADD COLUMN IF NOT EXISTS site text;
ALTER TABLE inscription_cards ADD COLUMN IF NOT EXISTS late boolean NOT NULL DEFAULT false;

-- 每次比选生成的工作表（报告 JSON + 中文 Markdown + 台账指纹）。
CREATE TABLE IF NOT EXISTS method_comparisons (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cutoff timestamptz,
    params jsonb NOT NULL DEFAULT '{}'::jsonb,
    report jsonb NOT NULL,
    worksheet_md text NOT NULL,
    ledger_hash char(64) NOT NULL,
    chosen_method text NOT NULL CHECK (chosen_method IN ('idw','nearest')),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 全网唯一的当前策略（单行）；激活在事务内更新，中断回滚则旧版继续生效。
CREATE TABLE IF NOT EXISTS method_policy_state (
    id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    active_method text NOT NULL CHECK (active_method IN ('idw','nearest')),
    active_version bigint NOT NULL DEFAULT 0,
    updated_by text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    note text
);

-- 策略版本历史（v0 为代码内始终保留的旧版距权估高）。
CREATE TABLE IF NOT EXISTS method_policy_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version bigint NOT NULL UNIQUE,
    method text NOT NULL CHECK (method IN ('idw','nearest')),
    actor text NOT NULL,
    comparison_id bigint REFERENCES method_comparisons(id),
    note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO method_policy_state (id, active_method, active_version, updated_by, note)
VALUES (1, 'idw', 0, 'system', '旧版默认：距权估高（domain/idw.py）')
ON CONFLICT (id) DO NOTHING;

INSERT INTO method_policy_history (version, method, actor, note)
VALUES (0, 'idw', 'system', '旧版默认：距权估高（domain/idw.py 始终保留，切换中断时回退）')
ON CONFLICT (version) DO NOTHING;
