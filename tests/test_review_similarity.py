"""Проверка оснований преподавателя на версиях из SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from school_lab.analysis import LengthAnalyzer
from school_lab.comparison import compare
from school_lab.features import extractor
from school_lab.jobs import JobError
from school_lab.reports import AnalysisContext, load_assignments
from school_lab.review_similarity import similarity
from school_lab.sqlite_store import SQLiteJobs
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST, SECOND


class ReviewSimilarityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "review.db"
        self.store = SQLiteJobs(self.path, initialize=True)
        self.addCleanup(self.store.close)
        self.config = load_assignments(EXAMPLES / "assignments.json")
        self.item = parse_submission(SECOND)
        self.peer = parse_submission(FIRST)
        self.store.add(self.item)
        self.rid = self.publish(self.item, "first")

    def publish(self, item, key):
        context = AnalysisContext(self.config[item.assignment_id])
        job = self.store.create(item, "length", context.config_hash, key)
        self.store.update(job.job_id, "running")
        report = LengthAnalyzer().analyze(item, context)
        self.store.update(job.job_id, "succeeded", report=report)
        return report.report_id

    def test_versions_and_lab2_parity(self):
        other = replace(self.peer, submission_id="other")
        for item in (other, self.peer, replace(self.item, submission_id="own"),
                     replace(self.peer, submission_id="foreign", assignment_id="other")):
            self.store.add(item)
        result = similarity(self.store, self.rid, self.config)
        prepare = extractor(self.config)
        left = prepare(self.item, self.item.content_hash)
        for method in ("token", "ast"):
            expected = [compare(left[method], prepare(s, s.content_hash)[method])
                        for s in (other, self.peer)]
            self.assertEqual(result[method]["top_k"], json.loads(json.dumps(expected)))
            self.assertEqual(result[method]["unscored"], [])
        row = result["token"]["top_k"][0]
        self.assertEqual(row["right"]["template"], [[1, 1]])
        self.assertEqual(row["evidence"][0]["left"], [1, 1])
        self.assertEqual(row["evidence"][0]["right"], [3, 3])
        self.assertFalse(result["ast"]["top_k"][0]["evidence"])

    def test_empty_snapshot(self):
        with self.assertRaises(JobError):
            similarity(self.store, self.rid)
        first = similarity(self.store, self.rid, self.config)
        self.assertTrue(first["explanation"])
        for method in ("token", "ast"):
            self.assertEqual(first[method], {"top_k": [], "unscored": []})
        self.store.add(self.peer)
        self.assertEqual(similarity(self.store, self.rid, self.config), first)

    def test_different_leaders(self):
        renamed = self.item.code.replace("values", "numbers").replace("total", "result")
        changed = self.item.code.replace("return total", "return total + 1")
        self.store.add(replace(self.peer, submission_id="rename", code=renamed))
        self.store.add(replace(self.peer, submission_id="edit", code=changed))
        result = similarity(self.store, self.rid, self.config, k=1)
        for method, sid in (("token", "edit"), ("ast", "rename")):
            row, = result[method]["top_k"]
            self.assertEqual(row["right"]["submission_id"], sid)

    def test_null_zero_and_syntax_error(self):
        self.store.add(replace(self.peer, submission_id="invalid", code="if True print(1)"))
        self.store.add(replace(self.peer, submission_id="zero", code="x = 1"))
        result = similarity(self.store, self.rid, self.config)
        self.assertEqual([r["score"] for r in result["token"]["top_k"]], [0, 0])
        error, = result["ast"]["unscored"]
        self.assertIsNone(error["score"])
        self.assertIn("invalid", error["explanation"])
        self.assertIn("SyntaxError", error["explanation"])
        self.assertEqual(len(result["ast"]["top_k"]), 1)

    def test_only_template(self):
        template = self.config["sum"].allowed_template
        item = replace(self.item, submission_id="new", code=template)
        self.store.add(item)
        self.store.add(replace(self.peer, code=template))
        result = similarity(self.store, self.publish(item, "new"), self.config)
        for method in ("token", "ast"):
            row, = result[method]["unscored"]
            self.assertIsNone(row["score"])
            self.assertEqual(row["union"], 0)
            self.assertEqual(row["left"]["template"], [[1, 1]])
            self.assertEqual(row["right"]["template"], [[1, 1]])
            self.assertFalse(result[method]["top_k"])

    def test_limit_and_new_report(self):
        for sid in ("d", "a", "c", "b"):
            self.store.add(replace(self.peer, submission_id=sid))
        first = similarity(self.store, self.rid, self.config)
        self.assertEqual([r["right"]["submission_id"] for r in first["token"]["top_k"]],
                         ["a", "b", "c"])
        self.store.add(replace(self.peer, submission_id="later", code=self.item.code))
        with patch("school_lab.review_similarity.extractor", side_effect=AssertionError):
            again = similarity(self.store, self.rid, self.config, k=5)
            self.assertEqual(len(again["token"]["top_k"]), 4)
            self.assertEqual(similarity(self.store, self.rid), first)
        new = similarity(self.store, self.publish(self.item, "again"), self.config)
        self.assertEqual(new["token"]["top_k"][0]["right"]["submission_id"], "later")
        self.assertEqual(similarity(self.store, self.rid), first)

    def test_conflicts_before_and_after_publication(self):
        changed = {"sum": replace(self.config["sum"], allowed_template="new")}
        with self.assertRaises(JobError):
            similarity(self.store, "unknown", self.config)
        for config in ({}, changed):
            with self.assertRaises(JobError):
                similarity(self.store, self.rid, config)
        with self.assertRaises(JobError):
            similarity(self.store, self.rid)
        first = similarity(self.store, self.rid, self.config)
        with self.assertRaises(JobError):
            similarity(self.store, self.rid, changed)
        self.assertEqual(similarity(self.store, self.rid), first)

    def test_wrong_report_identity(self):
        db = self.store.db
        original, = db.execute("SELECT payload_json FROM analysis_reports").fetchone()
        for field in ("report_id", "submission_id", "submission_hash", "config_hash"):
            with self.subTest(field=field), db:
                changed = json.dumps(json.loads(original) | {field: "wrong"})
                db.execute("UPDATE analysis_reports SET payload_json=?", (changed,))
                with self.assertRaises(JobError):
                    similarity(self.store, self.rid, self.config)
                self.assertEqual(db.execute("SELECT count(*) FROM review_similarity").fetchone()[0], 0)

    def test_rollback_and_lost_response(self):
        self.store.add(self.peer)
        self.store.db.execute("""
            CREATE TRIGGER fail_write AFTER INSERT ON review_similarity
            BEGIN SELECT RAISE(ABORT, 'rollback'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            similarity(self.store, self.rid, self.config)
        self.store.db.execute("DROP TRIGGER fail_write")
        with self.assertRaises(JobError):
            similarity(self.store, self.rid)
        with patch("school_lab.review_similarity.rank_pairs", side_effect=ConnectionError):
            with self.assertRaises(ConnectionError):
                similarity(self.store, self.rid, self.config)
        with closing(SQLiteJobs(self.path)) as reopened, patch(
            "school_lab.review_similarity.extractor", side_effect=AssertionError
        ):
            saved = similarity(reopened, self.rid)
            self.assertEqual(similarity(reopened, self.rid, self.config), saved)
            self.assertEqual(len(saved["token"]["top_k"]), 1)

    def test_concurrent_publication(self):
        self.store.add(self.peer)
        barrier = Barrier(2)

        def prepare(*args):
            barrier.wait(timeout=5)
            return extractor(*args)

        def request():
            with closing(SQLiteJobs(self.path)) as store:
                return similarity(store, self.rid, self.config)

        with patch("school_lab.review_similarity.extractor", prepare), ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(request) for _ in range(2)]
            self.assertEqual(calls[0].result(), calls[1].result())
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM review_similarity").fetchone()[0], 1)

    def test_old_schema_read_only(self):
        self.store.db.execute("DROP TABLE review_similarity")
        before = self.path.read_bytes()
        with closing(SQLiteJobs(self.path, readonly=True)) as old:
            with self.assertRaises(JobError) as error:
                similarity(old, self.rid)
            self.assertEqual(error.exception.code, "similarity_not_found")
        self.assertEqual(self.path.read_bytes(), before)
