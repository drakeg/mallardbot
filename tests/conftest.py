"""Every test database is SQLite by default, or a new PostgreSQL database when MALLARDBOT_TEST_POSTGRES is set.

MALLARDBOT_TEST_POSTGRES=postgresql://user:password@127.0.0.1/postgres python -m pytest -q
The account must be allowed to create databases.
"""
import os, secrets, sys, tempfile
from pathlib import Path
import pytest, sqlalchemy as sa

ADMIN = os.getenv("MALLARDBOT_TEST_POSTGRES")
if ADMIN: ADMIN = sa.make_url(ADMIN).set(drivername="postgresql+psycopg")
CREATED = []

def new_database(data):
    """URL of an empty database for the data directory."""
    if not ADMIN: return f"sqlite:///{Path(data) / 'mallardbot.sqlite3'}"
    name = "mallardbot_test_" + secrets.token_hex(6)
    with sa.create_engine(ADMIN, isolation_level="AUTOCOMMIT").connect() as c: c.exec_driver_sql(f"CREATE DATABASE {name}")
    CREATED.append(name)
    return ADMIN.set(database=name).render_as_string(hide_password=False)

def environment(data, url, **extra):
    return {**os.environ, "MALLARDBOT_DATA_DIR": str(data), "DATABASE_URL": url, "PYTHONPATH": str(Path(__file__).parents[1]), **extra}

def pytest_unconfigure():
    if CREATED:
        with sa.create_engine(ADMIN, isolation_level="AUTOCOMMIT").connect() as c:
            for name in CREATED: c.exec_driver_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")

# The in-process app reads these at import time.
os.environ["MALLARDBOT_DATA_DIR"] = tempfile.mkdtemp(prefix="mallardbot-test-")
os.environ["DATABASE_URL"] = new_database(os.environ["MALLARDBOT_DATA_DIR"])
for name in ("MALLARDBOT_PUBLIC_URL", "MALLARDBOT_TRUSTED_PROXIES", "MALLARDBOT_SECURE_COOKIE"): os.environ.pop(name, None)
