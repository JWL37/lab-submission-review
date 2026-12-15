from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from examples.lab4.demo import call, demonstrate
from tests.fixtures import EXAMPLES
from school_lab.backup import copy_database
from school_lab.jobs import JobError
from school_lab.sqlite_store import SQLiteJobs


class BackupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "source.db"
        self.copy = self.root / "backup.db"
        self.new = self.root / "restored.db"

    def test_roundtrip(self):
        from contextlib import redirect_stdout
        import io
        with redirect_stdout(io.StringIO()):
            rid = demonstrate(self.source)
            with closing(SQLiteJobs(self.source)) as store:
                item = store.get("sub-002")
                job = store.create(item, "length", "sample", "a", limit=3)
                store.update(job.job_id, "running")
                store.update(job.job_id, "failed", "dependency_unavailable")
                second = store.create(item, "length", "sample", "b", previous=job.job_id)
                store.update(second.job_id, "cancelled", "cancelled")
                expected = store.chain(job.job_id)
            call(self.source, "backup", "--output", self.copy)
            call(self.new, "restore", "--input", self.copy)
            for cmd in [("similarity", rid), ("decisions", rid), ("feedback", rid, "--student-id", "student-002"),
                        ("diagnostics",)]:
                self.assertEqual(call(self.source, *cmd), call(self.new, *cmd))
            with closing(SQLiteJobs(self.new, readonly=True)) as restored:
                self.assertEqual(restored.chain(job.job_id), expected)
                self.assertEqual(restored.get(item.submission_id), item)
            new = call(self.new, "analyze", "sub-002", "--assignments", EXAMPLES / "assignments.json",
                       "--key", "fresh", "--analyzer", "template")
            self.assertEqual(new["status"], "succeeded")

    def test_previous_schema(self):
        from contextlib import redirect_stdout
        import io
        with redirect_stdout(io.StringIO()):
            rid = demonstrate(self.source)
            expected = call(self.source, "similarity", rid)
            with closing(sqlite3.connect(self.source)) as db:
                db.execute("DROP TABLE review_similarity")
            copy_database(self.source, self.copy)
            copy_database(self.copy, self.new)
            for cmd in [("decisions", rid), ("feedback", rid, "--student-id", "student-002")]:
                self.assertEqual(call(self.source, *cmd), call(self.new, *cmd))
            self.assertEqual(call(self.new, "similarity", rid, "--assignments",
                                  EXAMPLES / "assignments.json"), expected)
            with closing(SQLiteJobs(self.source, readonly=True)) as old:
                self.assertFalse(old.has_similarity)

    def test_unexpected_schema_changes(self):
        with closing(SQLiteJobs(self.source, initialize=True)) as store:
            store.db.execute("ALTER TABLE review_similarity ADD COLUMN unexpected TEXT")
            with self.assertRaises(JobError):
                copy_database(self.source, self.copy)
            store.db.executescript("DROP TABLE review_similarity; DROP TABLE teacher_decisions;")
            with self.assertRaises(JobError):
                copy_database(self.source, self.copy)
        self.assertFalse(self.copy.exists())

    def test_no_overwrite(self):
        with closing(SQLiteJobs(self.source, initialize=True)):
            pass
        self.copy.write_bytes(b"occupied")
        original = self.source.read_bytes()
        for target in (self.source, self.copy):
            with self.assertRaises(JobError):
                copy_database(self.source, target)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.copy.read_bytes(), b"occupied")

    def test_invalid_source(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("CREATE TABLE unrelated (id INTEGER)")
        self.copy.write_bytes(b"broken")
        for path in (self.source, self.copy, self.root / "absent"):
            with self.assertRaises(JobError):
                copy_database(path, self.new)
            self.assertFalse(self.new.exists())
        self.assertEqual(set(self.root.iterdir()), {self.copy, self.source})
