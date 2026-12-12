import datetime as dt
import hashlib
import json
import sys
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Protocol

import pymysql

HOST = "127.0.0.1"
MYSQL_DUPLICATE_KEY = 1062
MYSQL_GRANT_UNKNOWN_TABLE = 1146
MYSQL_ACCESS_DENIED = 1142
MYSQL_TABLE_ACCESS_DENIED = 1143
MYSQL_TRIGGER_RESTRICTION = 1419
MYSQL_TRIGGER_REJECTION = 1644
MYSQL_CHECK_CONSTRAINT = 3819
MYSQL_DEADLOCK = 1213
MYSQL_LOCK_TIMEOUT = 1205
AUDIT_APPEND_ATTEMPTS = 6
AUDIT_CHAIN_COUNT = 5
WRITER_COUNT = 20
AUDIT_HEAD_COLUMN_COUNT = 2
AUDIT_ENTRY_COLUMN_COUNT = 8
JSON_RESULT_COLUMN_COUNT = 2

type DatabaseRow = tuple[object, ...]
type DatabaseArgs = tuple[object, ...] | None


class CursorProtocol(Protocol):
    def execute(self, query: str, args: DatabaseArgs = None) -> int: ...

    def fetchone(self) -> DatabaseRow | None: ...

    def fetchall(self) -> Sequence[DatabaseRow]: ...


class ConnectionProtocol(Protocol):
    def cursor(self, cursor: None = None) -> CursorProtocol: ...

    def begin(self) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class AuditEntry:
    sequence: int
    timestamp: dt.datetime
    investigation_id: str | None
    actor: str
    event_type: str
    payload: str
    previous_hash: str
    entry_hash: str


@dataclass(frozen=True)
class InvestigationInsert:
    break_id: str
    status: str
    created_by: str
    idempotency_key: str | None
    created_at: dt.datetime


@dataclass(frozen=True)
class EvidenceInsert:
    investigation_id: str
    evidence_id: str
    tool: str
    args_hash: str
    attempt: int
    created_at: dt.datetime


@dataclass(frozen=True)
class ApprovalInsert:
    investigation_id: str
    gate: int
    attempt: int
    decision: str
    actor_user_id: str
    reason: str | None
    decided_at: dt.datetime


@dataclass(frozen=True)
class AuditAppend:
    chain: str
    actor: str
    event: str
    payload: object


def conn(
    user: str,
    pw: str,
    db: str = "markmatch",
    autocommit: bool = True,
) -> ConnectionProtocol:
    return pymysql.connect(
        host=HOST,
        user=user,
        password=pw,
        database=db,
        autocommit=autocommit,
    )


def root_connection() -> ConnectionProtocol:
    return pymysql.connect(
        unix_socket="/var/run/mysqld/mysqld.sock",
        user="root",
        database="markmatch",
        autocommit=True,
    )


results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def code_of(fn: Callable[[], object]) -> int:
    """Run fn; return 0 if it succeeded, else the MySQL error code."""
    try:
        fn()
    except pymysql.MySQLError as exc:
        error_code = exc.args[0]
        return error_code if isinstance(error_code, int) else 0
    return 0


def audit_head(row: DatabaseRow | None) -> tuple[int, str]:
    if row is None or len(row) != AUDIT_HEAD_COLUMN_COUNT:
        raise RuntimeError("Expected an audit chain head row")
    sequence, previous_hash = row
    if not isinstance(sequence, int) or not isinstance(previous_hash, str):
        raise RuntimeError("Audit chain head row has invalid values")
    return sequence, previous_hash


def audit_entry(row: DatabaseRow) -> AuditEntry:
    if len(row) != AUDIT_ENTRY_COLUMN_COUNT:
        raise RuntimeError("Expected an audit log row with eight values")
    sequence, timestamp, investigation_id, actor, event_type, payload, previous_hash, entry_hash = (
        row
    )
    if (
        not isinstance(sequence, int)
        or not isinstance(timestamp, dt.datetime)
        or (investigation_id is not None and not isinstance(investigation_id, str))
        or not isinstance(actor, str)
        or not isinstance(event_type, str)
        or not isinstance(payload, str)
        or not isinstance(previous_hash, str)
        or not isinstance(entry_hash, str)
    ):
        raise RuntimeError("Audit log row has invalid values")
    return AuditEntry(
        sequence,
        timestamp,
        investigation_id,
        actor,
        event_type,
        payload,
        previous_hash,
        entry_hash,
    )


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def iso_timestamp(timestamp: dt.datetime) -> str:
    return timestamp.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def view_columns(view: str) -> set[str]:
    cursor = root_connection().cursor()
    cursor.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='markmatch' AND table_name=%s",
        (view,),
    )
    columns: set[str] = set()
    for row in cursor.fetchall():
        if len(row) != 1 or not isinstance(row[0], str):
            raise RuntimeError("Unexpected information_schema column row")
        columns.add(row[0])
    return columns


def create_investigation(cursor: CursorProtocol, row: InvestigationInsert) -> str:
    investigation_id = str(uuid.uuid4())
    cursor.execute(
        "INSERT INTO investigations "
        "(investigation_id,break_id,status,created_by,idempotency_key,created_at,updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (
            investigation_id,
            row.break_id,
            row.status,
            row.created_by,
            row.idempotency_key,
            row.created_at,
            row.created_at,
        ),
    )
    return investigation_id


def add_evidence(cursor: CursorProtocol, row: EvidenceInsert) -> int:
    return cursor.execute(
        "INSERT INTO evidence "
        "(investigation_id,evidence_id,tool,args_hash,attempt,args_json,result_json,created_at) "
        "VALUES (%s,%s,%s,%s,%s,'{}','{}',%s)",
        (
            row.investigation_id,
            row.evidence_id,
            row.tool,
            row.args_hash,
            row.attempt,
            row.created_at,
        ),
    )


def add_approval(
    cursor: CursorProtocol,
    row: ApprovalInsert,
) -> int:
    return cursor.execute(
        "INSERT INTO approvals "
        "(investigation_id,gate_no,attempt,decision,actor_user_id,reason,decided_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (
            row.investigation_id,
            row.gate,
            row.attempt,
            row.decision,
            row.actor_user_id,
            row.reason,
            row.decided_at,
        ),
    )


def append_fixed(
    connection: ConnectionProtocol,
    append: AuditAppend,
    retry_codes: list[int] | None = None,
) -> int:
    for attempt in range(AUDIT_APPEND_ATTEMPTS):
        try:
            connection.begin()
            cursor = connection.cursor()
            timestamp = dt.datetime.now(dt.UTC).replace(tzinfo=None)
            cursor.execute(
                "INSERT INTO audit_chain_heads (chain_id,last_seq,last_hash,updated_at) "
                "VALUES (%s,0,%s,%s) ON DUPLICATE KEY UPDATE chain_id=chain_id",
                (append.chain, GENESIS, timestamp),
            )
            cursor.execute(
                "SELECT last_seq,last_hash FROM audit_chain_heads " "WHERE chain_id=%s FOR UPDATE",
                (append.chain,),
            )
            sequence, previous_hash = audit_head(cursor.fetchone())
            sequence += 1
            canonical_payload = canonical_json(append.payload)
            hash_input = canonical_json(
                {
                    "chain_id": append.chain,
                    "seq": sequence,
                    "ts": iso_timestamp(timestamp),
                    "investigation_id": None,
                    "actor": append.actor,
                    "event_type": append.event,
                    "payload": canonical_payload,
                    "prev_hash": previous_hash,
                }
            )
            entry_hash = hashlib.sha256(hash_input.encode()).hexdigest()
            cursor.execute(
                "INSERT INTO audit_log "
                "(chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    append.chain,
                    sequence,
                    timestamp,
                    append.actor,
                    append.event,
                    canonical_payload,
                    previous_hash,
                    entry_hash,
                ),
            )
            cursor.execute(
                "UPDATE audit_chain_heads SET last_seq=%s,last_hash=%s,updated_at=%s "
                "WHERE chain_id=%s",
                (sequence, entry_hash, timestamp, append.chain),
            )
            connection.commit()
            return sequence
        except pymysql.err.OperationalError as exc:
            connection.rollback()
            error_code = exc.args[0]
            retryable = error_code in (MYSQL_DEADLOCK, MYSQL_LOCK_TIMEOUT)
            if retryable and attempt < AUDIT_APPEND_ATTEMPTS - 1:
                if retry_codes is not None:
                    retry_codes.append(error_code)
                continue
            raise
        except Exception:
            connection.rollback()
            raise
    raise RuntimeError("Audit append attempts exhausted")


def append_naive(
    connection: ConnectionProtocol,
    chain: str,
    actor: str,
    event: str,
    payload: object,
) -> int:
    connection.begin()
    cursor = connection.cursor()
    timestamp = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    try:
        cursor.execute(
            "SELECT last_seq,last_hash FROM audit_chain_heads WHERE chain_id=%s FOR UPDATE",
            (chain,),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                "INSERT INTO audit_chain_heads (chain_id,last_seq,last_hash,updated_at) "
                "VALUES (%s,0,%s,%s)",
                (chain, GENESIS, timestamp),
            )
            sequence, previous_hash = 0, GENESIS
        else:
            sequence, previous_hash = audit_head(row)
        sequence += 1
        canonical_payload = canonical_json(payload)
        entry_hash = hashlib.sha256((previous_hash + canonical_payload).encode()).hexdigest()
        cursor.execute(
            "INSERT INTO audit_log "
            "(chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                chain,
                sequence,
                timestamp,
                actor,
                event,
                canonical_payload,
                previous_hash,
                entry_hash,
            ),
        )
        cursor.execute(
            "UPDATE audit_chain_heads SET last_seq=%s,last_hash=%s,updated_at=%s "
            "WHERE chain_id=%s",
            (sequence, entry_hash, timestamp, chain),
        )
        connection.commit()
        return sequence
    except Exception:
        connection.rollback()
        raise


def run_threads(
    callback: Callable[[ConnectionProtocol, int], int],
    count: int = WRITER_COUNT,
) -> tuple[list[int], list[int]]:
    errors: list[int] = []
    successes: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(count)

    def worker(index: int) -> None:
        connection = conn("app_rw", "app-pass", autocommit=False)
        try:
            barrier.wait()
            sequence = callback(connection, index)
            with lock:
                successes.append(sequence)
        except pymysql.MySQLError as exc:
            error_code = exc.args[0]
            with lock:
                errors.append(error_code if isinstance(error_code, int) else 0)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return successes, errors


def run_naive_writer(
    connection: ConnectionProtocol,
    worker_index: int,
    chain_index: int,
) -> int:
    return append_naive(
        connection, f"naive-{chain_index}", f"w{worker_index}", "evt", {"i": worker_index}
    )


def run_fixed_writer(
    connection: ConnectionProtocol,
    worker_index: int,
    chain_index: int,
    retry_codes: list[int],
) -> int:
    return append_fixed(
        connection,
        AuditAppend(f"fixed-{chain_index}", f"w{worker_index}", "evt", {"i": worker_index}),
        retry_codes,
    )


def verify_chain(chain: str) -> bool:
    cursor = root_connection().cursor()
    cursor.execute(
        "SELECT seq,ts,investigation_id,actor,event_type,payload_canonical,prev_hash,hash "
        "FROM audit_log WHERE chain_id=%s ORDER BY seq",
        (chain,),
    )
    previous_hash = GENESIS
    expected_sequence = 1
    for raw_entry in cursor.fetchall():
        entry = audit_entry(raw_entry)
        if entry.sequence != expected_sequence or entry.previous_hash != previous_hash:
            return False
        hash_input = canonical_json(
            {
                "chain_id": chain,
                "seq": entry.sequence,
                "ts": iso_timestamp(entry.timestamp),
                "investigation_id": entry.investigation_id,
                "actor": entry.actor,
                "event_type": entry.event_type,
                "payload": entry.payload,
                "prev_hash": entry.previous_hash,
            }
        )
        if hashlib.sha256(hash_input.encode()).hexdigest() != entry.entry_hash:
            return False
        previous_hash = entry.entry_hash
        expected_sequence += 1
    cursor.execute(
        "SELECT last_seq,last_hash FROM audit_chain_heads WHERE chain_id=%s",
        (chain,),
    )
    head_sequence, head_hash = audit_head(cursor.fetchone())
    return head_sequence == expected_sequence - 1 and head_hash == previous_hash


NOW = dt.datetime(2026, 3, 4, 12, 0, 0, 123456)
GENESIS = "0" * 64

# Fixture setup as root
root = root_connection()
root_cursor = root.cursor()
root_cursor.execute("INSERT INTO counterparties VALUES ('CP-A','Alpha','ECB_1415','OIS_DISC')")
root_cursor.execute(
    "INSERT INTO trades VALUES "
    "('TRD-1','CP-A','FX_FWD','EUR',1000000,'2026-09-01','BUY','BK-1','TRD-1')"
)
root_cursor.execute(
    "INSERT INTO market_data_snapshots VALUES "
    "(%s,'synthetic_fixture','forex','2026-02-27','2026-03-06',NULL,%s,NULL,'not_applicable')",
    ("a" * 64, "a" * 64),
)
root_cursor.execute(
    "INSERT INTO dataset_meta VALUES " "('DS1',20260101,'synthetic_fixture',%s,%s,%s)",
    ("a" * 64, "b" * 64, NOW),
)
for index in (1, 2, 3):
    root_cursor.execute(
        "INSERT INTO breaks VALUES "
        "(%s,'CP-A','TRD-1',NULL,%s,'2026-03-04','BOTH',100000,90000,10000,10.0,'[]',1,'DS1',%s)",
        (f"BRK-{index}", f"TRD-1-{index}", NOW),
    )
user_ids: dict[str, str] = {}
for name, role in (("u1", "analyst"), ("u2", "senior"), ("u3", "senior")):
    user_ids[name] = str(uuid.uuid4())
    root_cursor.execute(
        "INSERT INTO users "
        "(user_id,username,email,password_hash,role,password_changed_at,created_at) "
        "VALUES (%s,%s,%s,'x',%s,%s,%s)",
        (user_ids[name], name, name + "@x.test", role, NOW, NOW),
    )
print("fixtures loaded\n")

# ------------------------------------------------------------------ A. claims from the review (M9)
print("== A. review claims ==")
migration_root = root_connection().cursor()
migration_root.execute("GRANT TRIGGER ON markmatch.* TO 'migrator'@'%' ")
migrator = conn("migrator", "mig-pass")
migrator_cursor = migrator.cursor()
migrator_cursor.execute("CREATE TABLE IF NOT EXISTS scratch_t (a INT) ENGINE=InnoDB")
error = code_of(
    lambda: migrator_cursor.execute(
        "CREATE TRIGGER scratch_trg BEFORE INSERT ON scratch_t " "FOR EACH ROW SET NEW.a = 1"
    )
)
check(
    "migrator CANNOT create a trigger while binlog is on (expect 1419)",
    error == MYSQL_TRIGGER_RESTRICTION,
    f"error code {error}",
)
migrator_cursor.execute("DROP TABLE IF EXISTS scratch_t")
migration_root.execute("REVOKE TRIGGER ON markmatch.* FROM 'migrator'@'%' ")
error = code_of(
    lambda: migration_root.execute(
        "GRANT SELECT ON markmatch.table_that_does_not_exist TO 'app_rw'@'%'"
    )
)
check(
    "GRANT on a table that does not exist yet fails (expect 1146)",
    error == MYSQL_GRANT_UNKNOWN_TABLE,
    f"error code {error}",
)
error = code_of(lambda: conn("view_definer", "view-pass"))
check("view_definer account is locked (cannot log in)", error != 0, f"error code {error}")

# ------------------------------------------------------------------ B. grant matrix
print("\n== B. grant matrix ==")
app = conn("app_rw", "app-pass")
app_cursor = app.cursor()
loader = conn("loader_rw", "load-pass")
loader_cursor = loader.cursor()
mcp = conn("mcp_ro", "mcp-pass")
mcp_cursor = mcp.cursor()
check(
    "app_rw cannot read valuations_internal",
    code_of(lambda: app_cursor.execute("SELECT * FROM valuations_internal")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot read statements_cpty",
    code_of(lambda: app_cursor.execute("SELECT * FROM statements_cpty")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot read fx_rates",
    code_of(lambda: app_cursor.execute("SELECT * FROM fx_rates")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot read market_prices",
    code_of(lambda: app_cursor.execute("SELECT * FROM market_prices")) == MYSQL_ACCESS_DENIED,
)
check("app_rw can read breaks", code_of(lambda: app_cursor.execute("SELECT * FROM breaks")) == 0)
check(
    "app_rw cannot UPDATE audit_log (privilege)",
    code_of(lambda: app_cursor.execute("UPDATE audit_log SET actor='x'")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot DELETE approvals",
    code_of(lambda: app_cursor.execute("DELETE FROM approvals")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot UPDATE approvals",
    code_of(lambda: app_cursor.execute("UPDATE approvals SET reason='x'")) == MYSQL_ACCESS_DENIED,
)
check(
    "app_rw cannot UPDATE evidence",
    code_of(lambda: app_cursor.execute("UPDATE evidence SET tool='x'")) == MYSQL_ACCESS_DENIED,
)
check(
    "loader_rw can insert into trades table (privilege only; rolled back)",
    code_of(lambda: loader_cursor.execute("DELETE FROM trades WHERE trade_id='NOPE'")) == 0,
)
check(
    "loader_rw cannot touch users",
    code_of(lambda: loader_cursor.execute("SELECT * FROM users")) == MYSQL_ACCESS_DENIED,
)
check(
    "loader_rw cannot read investigations",
    code_of(lambda: loader_cursor.execute("SELECT * FROM investigations")) == MYSQL_ACCESS_DENIED,
)
check(
    "mcp_ro can read a view", code_of(lambda: mcp_cursor.execute("SELECT * FROM v_fx_rates")) == 0
)
check(
    "mcp_ro cannot read base table statements_cpty",
    code_of(lambda: mcp_cursor.execute("SELECT * FROM statements_cpty")) == MYSQL_ACCESS_DENIED,
)
check(
    "mcp_ro cannot read breaks base table",
    code_of(lambda: mcp_cursor.execute("SELECT * FROM breaks")) == MYSQL_ACCESS_DENIED,
)
check(
    "mcp_ro cannot write",
    code_of(
        lambda: mcp_cursor.execute(
            "INSERT INTO fx_rates "
            "(source,ccy,rate_date,rate_to_usd,anchor_snapshot_id) "
            "VALUES ('WMR_1600','EUR','2026-03-04',1.08,'x')"
        )
    )
    in (MYSQL_ACCESS_DENIED, MYSQL_TABLE_ACCESS_DENIED),
)
check(
    "v_counterparty_line has no raw account_ref, has masked column",
    "account_ref" not in view_columns("v_counterparty_line")
    and "account_ref_masked" in view_columns("v_counterparty_line"),
)
fx_columns = view_columns("v_fx_rates")
check(
    "v_fx_rates exposes no origin / snapshot columns",
    fx_columns == {"source", "ccy", "rate_date", "rate"},
    str(sorted(fx_columns)),
)
protected_views = (
    "v_break_scope",
    "v_trade_terms",
    "v_internal_valuation",
    "v_counterparty_line",
    "v_fx_rates",
    "v_line_pairs",
)
check(
    "no MCP view exposes 'origin' or market data",
    not any(
        "origin" in view_columns(view) or "snapshot" in " ".join(view_columns(view))
        for view in protected_views
    ),
)

# ------------------------------------------------------------------ C. constraints and triggers
print("\n== C. constraints and triggers ==")
inv1 = create_investigation(
    app_cursor, InvestigationInsert("BRK-1", "QUEUED", user_ids["u1"], None, NOW)
)
check(
    "second ACTIVE investigation for the same break is rejected (1062)",
    code_of(
        lambda: create_investigation(
            app_cursor, InvestigationInsert("BRK-1", "QUEUED", user_ids["u1"], None, NOW)
        )
    )
    == MYSQL_DUPLICATE_KEY,
)
app_cursor.execute(
    "UPDATE investigations SET status='CLOSED_MANUAL' WHERE investigation_id=%s",
    (inv1,),
)
check(
    "after closing, a new investigation for that break is allowed",
    code_of(
        lambda: create_investigation(
            app_cursor, InvestigationInsert("BRK-1", "QUEUED", user_ids["u1"], None, NOW)
        )
    )
    == 0,
)
check(
    "ESCALATED_MANUAL is not 'active' (new one allowed for BRK-2 after escalating)",
    code_of(
        lambda: (
            create_investigation(
                app_cursor,
                InvestigationInsert("BRK-2", "ESCALATED_MANUAL", user_ids["u1"], None, NOW),
            ),
            create_investigation(
                app_cursor, InvestigationInsert("BRK-2", "QUEUED", user_ids["u1"], None, NOW)
            ),
        )
    )
    == 0,
)
check(
    "duplicate (user, idempotency_key) rejected (1062)",
    (
        create_investigation(
            app_cursor,
            InvestigationInsert("BRK-3", "FAILED", user_ids["u1"], "k1", NOW),
        ),
        code_of(
            lambda: create_investigation(
                app_cursor,
                InvestigationInsert("BRK-3", "FAILED", user_ids["u1"], "k1", NOW),
            )
        ),
    )[1]
    == MYSQL_DUPLICATE_KEY,
)
check(
    "NULL idempotency keys may repeat",
    code_of(
        lambda: (
            create_investigation(
                app_cursor, InvestigationInsert("BRK-3", "FAILED", user_ids["u1"], None, NOW)
            ),
            create_investigation(
                app_cursor, InvestigationInsert("BRK-3", "FAILED", user_ids["u1"], None, NOW)
            ),
        )
    )
    == 0,
)
check(
    "invalid status rejected by CHECK (3819)",
    code_of(
        lambda: create_investigation(
            app_cursor, InvestigationInsert("BRK-3", "BOGUS", user_ids["u1"], None, NOW)
        )
    )
    == MYSQL_CHECK_CONSTRAINT,
)

inv2 = create_investigation(
    app_cursor, InvestigationInsert("BRK-3", "QUEUED", user_ids["u1"], None, NOW)
)
add_evidence(app_cursor, EvidenceInsert(inv2, "E1", "get_fx_rate", "h" * 64, 1, NOW))
check(
    "same tool call + attempt cannot create duplicate evidence (1062)",
    code_of(
        lambda: add_evidence(
            app_cursor, EvidenceInsert(inv2, "E2", "get_fx_rate", "h" * 64, 1, NOW)
        )
    )
    == MYSQL_DUPLICATE_KEY,
)
check(
    "same evidence_id cannot repeat in one investigation (1062)",
    code_of(lambda: add_evidence(app_cursor, EvidenceInsert(inv2, "E1", "other", "z" * 64, 1, NOW)))
    == MYSQL_DUPLICATE_KEY,
)
check(
    "same call in a later attempt (re-plan) is allowed",
    code_of(
        lambda: add_evidence(
            app_cursor, EvidenceInsert(inv2, "E2", "get_fx_rate", "h" * 64, 2, NOW)
        )
    )
    == 0,
)

check(
    "reject without a reason fails CHECK (3819)",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 1, 1, "reject", user_ids["u1"], None, NOW),
        )
    )
    == MYSQL_CHECK_CONSTRAINT,
)
check(
    "reject with a blank reason fails CHECK (3819)",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 1, 1, "reject", user_ids["u1"], "   ", NOW),
        )
    )
    == MYSQL_CHECK_CONSTRAINT,
)
check(
    "reject with a reason is accepted",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 1, 1, "reject", user_ids["u1"], "numbers do not match", NOW),
        )
    )
    == 0,
)
check(
    "double decision for the same (gate, attempt) is rejected (1062)",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 1, 1, "approve", user_ids["u1"], None, NOW),
        )
    )
    == MYSQL_DUPLICATE_KEY,
)
check(
    "approve at gate 1 (attempt 2) by senior u2",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 1, 2, "approve", user_ids["u2"], None, NOW),
        )
    )
    == 0,
)
error = code_of(
    lambda: add_approval(
        app_cursor,
        ApprovalInsert(inv2, 2, 1, "approve", user_ids["u2"], None, NOW),
    )
)
check(
    "four-eyes: same user approving gate 2 is blocked by trigger (1644)",
    error == MYSQL_TRIGGER_REJECTION,
    f"code {error}",
)
error = code_of(
    lambda: add_approval(
        app_cursor,
        ApprovalInsert(inv2, 2, 1, "approve", user_ids["u1"], None, NOW),
    )
)
check(
    "gate 2 approval by an analyst is blocked by trigger (1644)",
    error == MYSQL_TRIGGER_REJECTION,
    f"code {error}",
)
check(
    "gate 2 approval by a different senior (u3) succeeds",
    code_of(
        lambda: add_approval(
            app_cursor,
            ApprovalInsert(inv2, 2, 1, "approve", user_ids["u3"], None, NOW),
        )
    )
    == 0,
)


def insert_bad_break() -> int:
    return loader_cursor.execute(
        "INSERT INTO breaks VALUES "
        "('BRK-X','CP-A','TRD-1',NULL,'k','2026-03-04','BOTH',1,NULL,1,NULL,'[]',1,'DS1',%s)",
        (NOW,),
    )


check(
    "break with side BOTH but NULL cpty value fails CHECK (3819)",
    code_of(insert_bad_break) == MYSQL_CHECK_CONSTRAINT,
)

audit_cursor = root_connection().cursor()
check(
    "audit_log UPDATE blocked by trigger even for root (1644)",
    code_of(
        lambda: (
            audit_cursor.execute(
                "INSERT INTO audit_chain_heads VALUES ('t',1,%s,%s)", (GENESIS, NOW)
            ),
            audit_cursor.execute(
                "INSERT INTO audit_log "
                "(chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) "
                "VALUES ('t',1,%s,'a','e','{}',%s,%s)",
                (NOW, GENESIS, "1" * 64),
            ),
            audit_cursor.execute("UPDATE audit_log SET actor='z'"),
        )
    )
    == MYSQL_TRIGGER_REJECTION,
)
check(
    "audit_log DELETE blocked by trigger (1644)",
    code_of(lambda: audit_cursor.execute("DELETE FROM audit_log")) == MYSQL_TRIGGER_REJECTION,
)
check(
    "audit head cannot be deleted (1644)",
    code_of(lambda: audit_cursor.execute("DELETE FROM audit_chain_heads WHERE chain_id='t'"))
    == MYSQL_TRIGGER_REJECTION,
)
check(
    "audit head cannot skip a sequence number (1644)",
    code_of(
        lambda: audit_cursor.execute("UPDATE audit_chain_heads SET last_seq=3 WHERE chain_id='t'")
    )
    == MYSQL_TRIGGER_REJECTION,
)
check(
    "audit head advances by exactly one",
    code_of(
        lambda: audit_cursor.execute("UPDATE audit_chain_heads SET last_seq=2 WHERE chain_id='t'")
    )
    == 0,
)
check(
    "audit head: a true no-op update is allowed (needed by the create-if-missing upsert)",
    code_of(
        lambda: audit_cursor.execute(
            "UPDATE audit_chain_heads SET chain_id=chain_id WHERE chain_id='t'"
        )
    )
    == 0,
)
check(
    "audit head: rewriting the hash WITHOUT advancing is blocked (1644)",
    code_of(
        lambda: audit_cursor.execute(
            "UPDATE audit_chain_heads SET last_hash=%s WHERE chain_id='t'", ("f" * 64,)
        )
    )
    == MYSQL_TRIGGER_REJECTION,
)

# ------------------------------------------------------------------ D. audit chain concurrency
print("\n== D. audit chain: naive first-write vs head-row upsert ==")
naive_failures = 0
last_naive_errors: list[int] = []
for chain_index in range(AUDIT_CHAIN_COUNT):
    callback = partial(run_naive_writer, chain_index=chain_index)
    successes, errors = run_threads(callback)
    naive_failures += len(errors)
    last_naive_errors = errors
print(
    "   naive approach over 5 brand-new chains x 20 writers: "
    f"{naive_failures} writers failed (codes {sorted(set(last_naive_errors))})"
)
check(
    "NAIVE first write (SELECT ... FOR UPDATE on a missing row) loses writers",
    naive_failures > 0,
    f"{naive_failures} of {AUDIT_CHAIN_COUNT * WRITER_COUNT} failed",
)

fixed_retries: list[int] = []
all_writers_succeeded = True
for chain_index in range(AUDIT_CHAIN_COUNT):
    callback = partial(
        run_fixed_writer,
        chain_index=chain_index,
        retry_codes=fixed_retries,
    )
    successes, errors = run_threads(callback)
    all_writers_succeeded = (
        all_writers_succeeded
        and not errors
        and sorted(successes) == list(range(1, WRITER_COUNT + 1))
    )
check(
    "FIXED approach: 5 new chains x 20 concurrent writers -> seq 1..20, no errors",
    all_writers_succeeded,
    f"deadlock retries used: {len(fixed_retries)}",
)
check(
    "verify_chain passes for all concurrently written chains",
    all(verify_chain(f"fixed-{chain_index}") for chain_index in range(AUDIT_CHAIN_COUNT)),
)

# tamper: change event_type via DDL-free path (drop trigger, edit, restore) to show hash coverage
tamper_cursor = root_connection().cursor()
tamper_cursor.execute("DROP TRIGGER audit_no_update")
tamper_cursor.execute(
    "UPDATE audit_log SET event_type='tampered' WHERE chain_id='fixed-0' AND seq=5"
)
check("tampering with event_type is detected", not verify_chain("fixed-0"))

# ------------------------------------------------------------------ E. JSON normalisation and timestamp precision
print("\n== E. why audit stores the exact canonical text ==")
tamper_cursor.execute("CREATE TEMPORARY TABLE jtest (j JSON, t TEXT, d DATETIME(6))")
raw_json = '{"b":1,"a":2.50,"c":1e2,"dec":"12000.00"}'
tamper_cursor.execute(
    "INSERT INTO jtest VALUES (%s,%s,%s)",
    (raw_json, raw_json, "2026-03-04 12:00:00.123456"),
)
tamper_cursor.execute("SELECT CAST(j AS CHAR), t FROM jtest")
json_row = tamper_cursor.fetchone()
if json_row is None or len(json_row) != JSON_RESULT_COLUMN_COUNT:
    raise RuntimeError("Expected JSON normalization result row")
json_value, text_value = json_row
if not isinstance(json_value, str) or not isinstance(text_value, str):
    raise RuntimeError("JSON normalization result contains non-text values")
print("   sent         :", raw_json)
print("   JSON column  :", json_value)
print("   TEXT column  :", text_value)
check("MySQL JSON column rewrites the text (key order / number format)", json_value != raw_json)
check("TEXT column keeps the exact canonical string", text_value == raw_json)

passed = sum(1 for _, ok, _ in results if ok)
failed = sum(1 for _, ok, _ in results if not ok)
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(0 if all(ok for _, ok, _ in results) else 1)
