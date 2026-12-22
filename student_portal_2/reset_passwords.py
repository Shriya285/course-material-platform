"""Give every account that still has an old unsalted hash a new temporary password.

Run once after upgrading: python reset_passwords.py
Accounts that already have salted hashes are left alone.
"""
import secrets

from app import app, execute, hash_password, query


def main():
    with app.app_context():
        users = query("SELECT user_id, role, password FROM users ORDER BY role, user_id")
        old = [u for u in users if not u["password"].startswith("pbkdf2:")]
        if not old:
            print("Nothing to reset: every account already has a salted hash.")
            return
        new = {u["user_id"]: secrets.token_urlsafe(9) for u in old}
        # One transaction: either every account is reset or none is.
        execute(*[("UPDATE users SET password = %s WHERE user_id = %s", (hash_password(pw), uid))
                  for uid, pw in new.items()])
        print(f"Reset {len(old)} account(s). Temporary passwords, shown only once:\n")
        for u in old:
            print(f"  {u['role']:8} {u['user_id']:20} {new[u['user_id']]}")


if __name__ == "__main__":
    main()
