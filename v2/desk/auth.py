"""Local account provisioning and revocable session authentication."""
import hashlib
import hmac
import secrets
import time
import re

ITERATIONS=600_000
SESSION_SECONDS=8*60*60
COOKIE="sd_session"
KEY=re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")
ROLES=("admin","agent","viewer")
SCHEMA="""
CREATE TABLE IF NOT EXISTS teams (
  name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS accounts (
  username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','agent','viewer')),
  team TEXT NOT NULL REFERENCES teams(name),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES accounts(username),
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS login_limits (
  client TEXT PRIMARY KEY, window_start INTEGER NOT NULL, attempts INTEGER NOT NULL
);
"""

def hash_password(password):
    salt=secrets.token_hex(16)
    digest=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"

def verify_password(password,encoded):
    try:
        scheme,count,salt,expected=encoded.split("$")
        if scheme!="pbkdf2_sha256" or int(count)!=ITERATIONS:return False
        digest=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),ITERATIONS)
        return hmac.compare_digest(digest.hex(),expected)
    except (ValueError,TypeError):return False

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def identity(db,token):
    if not token:return None
    row=db.execute("""SELECT a.username,a.role,a.team FROM sessions s
        JOIN accounts a ON a.username=s.username
        WHERE s.token_hash=? AND s.expires_at>? AND a.active=1""",(digest(token),int(time.time()))).fetchone()
    return dict(row) if row else None

def require(db,token,roles=None):
    from .service import Problem
    user=identity(db,token)
    if not user:raise Problem(401,"Sign in to continue.")
    if roles and user["role"] not in roles:raise Problem(403,"Your role cannot perform this operation.")
    return user

def scope(user,team):
    from .service import Problem
    if user["role"]!="admin" and user["team"]!=team:
        # Do not reveal another team's incident existence.
        raise Problem(404,"Record not found.")

def add_team(db,name):
    if not KEY.fullmatch(name):raise ValueError("Use a lowercase team key, 3–64 characters.")
    db.execute("INSERT INTO teams(name) VALUES(?)",(name,))

def add_account(db,username,password,role,team):
    if not KEY.fullmatch(username) or role not in ROLES or not 12<=len(password)<=128:
        raise ValueError("Use a lowercase username, valid role, and password of 12–128 characters.")
    db.execute("INSERT INTO accounts(username,password_hash,role,team) VALUES(?,?,?,?)",
               (username,hash_password(password),role,team))

def issue(db,username):
    token=secrets.token_urlsafe(32);now=int(time.time())
    db.execute("DELETE FROM sessions WHERE expires_at<=?",(now,))
    db.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token),username,now+SESSION_SECONDS))
    return token
