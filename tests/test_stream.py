from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from school_lab.features import feature_stream
from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.sources import ImportSummary, JSONLSource, import_source
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST, SECOND


def describe(item, digest):
    return item.code, digest


class StreamTests(unittest.TestCase):
    def test_lazy_and_closed(self):
        first_line = json.dumps(FIRST) + "\n"
        stream = StringIO(first_line + json.dumps(SECOND))
        with patch.object(Path, "open", return_value=stream):
            with feature_stream(JSONLSource(Path("test")), describe, ImportSummary()) as items:
                self.assertEqual(stream.tell(), 0)
                self.assertEqual(next(items), (FIRST["code"], parse_submission(FIRST).content_hash))
                self.assertEqual(stream.tell(), len(first_line))
        self.assertTrue(stream.closed)

    def test_partial_success_matches_import(self):
        source = JSONLSource(EXAMPLES / "invalid_submissions.jsonl")
        summary = ImportSummary()
        with feature_stream(source, describe, summary) as items:
            self.assertEqual(list(items), [
                (row["code"], parse_submission(row).content_hash) for row in (FIRST, SECOND)
            ])
        self.assertEqual(summary, import_source(source, SubmissionService(MemoryRepository())))
