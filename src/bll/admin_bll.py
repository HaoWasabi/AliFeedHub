import re
from typing import Optional

from werkzeug.security import check_password_hash, generate_password_hash

from bll.singleton import Singleton
from dal.admin_dal import AdminDAL


MIN_PASSWORD_LENGTH = 8
_USERNAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


class AdminBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__admin_dal = AdminDAL()
            self._initialized = True

    def create_admin(self, username: str, password: str) -> bool:
        return self.__admin_dal.save_admin(username, generate_password_hash(password))

    def authenticate(self, username: str, password: str) -> Optional[str]:
        admin = self.__admin_dal.get_admin(username)
        # Hash a dummy value for unknown users to keep timing similar.
        stored = admin.password_hash if admin else generate_password_hash("invalid")
        if check_password_hash(stored, password) and admin:
            return admin.username
        return None

    def exists(self, username: str) -> bool:
        return self.__admin_dal.get_admin(username) is not None

    def change_password(self, username: str, current_password: str, new_password: str) -> None:
        """Change an admin's password. Raises ValueError with a user-facing message."""
        if not self.authenticate(username, current_password):
            raise ValueError("Mật khẩu hiện tại không đúng.")
        self._check_password(new_password)
        if not self.__admin_dal.update_password(username, generate_password_hash(new_password)):
            raise ValueError("Không thể đổi mật khẩu.")

    def add_admin(self, username: str, password: str) -> None:
        """Create a new admin without overwriting an existing one. Raises ValueError."""
        if not _USERNAME_RE.fullmatch(username):
            raise ValueError("Tên đăng nhập chỉ gồm chữ, số, '.', '_', '-' (tối đa 64 ký tự).")
        self._check_password(password)
        if not self.__admin_dal.insert_admin(username, generate_password_hash(password)):
            raise ValueError("Tên đăng nhập đã tồn tại hoặc không thể tạo.")

    @staticmethod
    def _check_password(password: str) -> None:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự.")

    def get_all_admins(self):
        return self.__admin_dal.get_all_admins()

    def insert_admin(self, username: str, password: str) -> bool:
        return self.__admin_dal.insert_admin(username, generate_password_hash(password))

    def change_password(self, username: str, current: str, new: str) -> bool:
        if not self.authenticate(username, current):
            return False
        return self.__admin_dal.save_admin(username, generate_password_hash(new))
