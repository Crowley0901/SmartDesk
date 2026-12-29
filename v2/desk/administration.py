"""Account lifecycle operations; callers own a write transaction."""
import sqlite3
from . import auth
from .service import Problem, stamp, utc_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS administration_events (
    id INTEGER PRIMARY KEY,
    actor TEXT NOT NULL, source TEXT NOT NULL CHECK(source IN ('web','cli')),
    action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
"""

def event(db, actor, source, action, target, detail):
    db.execute(
        "INSERT INTO administration_events(actor,source,action,target,detail,occurred_at) VALUES(?,?,?,?,?,?)",
        (actor,source,action,target,detail,stamp(utc_now())),
    )

def account(db, username):
    row = db.execute("SELECT username,role,team,active FROM accounts WHERE username=?", (username,)).fetchone()
    if not row:
        raise Problem(404, "Account not found.")
    return dict(row)

def create_team(db, name, actor, source):
    try:
        auth.add_team(db, name)
    except sqlite3.IntegrityError as exc:
        raise Problem(409, "Team already exists.") from exc
    except ValueError as exc:
        raise Problem(422, str(exc)) from exc
    event(db,actor,source,"team_created",name,"Team created")
    return {"name":name}

def create_account(db, username, password, role, team, actor, source):
    if not db.execute("SELECT 1 FROM teams WHERE name=?", (team,)).fetchone():
        raise Problem(422,"Select an existing team.")
    try:
        auth.add_account(db, username, password, role, team)
    except sqlite3.IntegrityError as exc:
        raise Problem(409,"Username already exists.") from exc
    except ValueError as exc:
        raise Problem(422,str(exc)) from exc
    event(db,actor,source,"account_created",username,f"{role} · {team}")
    return account(db,username)

def set_active(db, username, active, actor, source):
    current=account(db,username)
    if bool(current["active"]) == active:
        return current
    if not active:
        if source=="web" and username==actor:
            raise Problem(409,"You cannot disable your own account.")
        if current["role"]=="admin" and db.execute(
            "SELECT COUNT(*) FROM accounts WHERE role='admin' AND active=1"
        ).fetchone()[0] <= 1:
            raise Problem(409,"Keep at least one active administrator.")
        if db.execute("SELECT 1 FROM tickets WHERE assignee=? AND status IN ('Acknowledged','In progress') LIMIT 1",(username,)).fetchone():
            raise Problem(409,"Reassign active incidents before disabling this account.")
    db.execute("UPDATE accounts SET active=? WHERE username=?",(int(active),username))
    # Never revive sessions after re-enabling an account.
    db.execute("DELETE FROM sessions WHERE username=?",(username,))
    event(db,actor,source,"account_enabled" if active else "account_disabled",username,"Access enabled" if active else "Access revoked")
    return account(db,username)

def reset_password(db,username,password,actor,source):
    account(db,username)
    if not 12<=len(password)<=128:
        raise Problem(422,"Password must contain 12–128 characters.")
    db.execute("UPDATE accounts SET password_hash=? WHERE username=?",(auth.hash_password(password),username))
    db.execute("DELETE FROM sessions WHERE username=?",(username,))
    event(db,actor,source,"password_reset",username,"All sessions revoked")
    return account(db,username)

def overview(db, before=None):
    accounts=[dict(r) for r in db.execute("SELECT username,role,team,active FROM accounts ORDER BY username")]
    teams=[dict(r) for r in db.execute("""SELECT t.name,
        (SELECT COUNT(*) FROM accounts a WHERE a.team=t.name AND a.active=1) AS active_accounts,
        (SELECT COUNT(*) FROM tickets i WHERE i.team=t.name AND i.status NOT IN ('Resolved','Closed')) AS active_incidents
        FROM teams t ORDER BY t.name""")]
    args=(before,) if before is not None else ()
    where="WHERE id<?" if before is not None else ""
    events=[dict(r) for r in db.execute(f"SELECT * FROM administration_events {where} ORDER BY id DESC LIMIT 51",args)]
    next_before=events[49]["id"] if len(events)>50 else None
    return {"teams":teams,"accounts":accounts,"events":events[:50],"next_before":next_before}


def membership(db, username, role, team, expected_role, expected_team, expected_active, actor):
    """Reject stale access changes and prevent orphaned active incidents."""
    current = account(db, username)
    if (current["role"],current["team"],bool(current["active"])) != (expected_role,expected_team,expected_active):
        raise Problem(409,"Account membership changed; reload before saving.")
    if (role,team) == (current["role"],current["team"]):
        return current
    if username == actor:
        raise Problem(409,"You cannot change your own membership.")
    if role not in auth.ROLES or not db.execute("SELECT 1 FROM teams WHERE name=?",(team,)).fetchone():
        raise Problem(422,"Select an existing team and valid role.")
    if current["active"] and current["role"]=="admin" and role!="admin":
        if db.execute("SELECT COUNT(*) FROM accounts WHERE role='admin' AND active=1").fetchone()[0]<=1:
            raise Problem(409,"Keep at least one active administrator.")
    if role != "admin" and db.execute("""SELECT 1 FROM tickets WHERE assignee=?
        AND status IN ('Acknowledged','In progress') AND (?='viewer' OR team<>?) LIMIT 1""",(username,role,team)).fetchone():
        raise Problem(409,"Reassign active incidents before changing this membership.")
    db.execute("UPDATE accounts SET role=?,team=? WHERE username=?",(role,team,username))
    db.execute("DELETE FROM sessions WHERE username=?",(username,))
    event(db,actor,"web","membership_changed",username,f'{current["role"]} · {current["team"]} → {role} · {team}; sessions revoked')
    return account(db,username)
