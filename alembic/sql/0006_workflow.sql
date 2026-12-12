CREATE TABLE investigations (
  investigation_id       CHAR(36) NOT NULL,
  break_id               VARCHAR(16) NOT NULL,
  status                 VARCHAR(20) NOT NULL,
  created_by             CHAR(36) NOT NULL,
  idempotency_key        VARCHAR(64) NULL,
  created_at             DATETIME(6) NOT NULL,
  updated_at             DATETIME(6) NOT NULL,
  started_at             DATETIME(6) NULL,
  finished_at            DATETIME(6) NULL,
  hypothesis_cause       VARCHAR(16) NULL,
  hypothesis_confidence  DECIMAL(4,3) NULL,
  reject_count           TINYINT NOT NULL DEFAULT 0,
  replan_count           TINYINT NOT NULL DEFAULT 0,
  failure_reason         VARCHAR(255) NULL,
  tokens_in              BIGINT NOT NULL DEFAULT 0,
  tokens_out             BIGINT NOT NULL DEFAULT 0,
  est_cost_usd           DECIMAL(10,4) NOT NULL DEFAULT 0,
  active_break_id        VARCHAR(16) GENERATED ALWAYS AS (
      CASE WHEN status IN ('QUEUED','RUNNING','AWAITING_GATE1','AWAITING_GATE2','FINALIZING')
           THEN break_id ELSE NULL END) STORED,
  PRIMARY KEY (investigation_id),
  UNIQUE KEY uq_active_break (active_break_id),
  UNIQUE KEY uq_inv_idem (created_by, idempotency_key),
  KEY idx_inv_status (status, created_at),
  KEY idx_inv_break (break_id),
  CONSTRAINT fk_inv_break FOREIGN KEY (break_id)   REFERENCES breaks (break_id),
  CONSTRAINT fk_inv_user  FOREIGN KEY (created_by) REFERENCES users (user_id),
  CONSTRAINT ck_inv_status CHECK (status IN ('QUEUED','RUNNING','AWAITING_GATE1','AWAITING_GATE2',
      'FINALIZING','DRAFT_READY','ESCALATED_MANUAL','CLOSED_MANUAL','FAILED')),
  CONSTRAINT ck_inv_reject CHECK (reject_count BETWEEN 0 AND 2),
  CONSTRAINT ck_inv_replan CHECK (replan_count BETWEEN 0 AND 2),
  CONSTRAINT ck_inv_conf   CHECK (hypothesis_confidence IS NULL OR hypothesis_confidence BETWEEN 0 AND 1)
) ENGINE=InnoDB;

CREATE TABLE evidence (
  evidence_row_id   BIGINT NOT NULL AUTO_INCREMENT,
  investigation_id  CHAR(36) NOT NULL,
  evidence_id       VARCHAR(8) NOT NULL,
  tool              VARCHAR(48) NOT NULL,
  args_hash         CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  attempt           TINYINT NOT NULL,
  args_json         JSON NOT NULL,
  result_json       JSON NOT NULL,
  created_at        DATETIME(6) NOT NULL,
  PRIMARY KEY (evidence_row_id),
  UNIQUE KEY uq_evidence_id   (investigation_id, evidence_id),
  UNIQUE KEY uq_evidence_call (investigation_id, tool, args_hash, attempt),
  CONSTRAINT fk_ev_inv FOREIGN KEY (investigation_id) REFERENCES investigations (investigation_id)
) ENGINE=InnoDB;

CREATE TABLE retrieved_clauses (
  investigation_id  CHAR(36) NOT NULL,
  run_no            TINYINT NOT NULL,
  clause_id         VARCHAR(64) NOT NULL,
  rank_bm25         SMALLINT NULL,
  rank_dense        SMALLINT NULL,
  rank_fused        SMALLINT NOT NULL,
  PRIMARY KEY (investigation_id, run_no, clause_id),
  CONSTRAINT fk_rc_inv    FOREIGN KEY (investigation_id) REFERENCES investigations (investigation_id),
  CONSTRAINT fk_rc_clause FOREIGN KEY (clause_id)        REFERENCES policy_chunks (clause_id)
) ENGINE=InnoDB;

CREATE TABLE findings (
  finding_id          BIGINT NOT NULL AUTO_INCREMENT,
  investigation_id    CHAR(36) NOT NULL,
  version             INT NOT NULL,
  source              VARCHAR(12) NOT NULL,
  cause               VARCHAR(16) NOT NULL,
  narrative_template  MEDIUMTEXT NOT NULL,
  cited_evidence      JSON NOT NULL,
  cited_clauses       JSON NOT NULL,
  confidence          DECIMAL(4,3) NOT NULL,
  guardrail_status    VARCHAR(10) NOT NULL,
  guardrail_report    JSON NOT NULL,
  created_by          CHAR(36) NULL,
  created_at          DATETIME(6) NOT NULL,
  PRIMARY KEY (finding_id),
  UNIQUE KEY uq_finding_version (investigation_id, version),
  CONSTRAINT fk_fi_inv  FOREIGN KEY (investigation_id) REFERENCES investigations (investigation_id),
  CONSTRAINT fk_fi_user FOREIGN KEY (created_by)       REFERENCES users (user_id),
  CONSTRAINT ck_fi_source CHECK (source IN ('LLM','HUMAN_EDIT')),
  CONSTRAINT ck_fi_guard  CHECK (guardrail_status IN ('PASSED','WARNINGS','FAILED')),
  CONSTRAINT ck_fi_conf   CHECK (confidence BETWEEN 0 AND 1)
) ENGINE=InnoDB;

CREATE TABLE approvals (
  approval_id       BIGINT NOT NULL AUTO_INCREMENT,
  investigation_id  CHAR(36) NOT NULL,
  gate_no           TINYINT NOT NULL,
  attempt           TINYINT NOT NULL,
  decision          VARCHAR(8) NOT NULL,
  actor_user_id     CHAR(36) NOT NULL,
  finding_id        BIGINT NULL,
  reason            TEXT NULL,
  override_reason   TEXT NULL,
  decided_at        DATETIME(6) NOT NULL,
  PRIMARY KEY (approval_id),
  UNIQUE KEY uq_approval_attempt (investigation_id, gate_no, attempt),
  KEY idx_appr_actor (actor_user_id),
  CONSTRAINT fk_ap_inv     FOREIGN KEY (investigation_id) REFERENCES investigations (investigation_id),
  CONSTRAINT fk_ap_user    FOREIGN KEY (actor_user_id)    REFERENCES users (user_id),
  CONSTRAINT fk_ap_finding FOREIGN KEY (finding_id)       REFERENCES findings (finding_id),
  CONSTRAINT ck_ap_gate     CHECK (gate_no IN (1,2)),
  CONSTRAINT ck_ap_decision CHECK (decision IN ('approve','edit','reject')),
  CONSTRAINT ck_ap_reason   CHECK (decision <> 'reject' OR (reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0))
) ENGINE=InnoDB;

CREATE TABLE dispute_drafts (
  draft_id          BIGINT NOT NULL AUTO_INCREMENT,
  investigation_id  CHAR(36) NOT NULL,
  finding_id        BIGINT NOT NULL,
  rendered_text     MEDIUMTEXT NOT NULL,
  created_at        DATETIME(6) NOT NULL,
  PRIMARY KEY (draft_id),
  UNIQUE KEY uq_draft_inv (investigation_id),
  CONSTRAINT fk_dd_inv     FOREIGN KEY (investigation_id) REFERENCES investigations (investigation_id),
  CONSTRAINT fk_dd_finding FOREIGN KEY (finding_id)       REFERENCES findings (finding_id)
) ENGINE=InnoDB;
