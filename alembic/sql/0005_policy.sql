CREATE TABLE policy_docs (
  doc_id        VARCHAR(32) NOT NULL,
  title         VARCHAR(255) NOT NULL,
  source_path   VARCHAR(255) NOT NULL,
  content_hash  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  is_active     TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (doc_id)
) ENGINE=InnoDB;

CREATE TABLE policy_chunks (
  clause_id     VARCHAR(64) NOT NULL,
  doc_id        VARCHAR(32) NOT NULL,
  doc_title     VARCHAR(255) NOT NULL,
  text          MEDIUMTEXT NOT NULL,
  content_hash  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  is_active     TINYINT(1) NOT NULL DEFAULT 1,
  is_flagged    TINYINT(1) NOT NULL DEFAULT 0,
  flag_reason   VARCHAR(255) NULL,
  PRIMARY KEY (clause_id),
  KEY idx_pc_doc (doc_id, is_active),
  CONSTRAINT fk_pc_doc FOREIGN KEY (doc_id) REFERENCES policy_docs (doc_id)
) ENGINE=InnoDB;

CREATE TABLE chunk_embeddings (
  clause_id     VARCHAR(64) NOT NULL,
  namespace     VARCHAR(128) NOT NULL,
  content_hash  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  embed_model   VARCHAR(128) NOT NULL,
  upserted_at   DATETIME(6) NOT NULL,
  PRIMARY KEY (clause_id, namespace),
  CONSTRAINT fk_ce_chunk FOREIGN KEY (clause_id) REFERENCES policy_chunks (clause_id)
) ENGINE=InnoDB;
