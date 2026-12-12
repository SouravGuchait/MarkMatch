CREATE TABLE breaks (
  break_id          VARCHAR(16) NOT NULL,
  cpty_id           VARCHAR(16) NOT NULL,
  trade_id          VARCHAR(16) NULL,
  cpty_ref          VARCHAR(32) NULL,
  line_key          VARCHAR(32) NOT NULL,
  val_date          DATE NOT NULL,
  side              VARCHAR(20) NOT NULL,
  internal_mtm_usd  DECIMAL(20,4) NULL,
  cpty_mtm_usd      DECIMAL(20,4) NULL,
  abs_diff_usd      DECIMAL(20,4) NOT NULL,
  pct_diff          DECIMAL(12,6) NULL,
  candidate_flags   JSON NOT NULL,
  gate_required     TINYINT NOT NULL,
  dataset_id        VARCHAR(64) NOT NULL,
  detected_at       DATETIME(6) NOT NULL,
  PRIMARY KEY (break_id),
  UNIQUE KEY uq_break_line (cpty_id, line_key, val_date),
  KEY idx_break_date (val_date, cpty_id),
  KEY idx_break_gate (gate_required, val_date),
  CONSTRAINT fk_break_cpty    FOREIGN KEY (cpty_id)    REFERENCES counterparties (cpty_id),
  CONSTRAINT fk_break_trade   FOREIGN KEY (trade_id)   REFERENCES trades (trade_id),
  CONSTRAINT fk_break_dataset FOREIGN KEY (dataset_id) REFERENCES dataset_meta (dataset_id),
  CONSTRAINT ck_break_side CHECK (
       (side = 'BOTH'             AND internal_mtm_usd IS NOT NULL AND cpty_mtm_usd IS NOT NULL)
    OR (side = 'MISSING_CPTY'     AND internal_mtm_usd IS NOT NULL AND cpty_mtm_usd IS NULL)
    OR (side = 'MISSING_INTERNAL' AND internal_mtm_usd IS NULL     AND cpty_mtm_usd IS NOT NULL)),
  CONSTRAINT ck_break_diff CHECK (abs_diff_usd >= 0),
  CONSTRAINT ck_break_gate CHECK (gate_required IN (1,2))
) ENGINE=InnoDB;
