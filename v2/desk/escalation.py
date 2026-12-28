"""Persistent, idempotent SLA escalation and local inbox delivery.

No external messaging, no external accounts, and no background worker.
"""
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS escalations (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    clock TEXT NOT NULL CHECK(clock IN ('response','resolution')),
    due_at TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    delivered_at TEXT,
    read_at TEXT,
    read_by TEXT REFERENCES accounts(username),
    UNIQUE(ticket_id,clock),
    CHECK(delivered_at IS NULL OR delivered_at >= detected_at),
    CHECK((read_at IS NULL AND read_by IS NULL) OR (read_at IS NOT NULL AND read_by IS NOT NULL AND delivered_at IS NOT NULL AND read_at >= delivered_at))
);
CREATE INDEX IF NOT EXISTS escalations_delivery ON escalations(delivered_at,id);
"""


def detect(db, row, now, stamp):
    """Record the first observed breach of each SLA clock, even if completed late."""
    created = 0
    for clock, deadline, actual in (
        ("response", row["response_due"], row["acknowledged_at"]),
        ("resolution", row["resolution_due"], row["resolved_at"]),
    ):
        end = datetime.fromisoformat(actual) if actual else now
        if end > datetime.fromisoformat(deadline):
            created += db.execute("""INSERT INTO escalations(ticket_id,clock,due_at,detected_at)
                VALUES(?,?,?,?) ON CONFLICT(ticket_id,clock) DO NOTHING""",
                (row["id"],clock,deadline,stamp(now))).rowcount
    return created


def display(row):
    item = dict(row)
    item["status"] = "read" if item["read_at"] else "delivered" if item["delivered_at"] else "pending"
    return item


def list_items(db, limit=100, before=None, team=None):
    return [display(r) for r in db.execute("""SELECT e.*, t.title, t.priority, t.status AS ticket_status
        FROM escalations e JOIN tickets t ON t.id=e.ticket_id
        WHERE (? IS NULL OR e.id<?) AND (? IS NULL OR t.team=?) ORDER BY e.id DESC LIMIT ?""",(before,before,team,team,limit))]


def deliver(db, now, stamp, limit=100):
    """Atomically deliver queued events to the local inbox.

    No external side effect occurs. A rollback leaves every event pending and
    safe to retry. An event already delivered is never moved back to pending.
    """
    rows = db.execute("""SELECT id FROM escalations WHERE delivered_at IS NULL
        AND detected_at<=? ORDER BY id LIMIT ?""",(stamp(now),limit)).fetchall()
    for row in rows:
        db.execute("UPDATE escalations SET delivered_at=? WHERE id=? AND delivered_at IS NULL",
                   (stamp(now),row["id"]))
    return len(rows)
