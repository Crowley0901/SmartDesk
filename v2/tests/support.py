"""Fictional accounts and isolated sessions for lifecycle tests."""
from fastapi.testclient import TestClient
from desk import auth

HEADERS={"X-SmartDesk-Request":"1"}
PASSWORD="local-test-password-123"
PASSWORD_HASH=auth.hash_password(PASSWORD)

def setup_accounts(desk):
    with desk.connect() as db:
        auth.add_team(db,"support");auth.add_team(db,"network")
        for username,role,team in (("alex","admin","support"),("morgan","agent","support"),
                                   ("sam","agent","network"),("viewer","viewer","support")):
            db.execute("INSERT INTO accounts(username,password_hash,role,team) VALUES(?,?,?,?)",
                       (username,PASSWORD_HASH,role,team))

def session_client(app,username,case):
    with app.state.desk.connect() as db:token=auth.issue(db,username)
    client=TestClient(app,headers=HEADERS,cookies={auth.COOKIE:token})
    case.addCleanup(client.close)
    return client
