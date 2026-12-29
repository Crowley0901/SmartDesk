"""Versioned team SLA policies. Revision zero is the immutable default."""
import json

DEFAULT = {"Critical": (15, 240), "High": (60, 480), "Normal": (240, 1440)}
SCHEMA = """
CREATE TABLE IF NOT EXISTS sla_policies (
    team TEXT NOT NULL REFERENCES teams(name),
    revision INTEGER NOT NULL CHECK(revision > 0),
    durations TEXT NOT NULL,
    PRIMARY KEY(team, revision)
);
"""

def get(db, team, revision=None):
    from .service import Problem
    if not db.execute("SELECT 1 FROM teams WHERE name=?", (team,)).fetchone():
        raise Problem(404, "Team not found.")
    if revision == 0:
        return 0, DEFAULT
    row = db.execute(
        "SELECT revision,durations FROM sla_policies WHERE team=?" +
        (" ORDER BY revision DESC LIMIT 1" if revision is None else " AND revision=?"),
        (team,) if revision is None else (team, revision),
    ).fetchone()
    if row:
        return row["revision"], {k: tuple(v) for k,v in json.loads(row["durations"]).items()}
    if revision is not None:
        raise RuntimeError("Missing historical SLA policy.")
    return 0, DEFAULT

def display(revision, durations):
    return {"revision": revision, "durations": {k: {"response_minutes": v[0], "resolution_minutes": v[1]} for k,v in durations.items()}}

def update(db, team, expected, durations, actor, reason):
    from .service import Problem
    from .administration import event
    revision, old = get(db, team)
    if revision != expected:
        raise Problem(409, "Stale SLA policy; reload before saving.")
    ordered = [durations[k] for k in DEFAULT]
    if any(not 1 <= r <= s <= 43200 for r,s in ordered):
        raise Problem(422, "Use 1–43200 minutes with response no longer than resolution.")
    if any(a[0]>b[0] or a[1]>b[1] for a,b in zip(ordered,ordered[1:])):
        raise Problem(422, "Critical deadlines must be no longer than High, then Normal.")
    if durations == old:
        return display(revision, old)
    revision += 1
    db.execute("INSERT INTO sla_policies VALUES(?,?,?)", (team,revision,json.dumps(durations,sort_keys=True)))
    event(db,actor,"web","sla_policy_updated",team,f"Revision {revision}: {reason}")
    return display(revision,durations)
