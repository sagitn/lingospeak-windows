"""Durable observed XP gains; one live run per user in a shared local directory."""

from contextlib import contextmanager
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import uuid

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _now():
    return dt.datetime.now().astimezone()


class _UserLock:
    def __init__(self, base, userid):
        directory = base / "run_locks"
        directory.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(userid.encode("utf-8")).hexdigest() + ".lock"
        self.file = open(directory / name, "a+b", buffering=0)
        self.pid = os.getpid()
        try:
            if os.name == "nt":
                if os.fstat(self.file.fileno()).st_size == 0:
                    self.file.write(b"\0")
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise RuntimeError("User already has an active run") from exc
            raise

    def close(self):
        if self.file.closed:
            return
        try:
            if self.pid == os.getpid():
                if os.name == "nt":
                    self.file.seek(0)
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


def _connect(path):
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


class RunLedger:
    """Own one run. Keep this object alive until finish; each observe is committed."""

    def __init__(self, base_dir):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.base_dir / "run_ledger.sqlite3"
        self.run_id = None
        self.userid = None
        self.has_inventory = False
        self._lock = None
        self._mutex = threading.RLock()
        self._pid = os.getpid()
        connection = _connect(self.path)
        try:
            with connection:
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY, userid TEXT NOT NULL,
                        device TEXT NOT NULL, mode TEXT NOT NULL,
                        started_at TEXT NOT NULL, finished_at TEXT,
                        state TEXT NOT NULL, reason TEXT, confirmed INTEGER NOT NULL DEFAULT 0,
                        baseline_xp INTEGER, last_xp INTEGER, last_observed_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS runs_user ON runs(userid);
                    CREATE TABLE IF NOT EXISTS observations (
                        id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
                        observed_at TEXT NOT NULL, local_date TEXT NOT NULL,
                        xp INTEGER NOT NULL, increment INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS observations_run_xp ON observations(run_id, xp);
                    CREATE TABLE IF NOT EXISTS chapter_snapshots (
                        userid TEXT PRIMARY KEY, full_at TEXT, updated_at TEXT NOT NULL,
                        ratings TEXT NOT NULL
                    );
                """)
        finally:
            connection.close()

    def _check_process(self):
        if self._pid != os.getpid():
            raise RuntimeError("Create a new RunLedger after fork")

    def begin(self, userid, device, mode):
        """Acquire the user lock, persist a new run, and return its UUID string."""
        with self._mutex:
            self._check_process()
            if self._lock is not None:
                raise RuntimeError("This ledger already owns a run")
            userid = str(userid)
            if not userid.strip():
                raise ValueError("userid must not be empty")
            lock = _UserLock(self.base_dir, userid)
            try:
                run_id = uuid.uuid4().hex
                connection = _connect(self.path)
                try:
                    with connection:
                        connection.execute("BEGIN IMMEDIATE")
                        # Owning the lock proves earlier unfinished runs have lost their owner.
                        connection.execute(
                            "UPDATE runs SET state='interrupted', reason='owner_lost' "
                            "WHERE userid=? AND state='running'", (userid,))
                        connection.execute(
                            "INSERT INTO runs(run_id, userid, device, mode, started_at, state) "
                            "VALUES (?, ?, ?, ?, ?, 'running')",
                            (run_id, userid, str(device), str(mode), _now().isoformat()))
                finally:
                    connection.close()
            except BaseException:
                lock.close()
                raise
            self._lock = lock
            self.run_id = run_id
            self.userid = userid
            self.has_inventory = False
            return run_id

    @contextmanager
    def chapter_sync(self, userid):
        """Lock an account for a list-only scan without creating an XP run."""
        with self._mutex:
            self._check_process()
            if self._lock is not None or not userid:
                raise RuntimeError("Cannot start chapter sync")
            self._lock = _UserLock(self.base_dir, userid)
            self.userid = userid
            try:
                yield
            finally:
                self._lock.close()
                self._lock = self.userid = None

    def save_chapters(self, userid, ratings, *, full):
        """Replace a verified inventory, or refresh just the rows seen on the way."""
        if not ratings or any(not title or type(scored) is not int or type(total) is not int
                              or not 0 <= scored <= total or not total
                              for title, (scored, total) in ratings.items()):
            raise ValueError("Invalid chapter counts")
        with self._mutex:
            self._check_process()
            if not userid or userid != self.userid or self._lock is None:
                raise RuntimeError("Chapter account mismatch")
            now = _now().isoformat()
            full_at = now if full else None
            connection = _connect(self.path)
            try:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    old = connection.execute(
                        "SELECT * FROM chapter_snapshots WHERE userid=?", (userid,)).fetchone()
                    if old and not full:
                        known = json.loads(old["ratings"])
                        # A changed catalog needs another full scan. Never count removed
                        # or renamed courses using a previous edition's totals.
                        if all(t in known and known[t][1] == pair[1] for t, pair in ratings.items()):
                            full_at = old["full_at"]
                            known.update(ratings)
                            ratings = known
                        elif not old["full_at"]:
                            known.update(ratings)
                            ratings = known
                    connection.execute(
                        "INSERT OR REPLACE INTO chapter_snapshots VALUES (?, ?, ?, ?)",
                        (userid, full_at, now, json.dumps(ratings, ensure_ascii=False)))
                self.has_inventory = full_at is not None
            finally:
                connection.close()

    def observe(self, xp):
        """Record cumulative account XP; first reading is a zero-gain baseline."""
        return self._observe_at(xp, _now())

    def _observe_at(self, xp, timestamp):
        if isinstance(xp, bool) or not isinstance(xp, int) or not 0 <= xp <= 2**63 - 1:
            raise ValueError("xp must be a nonnegative SQLite-range integer")
        with self._mutex:
            self._check_process()
            if self.run_id is None:
                raise RuntimeError("No active run")
            connection = _connect(self.path)
            try:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    previous = connection.execute(
                        "SELECT MAX(xp) FROM observations WHERE run_id=?", (self.run_id,)).fetchone()[0]
                    increment = 0 if previous is None else max(0, xp - previous)
                    connection.execute(
                        "INSERT INTO observations(run_id, observed_at, local_date, xp, increment) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (self.run_id, timestamp.isoformat(), timestamp.date().isoformat(), xp, increment))
                    connection.execute(
                        "UPDATE runs SET baseline_xp=COALESCE(baseline_xp, ?), last_xp=?, "
                        "last_observed_at=? WHERE run_id=?",
                        (xp, xp, timestamp.isoformat(), self.run_id))
                return increment
            finally:
                connection.close()

    def finish(self, reason, confirmed=True):
        """Persist closure then unlock. Confirmation is the caller's assertion, not XP proof."""
        if not isinstance(confirmed, bool):
            raise ValueError("confirmed must be bool")
        with self._mutex:
            self._check_process()
            if self.run_id is None:
                raise RuntimeError("No active run")
            connection = _connect(self.path)
            try:
                with connection:
                    connection.execute(
                        "UPDATE runs SET state=?, reason=?, confirmed=?, finished_at=? WHERE run_id=?",
                        ("finished" if confirmed else "incomplete", str(reason), int(confirmed),
                         _now().isoformat(), self.run_id))
            finally:
                connection.close()
            self._lock.close()
            self._lock = None
            self.run_id = None
            self.userid = None

    def __del__(self):
        lock = getattr(self, "_lock", None)
        if lock is not None:
            lock.close()


def _chapter_report(row):
    ratings = json.loads(row["ratings"])
    pending = [{"title": title, "scored": scored, "total": total, "unrated": total - scored}
               for title, (scored, total) in ratings.items() if scored < total]
    return {"full_at": row["full_at"], "updated_at": row["updated_at"],
            "count": len(ratings), "completed": len(ratings) - len(pending),
            "total": sum(total for _, total in ratings.values()),
            "unrated": sum(c["unrated"] for c in pending), "pending": pending}


def _legacy_accounts(base):
    """Old readers predate the XP ledger. Use only an explicitly matching ID."""
    for path in base.glob("daily*_progress.*.json"):
        match = re.fullmatch(r"daily(?:_farm)?_progress\.([A-Za-z0-9][A-Za-z0-9_.@-]{0,127})\.json", path.name)
        if not match or match[1].lower() in ("default", "null", "undefined"):
            continue
        try:
            data = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("userid") == match[1]:
            yield match[1]


def read_report(base_dir):
    """Return a JSON-serializable dict with users -> days/runs. Never invent final XP."""
    base = Path(base_dir).resolve()
    path = base / "run_ledger.sqlite3"
    report = {"generated_at": _now().isoformat(), "users": {
        uid: {"days": {}, "runs": [], "chapters": None} for uid in _legacy_accounts(base)}}
    if not path.exists():
        return report
    connection = _connect(path)
    try:
        connection.execute("BEGIN")
        runs = connection.execute("SELECT * FROM runs ORDER BY started_at, run_id").fetchall()
        observations = connection.execute("SELECT * FROM observations ORDER BY id").fetchall()
        # Do not migrate an older database on a GET request.
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chapter_snapshots'").fetchone():
            for row in connection.execute("SELECT * FROM chapter_snapshots"):
                user = report["users"].setdefault(row["userid"], {"days": {}, "runs": []})
                user["chapters"] = _chapter_report(row)
    finally:
        connection.close()
    by_run = {}
    owners = {r["run_id"]: r["userid"] for r in runs}
    # Observation IDs reflect commit order even across clock changes or interrupted runs.
    # Existing databases already persisted the very first sample, including a real zero.
    first, latest = {}, {}
    for row in observations:
        by_run.setdefault(row["run_id"], []).append(dict(row))
        uid = owners[row["run_id"]]
        first.setdefault(uid, row)
        latest[uid] = row
    for row in runs:
        run = dict(row)
        run["confirmed"] = bool(run["confirmed"])
        run["status"] = run["state"]
        if run["state"] == "running":
            try:
                lock = _UserLock(base, run["userid"])
            except RuntimeError:
                run["status"] = "active"
            else:
                lock.close()
                run["status"] = "interrupted"
        run["incomplete"] = run["status"] != "finished"
        run["observations"] = by_run.get(run["run_id"], [])
        run["observed_gain"] = sum(item["increment"] for item in run["observations"])
        run["total_gain"] = run["observed_gain"] if run["confirmed"] and run["baseline_xp"] is not None else None
        user = report["users"].setdefault(run["userid"], {"days": {}, "runs": []})
        user["runs"].append(run)
        for item in run["observations"]:
            day = user["days"].setdefault(item["local_date"], {
                "observed_gain": 0, "confirmed_gain": 0, "incomplete_gain": 0, "run_ids": []})
            day["observed_gain"] += item["increment"]
            day["incomplete_gain" if run["incomplete"] else "confirmed_gain"] += item["increment"]
            if run["run_id"] not in day["run_ids"]:
                day["run_ids"].append(run["run_id"])
    for uid, user in report["users"].items():
        user.setdefault("chapters", None)
        user.update(first_xp=None, first_observed_at=None, current_xp=None, cumulative_change=None)
        # Older clients sometimes started a run while the UI still showed an em dash.
        # Preserve that history without attributing its observations to any account.
        if uid.strip() in {"—", "-", "--", "…", "..."}:
            user["unassigned"] = True
            continue
        if uid in first:
            user.update(first_xp=first[uid]["xp"], first_observed_at=first[uid]["observed_at"],
                        current_xp=latest[uid]["xp"],
                        cumulative_change=latest[uid]["xp"] - first[uid]["xp"])
    return report
