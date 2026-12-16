import hashlib
import time

from flask_login import UserMixin


class User(UserMixin):
    def __init__(self, row):
        self.id = row["UserID"]
        self.username = row["Username"]
        self.passwordHash = row["PasswordHash"]
        self.firstName = row["FirstName"]
        self.lastName = row["LastName"]
        self.publicRSAKey = row["PublicRSAKey"]
        self.demoID = row["DemoID"]
        self.expiresAt = row["ExpiresAt"]

    def get_id(self):
        """What the login cookie holds. It changes with the password, so changing that logs out every browser."""
        return f"{self.id}.{hashlib.sha256((self.passwordHash or '').encode()).hexdigest()[:32]}"

    @property
    def expired(self):
        return self.expiresAt is not None and self.expiresAt <= time.time()
