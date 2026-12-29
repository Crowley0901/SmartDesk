"""Shared support knowledge: append-only revisions and scoped incident evidence."""
from .triage import ARTICLES

MAX_ARTICLES=250
MAX_LINKS=50
SCHEMA="""
CREATE TABLE IF NOT EXISTS knowledge_revisions (
  article_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
  category TEXT NOT NULL, title TEXT NOT NULL, english TEXT NOT NULL,
  spanish TEXT NOT NULL, guidance TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('published','archived')),
  actor TEXT REFERENCES accounts(username), reason TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY(article_id,revision)
);
CREATE TABLE IF NOT EXISTS incident_knowledge (
  ticket_id INTEGER NOT NULL REFERENCES tickets(id),
  article_id TEXT NOT NULL, article_revision INTEGER NOT NULL,
  ticket_version INTEGER NOT NULL, actor TEXT NOT NULL REFERENCES accounts(username),
  note TEXT NOT NULL, linked_at TEXT NOT NULL,
  PRIMARY KEY(ticket_id,article_id,article_revision),
  UNIQUE(ticket_id,ticket_version),
  FOREIGN KEY(article_id,article_revision) REFERENCES knowledge_revisions(article_id,revision),
  FOREIGN KEY(ticket_id,ticket_version) REFERENCES events(ticket_id,version)
);
"""
LATEST="""SELECT r.* FROM knowledge_revisions r JOIN (
    SELECT article_id, MAX(revision) AS revision FROM knowledge_revisions GROUP BY article_id
) latest ON latest.article_id=r.article_id AND latest.revision=r.revision"""

def seed(db, created_at):
    for ident,category,title,english,spanish,guidance in ARTICLES:
        db.execute("""INSERT INTO knowledge_revisions(article_id,revision,category,title,english,spanish,guidance,state,actor,reason,created_at)
            SELECT ?,1,?,?,?,?,?,'published',NULL,'Built-in support article',?
            WHERE NOT EXISTS (SELECT 1 FROM knowledge_revisions WHERE article_id=?)""",
            (ident,category,title,english,spanish,guidance,created_at,ident))

def current(db, ident):
    found=db.execute("SELECT * FROM knowledge_revisions WHERE article_id=? ORDER BY revision DESC LIMIT 1",(ident,)).fetchone()
    return dict(found) if found else None

def published_corpus(db):
    """Fit against the currently published corpus only, in deterministic order."""
    return [(r["article_id"],r["category"],r["title"],r["english"],r["spanish"],r["guidance"],r["revision"])
            for r in db.execute(LATEST+" WHERE r.state='published' ORDER BY r.article_id")]

def catalog(db, search=None, include_archived=False, limit=25, offset=0, include_audit=False):
    # The shared directory is capped. Unicode casefold is literal, not a SQL wildcard.
    records=[dict(r) for r in db.execute(LATEST+" ORDER BY r.article_id")]
    if not include_archived:
        records=[r for r in records if r["state"]=="published"]
    if search:
        term=search.casefold()
        records=[r for r in records if term in " ".join(r[k] for k in ("article_id","category","title","english","spanish","guidance")).casefold()]
    page=records[offset:offset+limit]
    if not include_audit:
        for record in page:
            record.pop("actor");record.pop("reason")
    return {"items":page,"total":len(records),"has_next":offset+limit<len(records),"has_previous":offset>0}

def history(db, ident, before=None, limit=25):
    from .service import Problem
    if current(db,ident) is None:raise Problem(404,"Knowledge article not found.")
    args=[ident];clause=""
    if before is not None:clause=" AND revision<?";args.append(before)
    result=[dict(r) for r in db.execute("SELECT * FROM knowledge_revisions WHERE article_id=?"+clause+" ORDER BY revision DESC LIMIT ?",(*args,limit+1))]
    return {"items":result[:limit],"next_before":result[limit-1]["revision"] if len(result)>limit else None}

def publish(db, ident, payload, actor, created_at):
    from .service import Problem
    existing=current(db,ident)
    expected=payload["expected_revision"]
    if (existing["revision"] if existing else 0)!=expected:
        raise Problem(409,"Stale knowledge revision; reload the article before publishing.")
    if not existing:
        if payload["state"]!="published":raise Problem(422,"A new article must be published.")
        count=db.execute("SELECT COUNT(DISTINCT article_id) FROM knowledge_revisions").fetchone()[0]
        if count>=MAX_ARTICLES:raise Problem(409,"The local knowledge directory is full.")
    fields=("category","title","english","spanish","guidance","state")
    if existing and all(existing[k]==payload[k] for k in fields):
        raise Problem(422,"Change the content or publication state before saving a revision.")
    revision=expected+1
    db.execute("""INSERT INTO knowledge_revisions(article_id,revision,category,title,english,spanish,guidance,state,actor,reason,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(ident,revision,*(payload[k] for k in fields),actor,payload["reason"],created_at))
    return current(db,ident)

def linked(db,ticket_id):
    return [dict(r) for r in db.execute("""SELECT k.article_id,k.article_revision,k.ticket_version,k.actor,k.note,k.linked_at,
        r.category,r.title,r.guidance,r.english,r.spanish
        FROM incident_knowledge k JOIN knowledge_revisions r ON r.article_id=k.article_id AND r.revision=k.article_revision
        WHERE k.ticket_id=? ORDER BY k.ticket_version DESC""",(ticket_id,))]

def validate_link(db,ticket_id,ident,revision):
    from .service import Problem
    article=current(db,ident)
    if not article or article["state"]!="published":
        raise Problem(404,"Published knowledge article not found.")
    if article["revision"]!=revision:raise Problem(409,"Knowledge article changed; load its current revision.")
    if db.execute("SELECT 1 FROM incident_knowledge WHERE ticket_id=? AND article_id=? AND article_revision=?",(ticket_id,ident,revision)).fetchone():
        raise Problem(409,"This knowledge revision is already linked to the incident.")
    if db.execute("SELECT COUNT(*) FROM incident_knowledge WHERE ticket_id=?",(ticket_id,)).fetchone()[0]>=MAX_LINKS:
        raise Problem(409,"The incident has reached the knowledge-link limit.")
    return article
