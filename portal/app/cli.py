"""Command-line helpers (account set-up and recovery).

  python -m app.cli adduser <username> [--role owner]   (asks for the password, or reads it from stdin)
  python -m app.cli passwd <username>                    (reads the new password from stdin)
  python -m app.cli users
"""
import getpass
import sys

from . import auth, db


def _read_pw():
    if sys.stdin.isatty():
        pw = getpass.getpass("Password: ")
        if pw != getpass.getpass("Again: "):
            sys.exit("The passwords don't match")
    else:
        pw = sys.stdin.readline().rstrip("\n")
    if not pw:
        sys.exit("No password given on stdin")
    return pw


def main(argv):
    if len(argv) >= 2 and argv[0] == "adduser":
        role = "owner"
        if "--role" in argv:
            role = argv[argv.index("--role") + 1]
        try:
            auth.create_user(argv[1], _read_pw(), role)
        except Exception as exc:  # noqa: BLE001 - print any failure plainly and exit
            sys.exit(getattr(exc, "detail", str(exc)))
        print(f"Created {role} account '{argv[1]}'.")
    elif len(argv) >= 2 and argv[0] == "passwd":
        pw = _read_pw()
        try:
            auth.validate_new_password(pw)
        except Exception as exc:  # noqa: BLE001 - print any failure plainly and exit
            sys.exit(getattr(exc, "detail", str(exc)))
        row = db.one("SELECT id FROM users WHERE username=?", (argv[1],))
        if not row:
            sys.exit("No such user")
        db.run("UPDATE users SET pw_hash=?, disabled=0 WHERE id=?", (auth.hash_password(pw), row["id"]))
        auth.end_user_sessions(row["id"])
        print("Password updated.")
    elif argv[:1] == ["users"]:
        for u in db.q("SELECT username, role, disabled FROM users ORDER BY username"):
            print(f"{u['username']:24} {u['role']:10} {'disabled' if u['disabled'] else ''}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
