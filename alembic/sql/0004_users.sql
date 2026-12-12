CREATE TABLE users (
  user_id              CHAR(36) NOT NULL,
  username             VARCHAR(64) NOT NULL,
  email                VARCHAR(255) NOT NULL,
  password_hash        VARCHAR(255) NOT NULL,
  role                 VARCHAR(16) NOT NULL,
  is_superuser         TINYINT(1) NOT NULL DEFAULT 0,
  is_active            TINYINT(1) NOT NULL DEFAULT 1,
  token_version        INT NOT NULL DEFAULT 0,
  last_login_at        DATETIME(6) NULL,
  password_changed_at  DATETIME(6) NOT NULL,
  created_at           DATETIME(6) NOT NULL,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_user_username (username),
  UNIQUE KEY uq_user_email (email),
  CONSTRAINT ck_user_role CHECK (role IN ('analyst','senior'))
) ENGINE=InnoDB;

CREATE TABLE password_reset_tokens (
  token_id    BIGINT NOT NULL AUTO_INCREMENT,
  user_id     CHAR(36) NOT NULL,
  token_hash  CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  expires_at  DATETIME(6) NOT NULL,
  used_at     DATETIME(6) NULL,
  request_ip  VARCHAR(45) NULL,
  created_at  DATETIME(6) NOT NULL,
  PRIMARY KEY (token_id),
  UNIQUE KEY uq_reset_hash (token_hash),
  KEY idx_reset_user (user_id),
  CONSTRAINT fk_reset_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB;
