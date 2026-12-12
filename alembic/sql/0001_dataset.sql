CREATE TABLE dataset_meta (
  dataset_id          VARCHAR(64) NOT NULL,
  generator_seed      BIGINT NOT NULL,
  market_data_mode    VARCHAR(20) NOT NULL,
  market_snapshot_id  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  manifest_sha256     CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  loaded_at           DATETIME(6) NOT NULL,
  PRIMARY KEY (dataset_id),
  CONSTRAINT ck_dataset_mode CHECK (market_data_mode IN ('synthetic_fixture','massive_fx'))
) ENGINE=InnoDB;

CREATE TABLE market_data_snapshots (
  snapshot_id        CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider           VARCHAR(32) NOT NULL,
  asset_class        VARCHAR(16) NOT NULL,
  start_date         DATE NOT NULL,
  end_date           DATE NOT NULL,
  retrieved_at       DATETIME(6) NULL,
  content_sha256     CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  terms_checked_at   DATETIME(6) NULL,
  permission_status  VARCHAR(16) NOT NULL,
  PRIMARY KEY (snapshot_id),
  CONSTRAINT ck_snap_perm  CHECK (permission_status IN ('not_applicable','unconfirmed','granted','denied')),
  CONSTRAINT ck_snap_dates CHECK (start_date <= end_date)
) ENGINE=InnoDB;

CREATE TABLE market_prices (
  snapshot_id     CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider        VARCHAR(32) NOT NULL,
  ticker          VARCHAR(16) NOT NULL,
  observation_ts  DATETIME(6) NOT NULL,
  rate_date       DATE NOT NULL,
  open_px         DECIMAL(18,10) NULL,
  high_px         DECIMAL(18,10) NULL,
  low_px          DECIMAL(18,10) NULL,
  close_px        DECIMAL(18,10) NOT NULL,
  volume          DECIMAL(24,4) NULL,
  vwap            DECIMAL(18,10) NULL,
  transactions    INT NULL,
  PRIMARY KEY (snapshot_id, ticker, observation_ts),
  KEY idx_mp_ticker_date (ticker, rate_date),
  CONSTRAINT fk_mp_snapshot FOREIGN KEY (snapshot_id) REFERENCES market_data_snapshots (snapshot_id),
  CONSTRAINT ck_mp_close CHECK (close_px > 0)
) ENGINE=InnoDB;
