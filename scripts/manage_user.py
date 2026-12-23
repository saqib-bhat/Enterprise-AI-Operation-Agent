"""Create a user, change the role or password of one, or block one.

    python scripts/manage_user.py asha admin
    python scripts/manage_user.py asha --disable

The password is asked for and never shown. The user's open sessions end.
"""
from __future__ import annotations

import argparse
import getpass
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auth.store import LONGEST_PASSWORD, ROLES, SHORTEST_PASSWORD, USERNAME, disable_user, save_user


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("username")
    parser.add_argument("role", nargs="?", choices=ROLES)
    parser.add_argument("--disable", action="store_true", help="block this user")
    args = parser.parse_args()
    username = args.username.lower()

    if args.disable:
        found = disable_user(username)
        print(f"{username} is blocked" if found else f"ERROR: there is no user {username}")
        return 0 if found else 1
    if not args.role:
        parser.error("give a role, or --disable")
    if not re.fullmatch(USERNAME, username):
        parser.error("use 3 to 50 letters, digits, dots, dashes or underscores, and do not start with demo-")
    password = getpass.getpass("Password: ")
    if not SHORTEST_PASSWORD <= len(password) <= LONGEST_PASSWORD:
        print(f"ERROR: use {SHORTEST_PASSWORD} to {LONGEST_PASSWORD} characters")
        return 1
    if password != getpass.getpass("Password again: "):
        print("ERROR: the passwords differ")
        return 1
    save_user(username, args.role, password)
    print(f"{username} can sign in as {args.role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
