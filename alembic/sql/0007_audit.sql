CREATE TABLE audit_chain_heads (
  chain_id    VARCHAR(64) NOT NULL,
  last_seq    BIGINT NOT NULL,
  last_hash   CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  updated_at  DATETIME(6) NOT NULL,
  PRIMARY KEY (chain_id)
) ENGINE=InnoDB;

CREATE TABLE audit_log (
  id                 BIGINT NOT NULL AUTO_INCREMENT,
  chain_id           VARCHAR(64) NOT NULL,
  seq                BIGINT NOT NULL,
  ts                 DATETIME(6) NOT NULL,
  investigation_id   CHAR(36) NULL,
  actor              VARCHAR(64) NOT NULL,
  event_type         VARCHAR(64) NOT NULL,
  payload_canonical  MEDIUMTEXT NOT NULL,
  prev_hash          CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  hash               CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_audit_chain_seq (chain_id, seq),
  KEY idx_audit_inv (investigation_id, seq),
  CONSTRAINT fk_audit_chain FOREIGN KEY (chain_id) REFERENCES audit_chain_heads (chain_id),
  CONSTRAINT ck_audit_seq CHECK (seq >= 1)
) ENGINE=InnoDB;
