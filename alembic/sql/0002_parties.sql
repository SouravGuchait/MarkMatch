CREATE TABLE counterparties (
  cpty_id              VARCHAR(16) NOT NULL,
  name                 VARCHAR(100) NOT NULL,
  statement_fx_source  VARCHAR(16) NOT NULL,
  valuation_method     VARCHAR(16) NOT NULL,
  PRIMARY KEY (cpty_id),
  CONSTRAINT ck_cp_fx     CHECK (statement_fx_source IN ('WMR_1600','ECB_1415')),
  CONSTRAINT ck_cp_method CHECK (valuation_method IN ('OIS_DISC','LIBOR_FALLBACK'))
) ENGINE=InnoDB;

CREATE TABLE trades (
  trade_id        VARCHAR(16) NOT NULL,
  cpty_id         VARCHAR(16) NOT NULL,
  instrument      VARCHAR(8) NOT NULL,
  ccy             CHAR(3) NOT NULL,
  notional_local  DECIMAL(20,4) NOT NULL,
  maturity_date   DATE NOT NULL,
  direction       VARCHAR(8) NOT NULL,
  booking_ref     VARCHAR(32) NOT NULL,
  cpty_ref        VARCHAR(32) NOT NULL,
  PRIMARY KEY (trade_id),
  UNIQUE KEY uq_trade_booking  (booking_ref),
  UNIQUE KEY uq_trade_cpty_ref (cpty_id, cpty_ref),
  KEY idx_trade_cpty_instr (cpty_id, instrument),
  CONSTRAINT fk_trade_cpty FOREIGN KEY (cpty_id) REFERENCES counterparties (cpty_id),
  CONSTRAINT ck_trade_instr CHECK (instrument IN ('FX_FWD','IRS')),
  CONSTRAINT ck_trade_dir   CHECK (direction IN ('BUY','SELL')),
  CONSTRAINT ck_trade_notional CHECK (notional_local > 0)
) ENGINE=InnoDB;

CREATE TABLE valuations_internal (
  trade_id      VARCHAR(16) NOT NULL,
  val_date      DATE NOT NULL,
  mtm_local     DECIMAL(20,4) NOT NULL,
  fx_rate_used  DECIMAL(18,10) NOT NULL,
  fx_source     VARCHAR(16) NOT NULL,
  mtm_usd       DECIMAL(20,4) NOT NULL,
  method        VARCHAR(16) NOT NULL,
  PRIMARY KEY (trade_id, val_date),
  KEY idx_vi_date (val_date),
  CONSTRAINT fk_vi_trade FOREIGN KEY (trade_id) REFERENCES trades (trade_id),
  CONSTRAINT ck_vi_rate   CHECK (fx_rate_used > 0),
  CONSTRAINT ck_vi_source CHECK (fx_source IN ('WMR_1600','ECB_1415')),
  CONSTRAINT ck_vi_method CHECK (method IN ('OIS_DISC','LIBOR_FALLBACK'))
) ENGINE=InnoDB;

CREATE TABLE statements_cpty (
  cpty_id            VARCHAR(16) NOT NULL,
  cpty_ref           VARCHAR(32) NOT NULL,
  val_date           DATE NOT NULL,
  asof_date          DATE NOT NULL,
  instrument         VARCHAR(8) NOT NULL,
  ccy                CHAR(3) NOT NULL,
  maturity_date      DATE NOT NULL,
  direction          VARCHAR(8) NOT NULL,
  notional_reported  DECIMAL(20,4) NOT NULL,
  mtm_local          DECIMAL(20,4) NOT NULL,
  fx_rate_used       DECIMAL(18,10) NOT NULL,
  fx_source          VARCHAR(16) NOT NULL,
  mtm_usd            DECIMAL(20,4) NOT NULL,
  method             VARCHAR(16) NOT NULL,
  account_ref        VARCHAR(32) NOT NULL,
  PRIMARY KEY (cpty_id, cpty_ref, val_date),
  KEY idx_sc_cpty_date (cpty_id, val_date),
  CONSTRAINT fk_sc_cpty FOREIGN KEY (cpty_id) REFERENCES counterparties (cpty_id),
  CONSTRAINT ck_sc_instr  CHECK (instrument IN ('FX_FWD','IRS')),
  CONSTRAINT ck_sc_dir    CHECK (direction IN ('BUY','SELL')),
  CONSTRAINT ck_sc_rate   CHECK (fx_rate_used > 0),
  CONSTRAINT ck_sc_source CHECK (fx_source IN ('WMR_1600','ECB_1415')),
  CONSTRAINT ck_sc_method CHECK (method IN ('OIS_DISC','LIBOR_FALLBACK')),
  CONSTRAINT ck_sc_asof   CHECK (asof_date <= val_date)
) ENGINE=InnoDB;

CREATE TABLE fx_rates (
  source              VARCHAR(16) NOT NULL,
  ccy                 CHAR(3) NOT NULL,
  rate_date           DATE NOT NULL,
  rate_to_usd         DECIMAL(18,10) NOT NULL,
  rate_kind           VARCHAR(20) NOT NULL DEFAULT 'synthetic_fixing',
  anchor_snapshot_id  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  origin              VARCHAR(24) NOT NULL DEFAULT 'normal',
  PRIMARY KEY (source, ccy, rate_date),
  CONSTRAINT fk_fx_snapshot FOREIGN KEY (anchor_snapshot_id) REFERENCES market_data_snapshots (snapshot_id),
  CONSTRAINT ck_fx_source CHECK (source IN ('WMR_1600','ECB_1415')),
  CONSTRAINT ck_fx_kind   CHECK (rate_kind = 'synthetic_fixing'),
  CONSTRAINT ck_fx_origin CHECK (origin IN ('normal','planted_dislocation')),
  CONSTRAINT ck_fx_rate   CHECK (rate_to_usd > 0)
) ENGINE=InnoDB;
