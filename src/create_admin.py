"""Create or reset an admin account.

Usage: python src/create_admin.py [username] [password]
If the password is omitted, a random one is generated and printed once.
"""
import secrets
import sys

from bll.admin_bll import AdminBLL


def main():
    username = sys.argv[1] if len(sys.argv) > 1 else "admin"
    password = sys.argv[2] if len(sys.argv) > 2 else secrets.token_urlsafe(12)
    if not AdminBLL().create_admin(username, password):
        sys.exit("Không thể tạo tài khoản admin.")
    print(f"Admin: {username}\nPassword: {password}")


if __name__ == "__main__":
    main()
