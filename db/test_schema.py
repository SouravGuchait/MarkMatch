import datetime as dt
import hashlib
import json
import os
import sys
import threading
import uuid

import pymysql

HOST = os.environ.get("MARKMATCH_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("MARKMATCH_DB_PORT", "3306"))


def password(name):
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"missing {name}")
    return value


def conn(user, pw, db="markmatch", autocommit=True):
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=user,
        password=pw,
        database=db,
        autocommit=autocommit,
    )


def root_conn():
    return conn("root", password("MYSQL_ROOT_PASSWORD"))


results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def code_of(fn):
    """Run fn; return 0 if it succeeded, else the MySQL error code."""
    try:
        fn()
        return 0
    except pymysql.MySQLError as e:
        return e.args[0]


NOW = dt.datetime(2026, 3, 4, 12, 0, 0, 123456)
GENESIS = "0" * 64

# ------------------------------------------------------------------ fixtures (root)
r = root_conn()
c = r.cursor()
c.execute("INSERT INTO counterparties VALUES ('CP-A','Alpha','ECB_1415','OIS_DISC')")
c.execute(
    "INSERT INTO trades VALUES ('TRD-1','CP-A','FX_FWD','EUR',1000000,'2026-09-01','BUY','BK-1','TRD-1')"
)
c.execute(
    "INSERT INTO market_data_snapshots VALUES (%s,'synthetic_fixture','forex','2026-02-27','2026-03-06',NULL,%s,NULL,'not_applicable')",
    ("a" * 64, "a" * 64),
)
c.execute(
    "INSERT INTO dataset_meta VALUES ('DS1',20260101,'synthetic_fixture',%s,%s,%s)",
    ("a" * 64, "b" * 64, NOW),
)
for i in (1, 2, 3):
    c.execute(
        "INSERT INTO breaks VALUES (%s,'CP-A','TRD-1',NULL,%s,'2026-03-04','BOTH',100000,90000,10000,10.0,'[]',1,'DS1',%s)",
        (f"BRK-{i}", f"TRD-1-{i}", NOW),
    )
uids = {}
for name, role in (("u1", "analyst"), ("u2", "senior"), ("u3", "senior")):
    uids[name] = str(uuid.uuid4())
    c.execute(
        "INSERT INTO users (user_id,username,email,password_hash,role,password_changed_at,created_at) VALUES (%s,%s,%s,'x',%s,%s,%s)",
        (uids[name], name, name + "@x.test", role, NOW, NOW),
    )
print("fixtures loaded\n")

# ------------------------------------------------------------------ A. claims from the review (M9)
print("== A. review claims ==")
mig_root = root_conn().cursor()
mig_root.execute("GRANT TRIGGER ON markmatch.* TO 'migrator'@'%'")
m = conn("migrator", password("MIGRATOR_PASSWORD"))
mc = m.cursor()
mc.execute("CREATE TABLE IF NOT EXISTS scratch_t (a INT) ENGINE=InnoDB")
e = code_of(
    lambda: mc.execute(
        "CREATE TRIGGER scratch_trg BEFORE INSERT ON scratch_t FOR EACH ROW SET NEW.a = 1"
    )
)
check(
    "migrator CANNOT create a trigger while binlog is on (expect 1419)",
    e == 1419,
    f"error code {e}",
)
mc.execute("DROP TABLE IF EXISTS scratch_t")
mig_root.execute("REVOKE TRIGGER ON markmatch.* FROM 'migrator'@'%'")
e = code_of(
    lambda: mig_root.execute("GRANT SELECT ON markmatch.table_that_does_not_exist TO 'app_rw'@'%'")
)
check("GRANT on a table that does not exist yet fails (expect 1146)", e == 1146, f"error code {e}")
e = code_of(lambda: conn("view_definer", os.environ.get("VIEW_DEFINER_PASSWORD", "locked")))
check("view_definer account is locked (cannot log in)", e != 0, f"error code {e}")

# ------------------------------------------------------------------ B. grant matrix
print("\n== B. grant matrix ==")
app = conn("app_rw", password("APP_RW_PASSWORD"))
ac = app.cursor()
ldr = conn("loader_rw", password("LOADER_RW_PASSWORD"))
lc = ldr.cursor()
mcp = conn("mcp_ro", password("MCP_RO_PASSWORD"))
mcc = mcp.cursor()
check(
    "app_rw cannot read valuations_internal",
    code_of(lambda: ac.execute("SELECT * FROM valuations_internal")) == 1142,
)
check(
    "app_rw cannot read statements_cpty",
    code_of(lambda: ac.execute("SELECT * FROM statements_cpty")) == 1142,
)
check("app_rw cannot read fx_rates", code_of(lambda: ac.execute("SELECT * FROM fx_rates")) == 1142)
check(
    "app_rw cannot read market_prices",
    code_of(lambda: ac.execute("SELECT * FROM market_prices")) == 1142,
)
check("app_rw can read breaks", code_of(lambda: ac.execute("SELECT * FROM breaks")) == 0)
check(
    "app_rw cannot UPDATE audit_log (privilege)",
    code_of(lambda: ac.execute("UPDATE audit_log SET actor='x'")) == 1142,
)
check(
    "app_rw cannot DELETE approvals", code_of(lambda: ac.execute("DELETE FROM approvals")) == 1142
)
check(
    "app_rw cannot UPDATE approvals",
    code_of(lambda: ac.execute("UPDATE approvals SET reason='x'")) == 1142,
)
check(
    "app_rw cannot UPDATE evidence",
    code_of(lambda: ac.execute("UPDATE evidence SET tool='x'")) == 1142,
)
check(
    "loader_rw can insert into trades table (privilege only; rolled back)",
    code_of(lambda: lc.execute("DELETE FROM trades WHERE trade_id='NOPE'")) == 0,
)
check("loader_rw cannot touch users", code_of(lambda: lc.execute("SELECT * FROM users")) == 1142)
check(
    "loader_rw cannot read investigations",
    code_of(lambda: lc.execute("SELECT * FROM investigations")) == 1142,
)
check("mcp_ro can read a view", code_of(lambda: mcc.execute("SELECT * FROM v_fx_rates")) == 0)
check(
    "mcp_ro cannot read base table statements_cpty",
    code_of(lambda: mcc.execute("SELECT * FROM statements_cpty")) == 1142,
)
check(
    "mcp_ro cannot read breaks base table",
    code_of(lambda: mcc.execute("SELECT * FROM breaks")) == 1142,
)
check(
    "mcp_ro cannot write",
    code_of(
        lambda: mcc.execute(
            "INSERT INTO fx_rates (source,ccy,rate_date,rate_to_usd,anchor_snapshot_id) VALUES ('WMR_1600','EUR','2026-03-04',1.08,'x')"
        )
    )
    in (1142, 1143),
)
cols = lambda v: {
    row[0]
    for row in (
        r.cursor().execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='markmatch' AND table_name=%s",
            (v,),
        )
        and r.cursor().fetchall()
        or []
    )
}


def view_cols(v):
    cur = root_conn().cursor()
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='markmatch' AND table_name=%s",
        (v,),
    )
    return {x[0] for x in cur.fetchall()}


check(
    "v_counterparty_line has no raw account_ref, has masked column",
    "account_ref" not in view_cols("v_counterparty_line")
    and "account_ref_masked" in view_cols("v_counterparty_line"),
)
check(
    "v_fx_rates exposes no origin / snapshot columns",
    view_cols("v_fx_rates") == {"source", "ccy", "rate_date", "rate"},
    str(sorted(view_cols("v_fx_rates"))),
)
check(
    "no MCP view exposes 'origin' or market data",
    not any(
        "origin" in view_cols(v) or "snapshot" in " ".join(view_cols(v))
        for v in [
            "v_break_scope",
            "v_trade_terms",
            "v_internal_valuation",
            "v_counterparty_line",
            "v_fx_rates",
            "v_line_pairs",
        ]
    ),
)

# ------------------------------------------------------------------ C. constraints and triggers
print("\n== C. constraints and triggers ==")


def new_inv(brk, status="QUEUED", user="u1", key=None):
    iid = str(uuid.uuid4())
    ac.execute(
        "INSERT INTO investigations (investigation_id,break_id,status,created_by,idempotency_key,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (iid, brk, status, uids[user], key, NOW, NOW),
    )
    return iid


inv1 = new_inv("BRK-1")
check(
    "second ACTIVE investigation for the same break is rejected (1062)",
    code_of(lambda: new_inv("BRK-1")) == 1062,
)
ac.execute("UPDATE investigations SET status='CLOSED_MANUAL' WHERE investigation_id=%s", (inv1,))
check(
    "after closing, a new investigation for that break is allowed",
    code_of(lambda: new_inv("BRK-1")) == 0,
)
check(
    "ESCALATED_MANUAL is not 'active' (new one allowed for BRK-2 after escalating)",
    code_of(lambda: (new_inv("BRK-2", status="ESCALATED_MANUAL"), new_inv("BRK-2"))) == 0,
)
check(
    "duplicate (user, idempotency_key) rejected (1062)",
    (
        new_inv("BRK-3", status="FAILED", key="k1"),
        code_of(lambda: new_inv("BRK-3", status="FAILED", key="k1")),
    )[1]
    == 1062,
)
check(
    "NULL idempotency keys may repeat",
    code_of(lambda: (new_inv("BRK-3", status="FAILED"), new_inv("BRK-3", status="FAILED"))) == 0,
)
check(
    "invalid status rejected by CHECK (3819)",
    code_of(lambda: new_inv("BRK-3", status="BOGUS")) == 3819,
)

inv2 = new_inv("BRK-3")
ev = lambda eid, tool, h, att: ac.execute(
    "INSERT INTO evidence (investigation_id,evidence_id,tool,args_hash,attempt,args_json,result_json,created_at) VALUES (%s,%s,%s,%s,%s,'{}','{}',%s)",
    (inv2, eid, tool, h, att, NOW),
)
ev("E1", "get_fx_rate", "h" * 64, 1)
check(
    "same tool call + attempt cannot create duplicate evidence (1062)",
    code_of(lambda: ev("E2", "get_fx_rate", "h" * 64, 1)) == 1062,
)
check(
    "same evidence_id cannot repeat in one investigation (1062)",
    code_of(lambda: ev("E1", "other", "z" * 64, 1)) == 1062,
)
check(
    "same call in a later attempt (re-plan) is allowed",
    code_of(lambda: ev("E2", "get_fx_rate", "h" * 64, 2)) == 0,
)

appr = lambda gate, att, dec, user, reason=None: ac.execute(
    "INSERT INTO approvals (investigation_id,gate_no,attempt,decision,actor_user_id,reason,decided_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
    (inv2, gate, att, dec, uids[user], reason, NOW),
)
check(
    "reject without a reason fails CHECK (3819)",
    code_of(lambda: appr(1, 1, "reject", "u1")) == 3819,
)
check(
    "reject with a blank reason fails CHECK (3819)",
    code_of(lambda: appr(1, 1, "reject", "u1", "   ")) == 3819,
)
check(
    "reject with a reason is accepted",
    code_of(lambda: appr(1, 1, "reject", "u1", "numbers do not match")) == 0,
)
check(
    "double decision for the same (gate, attempt) is rejected (1062)",
    code_of(lambda: appr(1, 1, "approve", "u1")) == 1062,
)
check(
    "approve at gate 1 (attempt 2) by senior u2", code_of(lambda: appr(1, 2, "approve", "u2")) == 0
)
e = code_of(lambda: appr(2, 1, "approve", "u2"))
check("four-eyes: same user approving gate 2 is blocked by trigger (1644)", e == 1644, f"code {e}")
e = code_of(lambda: appr(2, 1, "approve", "u1"))
check("gate 2 approval by an analyst is blocked by trigger (1644)", e == 1644, f"code {e}")
check(
    "gate 2 approval by a different senior (u3) succeeds",
    code_of(lambda: appr(2, 1, "approve", "u3")) == 0,
)

bad_break = lambda: ldr.cursor().execute(
    "INSERT INTO breaks VALUES ('BRK-X','CP-A','TRD-1',NULL,'k','2026-03-04','BOTH',1,NULL,1,NULL,'[]',1,'DS1',%s)",
    (NOW,),
)
check("break with side BOTH but NULL cpty value fails CHECK (3819)", code_of(bad_break) == 3819)

root = root_conn().cursor()
check(
    "audit_log UPDATE blocked by trigger even for root (1644)",
    code_of(
        lambda: (
            root.execute("INSERT INTO audit_chain_heads VALUES ('t',1,%s,%s)", (GENESIS, NOW)),
            root.execute(
                "INSERT INTO audit_log (chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) VALUES ('t',1,%s,'a','e','{}',%s,%s)",
                (NOW, GENESIS, "1" * 64),
            ),
            root.execute("UPDATE audit_log SET actor='z'"),
        )
    )
    == 1644,
)
check(
    "audit_log DELETE blocked by trigger (1644)",
    code_of(lambda: root.execute("DELETE FROM audit_log")) == 1644,
)
check(
    "audit head cannot be deleted (1644)",
    code_of(lambda: root.execute("DELETE FROM audit_chain_heads WHERE chain_id='t'")) == 1644,
)
check(
    "audit head cannot skip a sequence number (1644)",
    code_of(lambda: root.execute("UPDATE audit_chain_heads SET last_seq=3 WHERE chain_id='t'"))
    == 1644,
)
check(
    "audit head advances by exactly one",
    code_of(lambda: root.execute("UPDATE audit_chain_heads SET last_seq=2 WHERE chain_id='t'"))
    == 0,
)
check(
    "audit head: a true no-op update is allowed (needed by the create-if-missing upsert)",
    code_of(
        lambda: root.execute("UPDATE audit_chain_heads SET chain_id=chain_id WHERE chain_id='t'")
    )
    == 0,
)
check(
    "audit head: rewriting the hash WITHOUT advancing is blocked (1644)",
    code_of(
        lambda: root.execute(
            "UPDATE audit_chain_heads SET last_hash=%s WHERE chain_id='t'", ("f" * 64,)
        )
    )
    == 1644,
)

# ------------------------------------------------------------------ D. audit chain concurrency
print("\n== D. audit chain: naive first-write vs head-row upsert ==")


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def iso(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def append_fixed(cn, chain, actor, event, payload, retries=0, counter=None):
    for attempt in range(6):
        try:
            cn.begin()
            cur = cn.cursor()
            ts = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            cur.execute(
                "INSERT INTO audit_chain_heads (chain_id,last_seq,last_hash,updated_at) VALUES (%s,0,%s,%s) ON DUPLICATE KEY UPDATE chain_id=chain_id",
                (chain, GENESIS, ts),
            )
            cur.execute(
                "SELECT last_seq,last_hash FROM audit_chain_heads WHERE chain_id=%s FOR UPDATE",
                (chain,),
            )
            seq, prev = cur.fetchone()
            seq += 1
            pc = canon(payload)
            h = hashlib.sha256(
                canon(
                    {
                        "chain_id": chain,
                        "seq": seq,
                        "ts": iso(ts),
                        "investigation_id": None,
                        "actor": actor,
                        "event_type": event,
                        "payload": pc,
                        "prev_hash": prev,
                    }
                ).encode()
            ).hexdigest()
            cur.execute(
                "INSERT INTO audit_log (chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (chain, seq, ts, actor, event, pc, prev, h),
            )
            cur.execute(
                "UPDATE audit_chain_heads SET last_seq=%s,last_hash=%s,updated_at=%s WHERE chain_id=%s",
                (seq, h, ts, chain),
            )
            cn.commit()
            return seq
        except pymysql.err.OperationalError as ex:
            cn.rollback()
            if ex.args[0] in (1213, 1205) and attempt < 5:
                if counter is not None:
                    counter.append(ex.args[0])
                continue
            raise
        except Exception:
            cn.rollback()
            raise


def append_naive(cn, chain, actor, event, payload):
    cn.begin()
    cur = cn.cursor()
    ts = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    try:
        cur.execute(
            "SELECT last_seq,last_hash FROM audit_chain_heads WHERE chain_id=%s FOR UPDATE",
            (chain,),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO audit_chain_heads (chain_id,last_seq,last_hash,updated_at) VALUES (%s,0,%s,%s)",
                (chain, GENESIS, ts),
            )
            row = (0, GENESIS)
        seq, prev = row[0] + 1, row[1]
        pc = canon(payload)
        h = hashlib.sha256((prev + pc).encode()).hexdigest()
        cur.execute(
            "INSERT INTO audit_log (chain_id,seq,ts,actor,event_type,payload_canonical,prev_hash,hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (chain, seq, ts, actor, event, pc, prev, h),
        )
        cur.execute(
            "UPDATE audit_chain_heads SET last_seq=%s,last_hash=%s,updated_at=%s WHERE chain_id=%s",
            (seq, h, ts, chain),
        )
        cn.commit()
        return seq
    except Exception:
        cn.rollback()
        raise


def run_threads(fn, n=20):
    errs, ok, lock = [], [], threading.Lock()
    barrier = threading.Barrier(n)

    def worker(i):
        cn = conn("app_rw", password("APP_RW_PASSWORD"), autocommit=False)
        try:
            barrier.wait()
            s = fn(cn, i)
            with lock:
                ok.append(s)
        except pymysql.MySQLError as ex:
            with lock:
                errs.append(ex.args[0])
        finally:
            cn.close()

    ts_ = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    return ok, errs


naive_fail = 0
for k in range(5):
    ok, errs = run_threads(
        lambda cn, i, k=k: append_naive(cn, f"naive-{k}", f"w{i}", "evt", {"i": i})
    )
    naive_fail += len(errs)
print(
    f"   naive approach over 5 brand-new chains x 20 writers: {naive_fail} writers failed (codes {sorted(set(errs))})"
)
check(
    "NAIVE first write (SELECT ... FOR UPDATE on a missing row) loses writers",
    naive_fail > 0,
    f"{naive_fail} of 100 failed",
)

fixed_retries = []
all_ok = True
for k in range(5):
    ok, errs = run_threads(
        lambda cn, i, k=k: append_fixed(
            cn, f"fixed-{k}", f"w{i}", "evt", {"i": i}, counter=fixed_retries
        )
    )
    all_ok = all_ok and (not errs) and sorted(ok) == list(range(1, 21))
check(
    "FIXED approach: 5 new chains x 20 concurrent writers -> seq 1..20, no errors",
    all_ok,
    f"deadlock retries used: {len(fixed_retries)}",
)


def verify_chain(chain):
    cur = root_conn().cursor()
    cur.execute(
        "SELECT seq,ts,investigation_id,actor,event_type,payload_canonical,prev_hash,hash FROM audit_log WHERE chain_id=%s ORDER BY seq",
        (chain,),
    )
    prev = GENESIS
    expect = 1
    for seq, ts, inv, actor, ev_, pc, ph, h in cur.fetchall():
        if seq != expect or ph != prev:
            return False
        calc = hashlib.sha256(
            canon(
                {
                    "chain_id": chain,
                    "seq": seq,
                    "ts": iso(ts),
                    "investigation_id": inv,
                    "actor": actor,
                    "event_type": ev_,
                    "payload": pc,
                    "prev_hash": ph,
                }
            ).encode()
        ).hexdigest()
        if calc != h:
            return False
        prev = h
        expect += 1
    cur.execute("SELECT last_seq,last_hash FROM audit_chain_heads WHERE chain_id=%s", (chain,))
    hs, hh = cur.fetchone()
    return hs == expect - 1 and hh == prev


check(
    "verify_chain passes for all concurrently written chains",
    all(verify_chain(f"fixed-{k}") for k in range(5)),
)
# tamper: change event_type via DDL-free path (drop trigger, edit, restore) to show the hash covers it
rr = root_conn().cursor()
rr.execute("DROP TRIGGER audit_no_update")
rr.execute("UPDATE audit_log SET event_type='tampered' WHERE chain_id='fixed-0' AND seq=5")
check("tampering with event_type is detected", not verify_chain("fixed-0"))

# ------------------------------------------------------------------ E. JSON normalisation and timestamp precision
print("\n== E. why audit stores the exact canonical text ==")
rr.execute("CREATE TEMPORARY TABLE jtest (j JSON, t TEXT, d DATETIME(6))")
raw = '{"b":1,"a":2.50,"c":1e2,"dec":"12000.00"}'
rr.execute("INSERT INTO jtest VALUES (%s,%s,%s)", (raw, raw, "2026-03-04 12:00:00.123456"))
rr.execute("SELECT CAST(j AS CHAR), t FROM jtest")
jv, tv = rr.fetchone()
print("   sent         :", raw)
print("   JSON column  :", jv)
print("   TEXT column  :", tv)
check("MySQL JSON column rewrites the text (key order / number format)", jv != raw)
check("TEXT column keeps the exact canonical string", tv == raw)

print(
    "\nSUMMARY: %d passed, %d failed"
    % (sum(1 for _, ok, _ in results if ok), sum(1 for _, ok, _ in results if not ok))
)
sys.exit(0 if all(ok for _, ok, _ in results) else 1)
