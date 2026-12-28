"""Explicit offline account administration. Never creates default credentials."""
import argparse
import getpass
import os
import sqlite3
from pathlib import Path
from .service import Desk
from . import auth

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",default=os.getenv("SMARTDESK_V2_DB",str(Path(__file__).resolve().parents[1]/"smartdesk-auth.sqlite3")))
    sub=parser.add_subparsers(dest="command",required=True)
    init=sub.add_parser("init");init.add_argument("--username",default="admin");init.add_argument("--team",default="support")
    team=sub.add_parser("team-add");team.add_argument("name")
    user=sub.add_parser("user-add");user.add_argument("username");user.add_argument("--role",choices=auth.ROLES,required=True);user.add_argument("--team",required=True)
    disable=sub.add_parser("disable");disable.add_argument("username")
    args=parser.parse_args()
    desk=Desk(args.db)
    password=None
    if args.command in {"init","user-add"}:
        password=getpass.getpass("Password (12–128 characters): ")
        if password!=getpass.getpass("Repeat password: "):
            parser.error("Passwords differ.")
    try:
        with desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if args.command=="init":
                if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
                    raise ValueError("Accounts already exist; initialization refused.")
                auth.add_team(db,args.team);auth.add_account(db,args.username,password,"admin",args.team)
            elif args.command=="team-add":
                if not db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():raise ValueError("Initialize the administrator first.")
                auth.add_team(db,args.name)
            elif args.command=="user-add":
                if not db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():raise ValueError("Initialize the administrator first.")
                auth.add_account(db,args.username,password,args.role,args.team)
            else:
                account=db.execute("SELECT role,active FROM accounts WHERE username=?",(args.username,)).fetchone()
                if not account:raise ValueError("Account not found.")
                if account["role"]=="admin" and account["active"] and db.execute("SELECT COUNT(*) FROM accounts WHERE role='admin' AND active=1").fetchone()[0]<=1:
                    raise ValueError("Keep at least one active administrator.")
                db.execute("UPDATE accounts SET active=0 WHERE username=?",(args.username,))
                db.execute("DELETE FROM sessions WHERE username=?",(args.username,))
    except (ValueError,sqlite3.IntegrityError) as exc:
        parser.error(str(exc))
    print("Account administration completed.")

if __name__=="__main__":main()
