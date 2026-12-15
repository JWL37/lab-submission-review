import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.sources import JSONLSource, MemorySource, import_source

from tests.fixtures import FIRST, SECOND


class SourceTests(unittest.TestCase):
    def test_source_contract(self):
        rows = [FIRST, FIRST, None, SECOND, FIRST | {"code": "changed"}]
        data = "\n".join(map(json.dumps, rows))
        for source in (JSONLSource(Path("sample.jsonl")), MemorySource(rows)):
            with self.subTest(source=type(source).__name__):
                with patch.object(Path, "open", return_value=io.StringIO(data)):
                    repo = MemoryRepository()
                    summary = import_source(source, SubmissionService(repo))
                    self.assertEqual(summary.accepted, ["sub-001", "sub-002"])
                    self.assertEqual(summary.duplicate, ["sub-001"])
                    self.assertEqual([(e["line_no"], e["code"]) for e in summary.errors],
                                     [(3, "schema_error"), (5, "conflict")])
                    self.assertEqual(repo.get("sub-001").code, FIRST["code"])
                    self.assertEqual(repo.get("sub-002").text, SECOND["text"])

    def test_memory_source_isolated_between_reads(self):
        source = MemorySource([FIRST])
        with source.open() as records:
            next(records).raw["ai_declaration"]["used"] = True
        with source.open() as records:
            self.assertFalse(next(records).raw["ai_declaration"]["used"])

    def test_file_lifetime(self):
        for mode in ("full", "break", "error"):
            with self.subTest(mode=mode):
                stream = io.StringIO("{}\n{}\n")
                with patch.object(Path, "open", return_value=stream):
                    try:
                        with JSONLSource(Path("input.jsonl")).open() as records:
                            for record in records:
                                self.assertFalse(stream.closed)
                                if mode == "break":
                                    break
                                if mode == "error":
                                    raise RuntimeError("interrupted")
                    except RuntimeError as error:
                        self.assertEqual(mode, "error")
                        self.assertEqual(str(error), "interrupted")
                    self.assertTrue(stream.closed)
