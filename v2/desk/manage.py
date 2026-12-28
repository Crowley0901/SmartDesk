"""Offline bootstrap and account recovery. Never creates default credentials."""
import argparse
import getpass
import os
import sqlite3
from pathlib import Path
from .service import Desk,Problem
from . import auth,administration as admin

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",default=os.getenv("SMARTDESK_V2_DB",str(Path(__file__).resolve().parents[1]/"smartdesk-auth.sqlite3")))
    sub=parser.add_subparsers(dest="command",required=True)
    init=sub.add_parser("init");init.add_argument("--username",default="admin");init.add_argument("--team",default="support")
    team=sub.add_parser("team-add");team.add_argument("name")
    user=sub.add_parser("user-add");user.add_argument("username");user.add_argument("--role",choices=auth.ROLES,required=True);user.add_argument("--team",required=True)
    for action in ("disable","enable","reset-password"):
        command=sub.add_parser(action);command.add_argument("username")
    args=parser.parse_args()
    desk=Desk(args.db)
    password=None
    if args.command in {"init","user-add","reset-password"}:
        password=getpass.getpass("Password (12–128 characters): ")
        if password!=getpass.getpass("Repeat password: "):
            parser.error("Passwords differ.")
    try:
        with desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            exists=db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
            if args.command=="init":
                if exists:raise ValueError("Accounts already exist; initialization refused.")
                admin.create_team(db,args.team,"local-operator","cli")
                admin.create_account(db,args.username,password,"admin",args.team,"local-operator","cli")
            elif not exists:
                raise ValueError("Initialize the administrator first.")
            elif args.command=="team-add":
                admin.create_team(db,args.name,"local-operator","cli")
            elif args.command=="user-add":
                admin.create_account(db,args.username,password,args.role,args.team,"local-operator","cli")
            elif args.command=="reset-password":
                admin.reset_password(db,args.username,password,"local-operator","cli")
            else:
                admin.set_active(db,args.username,args.command=="enable","local-operator","cli")
    except (ValueError,sqlite3.IntegrityError,Problem) as exc:
        parser.error(str(exc))
    print("Account administration completed.")

if __name__=="__main__":main()
