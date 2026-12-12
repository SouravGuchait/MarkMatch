-- Run as root AFTER `alembic upgrade head` (and after the checkpointer's own setup, if any).
-- Idempotent: safe to run after every migration.
USE markmatch;

-- ---------- triggers (need privileges the migrator does not have) ----------
DELIMITER //

DROP TRIGGER IF EXISTS audit_no_update//
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_log is append-only';
END//

DROP TRIGGER IF EXISTS audit_no_delete//
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_log is append-only';
END//

DROP TRIGGER IF EXISTS heads_no_delete//
CREATE TRIGGER heads_no_delete BEFORE DELETE ON audit_chain_heads
FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_chain_heads rows cannot be deleted';
END//

DROP TRIGGER IF EXISTS heads_advance_only//
CREATE TRIGGER heads_advance_only BEFORE UPDATE ON audit_chain_heads
FOR EACH ROW
BEGIN
  -- allowed: (a) advance by exactly one, (b) a true no-op (the "create head if missing" upsert fires this trigger)
  IF NEW.chain_id <> OLD.chain_id
     OR NOT ( NEW.last_seq = OLD.last_seq + 1
              OR (NEW.last_seq = OLD.last_seq AND NEW.last_hash = OLD.last_hash) ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit chain head may only advance by exactly one';
  END IF;
END//

-- DB-level backstop for four-eyes (the service layer still checks first)
DROP TRIGGER IF EXISTS approvals_four_eyes//
CREATE TRIGGER approvals_four_eyes BEFORE INSERT ON approvals
FOR EACH ROW
BEGIN
  IF NEW.gate_no = 2 AND NEW.decision = 'approve' THEN
    IF (SELECT role FROM users WHERE user_id = NEW.actor_user_id) <> 'senior' THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'gate 2 approval requires role senior';
    END IF;
    IF EXISTS (SELECT 1 FROM approvals a
               WHERE a.investigation_id = NEW.investigation_id
                 AND a.gate_no = 1 AND a.decision = 'approve'
                 AND a.actor_user_id = NEW.actor_user_id) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'four-eyes violation: same user approved gate 1';
    END IF;
  END IF;
END//

DELIMITER ;

-- ---------- grants (reset, then grant: removes stale privileges) ----------
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'app_rw'@'%';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'loader_rw'@'%';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'mcp_ro'@'%';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'view_definer'@'%';

GRANT SELECT, INSERT, UPDATE ON markmatch.users                 TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE ON markmatch.password_reset_tokens TO 'app_rw'@'%';
GRANT SELECT                 ON markmatch.dataset_meta          TO 'app_rw'@'%';
GRANT SELECT                 ON markmatch.counterparties        TO 'app_rw'@'%';
GRANT SELECT                 ON markmatch.trades                TO 'app_rw'@'%';
GRANT SELECT                 ON markmatch.breaks                TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE ON markmatch.investigations        TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.evidence              TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.retrieved_clauses     TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.findings              TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.approvals             TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.dispute_drafts        TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE ON markmatch.policy_docs           TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE ON markmatch.policy_chunks         TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON markmatch.chunk_embeddings TO 'app_rw'@'%';
GRANT SELECT, INSERT         ON markmatch.audit_log             TO 'app_rw'@'%';
GRANT SELECT, INSERT, UPDATE ON markmatch.audit_chain_heads     TO 'app_rw'@'%';
-- app_rw has NO access to valuations_internal, statements_cpty, fx_rates or market_* tables

GRANT SELECT, INSERT, DELETE ON markmatch.dataset_meta           TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.market_data_snapshots  TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.market_prices          TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.counterparties         TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.trades                 TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.valuations_internal    TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.statements_cpty        TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.fx_rates               TO 'loader_rw'@'%';
GRANT SELECT, INSERT, DELETE ON markmatch.breaks                 TO 'loader_rw'@'%';

GRANT SELECT ON markmatch.breaks               TO 'view_definer'@'%';
GRANT SELECT ON markmatch.trades               TO 'view_definer'@'%';
GRANT SELECT ON markmatch.valuations_internal  TO 'view_definer'@'%';
GRANT SELECT ON markmatch.statements_cpty      TO 'view_definer'@'%';
GRANT SELECT ON markmatch.fx_rates             TO 'view_definer'@'%';

-- ---------- views for the MCP server (no origin, no raw account_ref, no market tables) ----------
CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_break_scope AS
  SELECT break_id, cpty_id, trade_id, cpty_ref, line_key, val_date, side FROM breaks;

CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_trade_terms AS
  SELECT trade_id, cpty_id, instrument, ccy, notional_local, maturity_date, direction, cpty_ref FROM trades;

CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_internal_valuation AS
  SELECT trade_id, val_date, mtm_local, fx_rate_used, fx_source, mtm_usd, method FROM valuations_internal;

CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_counterparty_line AS
  SELECT cpty_id, cpty_ref, val_date, asof_date, instrument, ccy, maturity_date, direction,
         notional_reported, mtm_local, fx_rate_used, fx_source, mtm_usd, method,
         CONCAT('****', RIGHT(account_ref, 4)) AS account_ref_masked
  FROM statements_cpty;

CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_fx_rates AS
  SELECT source, ccy, rate_date, rate_to_usd AS rate FROM fx_rates;

CREATE OR REPLACE DEFINER = 'view_definer'@'%' SQL SECURITY DEFINER VIEW v_line_pairs AS
  SELECT t.cpty_id, t.instrument, v.trade_id, v.val_date,
         v.mtm_usd AS internal_mtm_usd, s.mtm_usd AS cpty_mtm_usd, s.method AS cpty_method
  FROM valuations_internal v
  JOIN trades t ON t.trade_id = v.trade_id
  LEFT JOIN statements_cpty s
         ON s.cpty_id = t.cpty_id AND s.cpty_ref = t.cpty_ref AND s.val_date = v.val_date;

REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_break_scope         TO 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_trade_terms         TO 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_internal_valuation  TO 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_counterparty_line   TO 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_fx_rates            TO 'mcp_ro'@'%';
GRANT SELECT ON markmatch.v_line_pairs          TO 'mcp_ro'@'%';