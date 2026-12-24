"""Password hashing, encrypted provider secrets, and revocable sessions."""
import hashlib
import os
import secrets
import tempfile
from datetime import timedelta
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from cryptography.fernet import Fernet
from .db import DATA_DIR, now

hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
KEY_PATH = DATA_DIR / "encryption.key"

def cipher():
    # Never overwrite the key: restored database secrets need the original key.
    if not KEY_PATH.exists():
        fd, temp = tempfile.mkstemp(dir=DATA_DIR, prefix=".key-")  # Created with mode 0600.
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
        try:
            os.link(temp, KEY_PATH)  # Atomic and never replaces a key another request just made.
        except FileExistsError:
            pass
        finally:
            os.unlink(temp)
    return Fernet(KEY_PATH.read_bytes())

def encrypt(value: str) -> str:
    return cipher().encrypt(value.encode()).decode() if value else ""

def decrypt(value: str) -> str:
    return cipher().decrypt(value.encode()).decode() if value else ""

def hash_password(pw: str) -> str:
    return hasher.hash(pw)

def valid_password(pw: str, stored: str) -> bool:
    try:
        return hasher.verify(stored, pw)
    except (VerifyMismatchError, VerificationError):
        return False

def new_session():
    token = secrets.token_urlsafe(48)
    return token, hashlib.sha256(token.encode()).hexdigest(), secrets.token_urlsafe(32), now() + timedelta(days=7)

def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
