"""Set a new password for an account from the server, for when nobody can sign in.

    python -m app.recover              (the owner)
    python -m app.recover USERNAME
    python -m app.recover --list

Whoever can run commands on the server already controls its data, so this asks for no other proof.
The account is signed out everywhere. Nothing else about it changes.
"""
import argparse
import getpass
import sys
from sqlalchemy import delete, inspect, select
from .db import SessionLocal, Audit, LoginSession, User, engine
from .security import hash_password

MIN_LENGTH, MAX_LENGTH = 12, 200

def say(message):
    print(message, file=sys.stderr, flush=True)

def new_password():
    if not sys.stdin.isatty(): return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass(f"New password ({MIN_LENGTH} or more characters): ")
    if getpass.getpass("Repeat it: ") != first:
        say("The passwords did not match. Nothing was changed.")
        return None
    return first

def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.recover", description="Set a new password for a MallardBot account")
    parser.add_argument("username", nargs="?", help="Account to recover. Default: the owner")
    parser.add_argument("--list", action="store_true", help="Show the accounts and exit")
    args = parser.parse_args(argv)
    if not inspect(engine).has_table("users"):
        say("No MallardBot database was found. Check MALLARDBOT_DATA_DIR and DATABASE_URL.")
        return 1
    with SessionLocal() as db:
        users = db.scalars(select(User).order_by(User.id)).all()
        if args.list:
            for user in users: print(f"{user.username} ({user.role}{'' if user.enabled else ', disabled'})")
            return 0
        user = next((u for u in users if (u.username == args.username if args.username else u.role == "owner")), None)
        if not user:
            say(f"There is no account named {args.username}. Use --list to see them." if args.username else "This installation has no owner yet. Open it in a browser to create one.")
            return 1
        user_id, name, enabled = user.id, user.username, user.enabled
    say(f"Setting a new password for {name}.")
    password = new_password()
    if password is None: return 1
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        say(f"Use {MIN_LENGTH} to {MAX_LENGTH} characters. Nothing was changed.")
        return 1
    hashed = hash_password(password)
    with SessionLocal() as db:
        db.get(User, user_id).password_hash = hashed
        db.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
        db.add(Audit(actor_id=None, action="account.recovered", details=f"user={user_id} from the server"))
        db.commit()
    say(f"Done. Sign in as {name}." + ("" if enabled else " This account is disabled: an administrator must enable it under Team first."))
    return 0

if __name__ == "__main__":
    sys.exit(main())
