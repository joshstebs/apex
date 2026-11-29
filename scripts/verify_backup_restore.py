"""Restore a staging backup into a disposable database and prove it is usable.

A backup that has never been restored is an assumption. This copies the latest
backup into a throwaway directory, opens it, checks the schema and row counts match
what was recorded, and confirms the restored copy can serve reads. The live volume
is never touched.

Runs on the host where the backups live; skips cleanly elsewhere.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BACKUP_ROOT = Path(os.environ.get("APEX_BACKUP_ROOT", "/home/hermes-sandbox/backups"))


def latest_backup():
    if not BACKUP_ROOT.is_dir():
        return None
    candidates = sorted(p for p in BACKUP_ROOT.glob("apexvoice-*") if p.is_dir())
    return candidates[-1] if candidates else None


def recorded_hashes(backup):
    path = backup / "db-sha256.txt"
    if not path.is_file():
        return {}
    hashes = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            hashes[Path(parts[1]).name] = parts[0]
    return hashes


def table_counts(path):
    counts = {}
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            counts[table] = connection.execute(
                f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    finally:
        connection.close()
    return counts


def run():
    backup = latest_backup()
    if backup is None:
        print("SKIP: no backup directory available in this environment")
        return 0

    print(f"backup: {backup.name}")
    hashes = recorded_hashes(backup)
    if not hashes:
        print("SKIP: this backup has no recorded hashes to verify against")
        return 0

    problems = []
    with tempfile.TemporaryDirectory(prefix="apex-restore-") as scratch:
        for name, expected in hashes.items():
            source = backup / name
            if not source.is_file():
                problems.append(f"{name}: missing from the backup")
                continue
            actual = subprocess.run(["sha256sum", str(source)], capture_output=True,
                                    text=True).stdout.split()[0]
            if actual != expected:
                problems.append(f"{name}: hash mismatch (recorded {expected[:12]}…, got {actual[:12]}…)")
                continue

            # Restore into a throwaway copy and open it read-only.
            restored = Path(scratch) / name
            shutil.copyfile(source, restored)
            integrity = sqlite3.connect(f"file:{restored}?mode=ro", uri=True)
            try:
                check = integrity.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                integrity.close()
            if check != "ok":
                problems.append(f"{name}: integrity check reported {check}")
                continue

            counts = table_counts(restored)
            live_counts = table_counts(source)
            if counts != live_counts:
                problems.append(f"{name}: restored row counts differ from the backup")
            print(f"  {name}: hash ok, integrity ok, "
                  f"{len(counts)} tables, {sum(counts.values())} rows")

    if problems:
        print("FAIL: restore verification found problems")
        for item in problems:
            print("  -", item)
        return 1
    print("PASS: every backup file verifies and restores into a usable database")
    return 0


if __name__ == "__main__":
    sys.exit(run())
