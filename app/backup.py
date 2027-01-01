"""Back up, verify and restore a whole installation: database, encryption key and workspaces.

    python -m app.backup create FILE     (FILE may be - for standard output)
    python -m app.backup verify FILE     (- reads standard input)
    python -m app.backup restore FILE    (only into an empty installation)

The database is stored as rows, not as an engine-specific file, so a SQLite backup can be
restored to PostgreSQL and the reverse. Sign-in sessions are left out: users sign in again.
"""
import argparse
import hashlib
import io
import json
import os
import secrets
import re
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import DateTime, MetaData, func, inspect, select, text
from .db import DATA_DIR, IS_SQLITE, LOCK_BOOTSTRAP, LOCK_MIGRATE, Base, alembic_config, check_adoptable, exclusive, maintenance_engine, upgrade
from .security import KEY_PATH
from .tools import visible_path

FORMAT = 1
DATABASE, KEY, MANIFEST = "database.jsonl", "encryption.key", "manifest.json"
WORKSPACES = DATA_DIR / "workspaces"

class BackupError(Exception):
    pass

def say(message):
    print(message, file=sys.stderr, flush=True)

def known_revisions():
    from alembic.script import ScriptDirectory
    return {s.revision for s in ScriptDirectory.from_config(alembic_config()).walk_revisions()}

def reflect(conn):
    names = set(inspect(conn).get_table_names())
    meta = MetaData()
    meta.reflect(conn, only=[t for t in Base.metadata.tables if t in names])
    return meta

def read_revision(conn):
    names = inspect(conn).get_table_names()
    if "users" not in names:
        raise BackupError("No MallardBot database was found. Check MALLARDBOT_DATA_DIR and DATABASE_URL.")
    check_adoptable(conn)
    if "alembic_version" in names:
        return conn.scalar(text("SELECT version_num FROM alembic_version"))
    return "0002" if "runs" in names else "0001"  # Made before migrations existed.

def valid_member(name):
    parts = name.split("/")
    if name in (DATABASE, KEY, MANIFEST):
        return True
    if not (parts[0] == "workspaces" and len(parts) >= 3 and re.fullmatch(r"[0-9]{1,10}", parts[1])):
        return False
    # Git metadata and tracked dotfiles must survive backups. Extraction still
    # forbids traversal, absolute paths, symlinks and special archive entries.
    if len(parts) >= 6 and parts[2] == "repositories":
        return all(p not in ("", ".", "..") and "\\" not in p and "\x00" not in p for p in parts[3:])
    return visible_path(parts[2:])

def row_secrets(table, row):
    column = {"providers": "encrypted_key", "connectors": "encrypted_secret", "mcp_servers": "encrypted_secret",
        "triggers": "encrypted_secret", "bots": "encrypted_secret", "mcp_accounts": "encrypted_secret", "git_accounts": "encrypted_secret"}.get(table)
    return [(f"{table[:-1]} '{row.get('name') or row.get('login') or row.get('user_id')}'", row[column])] if column and row[column] else []

def check_secrets(key, secrets):
    for name, value in secrets:
        try:
            Fernet(key or b"").decrypt(value.encode())
        except (InvalidToken, ValueError):
            raise BackupError(f"The encryption key does not open the saved secret for {name}. Restore the original encryption.key, or enter that secret again.")

def create(out):
    files = {}
    def add(tar, name, stream, size):
        info = tarfile.TarInfo(name)
        info.size, info.mode, info.mtime = size, 0o600, int(datetime.now().timestamp())
        digest = hashlib.sha256()
        class Tee:
            def read(self, n=-1):
                chunk = stream.read(n); digest.update(chunk); return chunk
        tar.addfile(info, Tee())
        files[name] = digest.hexdigest()
    with tempfile.TemporaryFile() as rows, tarfile.open(fileobj=out, mode="w|gz") as tar:
        counts, secrets = {}, []
        options = {} if IS_SQLITE else {"isolation_level": "REPEATABLE READ"}
        with maintenance_engine("BEGIN", **options).begin() as conn:
            revision = read_revision(conn)
            if revision not in known_revisions():
                raise BackupError("This database was upgraded by a newer MallardBot. Use that version to back it up.")
            for table in reflect(conn).sorted_tables:
                if table.name == "login_sessions": continue
                for row in conn.execution_options(yield_per=500).execute(select(table)).mappings():
                    data = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()}
                    rows.write(json.dumps([table.name, data]).encode() + b"\n")
                    counts[table.name] = counts.get(table.name, 0) + 1
                    secrets += row_secrets(table.name, data)
        key = KEY_PATH.read_bytes() if KEY_PATH.exists() else None
        check_secrets(key, secrets)
        size = rows.tell(); rows.seek(0)
        add(tar, DATABASE, rows, size)
        if key: add(tar, KEY, io.BytesIO(key), len(key))
        for folder, dirs, names in os.walk(WORKSPACES, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".clone-"))
            for name in sorted(names):
                path = Path(folder, name)
                member = path.relative_to(DATA_DIR).as_posix()
                if name.startswith(".tmp-"): continue
                if path.is_symlink() or not valid_member(member):
                    say(f"Skipped {member}: not a file MallardBot manages")
                    continue
                try:
                    data = path.read_bytes()
                except FileNotFoundError:
                    continue  # Deleted while the backup was running.
                add(tar, member, io.BytesIO(data), len(data))
        manifest = json.dumps({"format": FORMAT, "revision": revision, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "rows": counts, "files": dict(files)}, indent=1).encode()
        add(tar, MANIFEST, io.BytesIO(manifest), len(manifest))
    return json.loads(manifest)

MIN_FREE = 200_000_000  # Stop unpacking before the disk is full, which would also stop the running app.

def unpack(source, staging):
    """Extract only expected names into staging and check every hash. Nothing else is touched."""
    seen = {}
    try:
        with tarfile.open(fileobj=source, mode="r|gz") as tar:
            for member in tar:
                if not member.isreg() or not valid_member(member.name) or member.name in seen:
                    raise BackupError(f"Unexpected entry in backup: {member.name[:200]!r}")
                target = staging / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with open(target, "xb") as f, tar.extractfile(member) as data:
                    while chunk := data.read(1 << 20):
                        if shutil.disk_usage(staging).free < MIN_FREE: raise BackupError("There is not enough free disk space on the server to unpack this backup.")
                        digest.update(chunk); f.write(chunk)
                target.chmod(0o600)
                seen[member.name] = digest.hexdigest()
        manifest = json.loads((staging / MANIFEST).read_text())
        seen.pop(MANIFEST)
        if manifest["format"] != FORMAT or manifest["revision"] not in known_revisions():
            raise BackupError("This backup was made by a newer MallardBot. Use that version to restore it.")
        if manifest["files"] != seen or DATABASE not in seen:
            raise BackupError("The backup is damaged: its contents do not match its manifest.")
    except (tarfile.TarError, EOFError, OSError, ValueError, KeyError, TypeError) as exc:
        raise BackupError(f"The backup is incomplete or not a MallardBot backup ({type(exc).__name__}).")
    key = staging / KEY
    secrets = [s for t, r in read_rows(staging) for s in row_secrets(t, r)]
    check_secrets(key.read_bytes() if key.exists() else None, secrets)
    return manifest

def read_rows(staging):
    with open(staging / DATABASE, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)

def insert_rows(conn, staging):
    tables = reflect(conn).tables
    name, batch = None, []
    def flush():
        if batch: conn.execute(tables[name].insert(), batch)
        batch.clear()
    for table, row in read_rows(staging):
        if table != name or len(batch) >= 500:
            flush(); name = table
        for column in tables[table].columns:
            value = row.get(column.name)
            if isinstance(value, str):
                if isinstance(column.type, DateTime): row[column.name] = datetime.fromisoformat(value)
                elif not IS_SQLITE: row[column.name] = value.replace("\x00", "")
        batch.append(row)
    flush()
    if not IS_SQLITE:
        for table in tables.values():
            if "id" in table.columns:
                conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), GREATEST((SELECT MAX(id) FROM {table.name}), 1), (SELECT COUNT(*) > 0 FROM {table.name}))"))

def restore(source, replace=False):
    """Load a backup. replace overwrites an installation in use; the caller stops all work and saves a copy first."""
    staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=DATA_DIR))
    placed, aside = [], []
    try:
        manifest = unpack(source, staging)
        if not replace and (KEY_PATH.exists() or (WORKSPACES.exists() and any(WORKSPACES.iterdir()))):
            raise BackupError(f"{DATA_DIR} already holds an encryption key or workspaces. Restore into an empty data directory.")
        with maintenance_engine().begin() as conn:
            if not IS_SQLITE:
                exclusive(conn, LOCK_MIGRATE); exclusive(conn, LOCK_BOOTSTRAP)
            check_adoptable(conn)
            existing = reflect(conn)
            if not replace and "users" in existing.tables and conn.scalar(select(func.count()).select_from(existing.tables["users"])):
                raise BackupError("The target database already has accounts. Restore into an empty database.")
            # Rebuild an unclaimed schema at the backup's own revision, load it, then upgrade.
            existing.drop_all(conn)
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
            upgrade(conn, manifest["revision"])
            insert_rows(conn, staging)
            upgrade(conn)
            if replace:
                for path in (KEY_PATH, WORKSPACES):
                    if path.exists():
                        old = DATA_DIR / f".replaced-{secrets.token_hex(6)}"
                        os.rename(path, old); aside.append((old, path))
            elif WORKSPACES.exists(): WORKSPACES.rmdir()
            for name in (KEY, "workspaces"):
                if (staging / name).exists():
                    os.rename(staging / name, DATA_DIR / name)
                    placed.append(DATA_DIR / name)
    except BaseException:
        for path in placed:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        for old, path in aside: os.rename(old, path)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    for old, _ in aside: shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    return manifest

# --- From the browser ------------------------------------------------------

SAVED = DATA_DIR / "backups"  # Made before a restore replaces everything.
KEEP_SAVED = 3
SAVED_NAME = re.compile(r"before-restore-[0-9]{8}-[0-9]{6}-[0-9]{6}\.tar\.gz")

def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

def create_file(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out: return create(out)
    except BaseException:
        os.unlink(path)
        raise

def saved_copies():
    return sorted((p for p in SAVED.iterdir() if SAVED_NAME.fullmatch(p.name) and p.is_file()), reverse=True) if SAVED.is_dir() else []

def save_copy():
    SAVED.mkdir(mode=0o700, exist_ok=True)
    path = SAVED / f"before-restore-{stamp()}-{datetime.now(timezone.utc):%f}.tar.gz"
    create_file(path)
    for old in saved_copies()[KEEP_SAVED:]: old.unlink(missing_ok=True)
    return path.name

def check_file(path):
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=DATA_DIR) as staging, open(path, "rb") as source:
        return unpack(source, Path(staging))

def clean_up():
    """Remove what an interrupted download, upload or restore left behind. Run before the app starts work."""
    for path in DATA_DIR.iterdir():
        if path.name.startswith((".backup-", ".upload-", ".restore-")):
            shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)

def summary(manifest):
    files = sum(name.startswith("workspaces/") for name in manifest["files"])
    return f"{manifest['rows'].get('users', 0)} accounts, {manifest['rows'].get('chats', 0)} conversations, {files} workspace files (made {manifest['created_at']})"

def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.backup", description="Back up or restore MallardBot")
    parser.add_argument("action", choices=("create", "verify", "restore"))
    parser.add_argument("file", help="Backup file, or - for standard input/output")
    args = parser.parse_args(argv)
    try:
        if args.action == "create":
            if args.file == "-":
                manifest = create(sys.stdout.buffer)
            else:
                manifest = create_file(args.file)
            say(f"Backed up {summary(manifest)}. This file contains the encryption key: store it as a secret.")
        else:
            with (sys.stdin.buffer if args.file == "-" else open(args.file, "rb")) as source:
                if args.action == "restore":
                    say(f"Restored {summary(restore(source))}. Start MallardBot and sign in.")
                else:
                    with tempfile.TemporaryDirectory() as staging:
                        say(f"Backup is intact: {summary(unpack(source, Path(staging)))}")
    except (BackupError, RuntimeError, OSError) as exc:
        say(f"Error: {exc}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
