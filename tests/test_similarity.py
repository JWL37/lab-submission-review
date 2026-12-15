import ast
import unittest

from school_lab.analysis import template_ranges
from school_lab.comparison import jaccard
from school_lab.structure import _normalize, ast_grams
from school_lab.tokens import token_grams


def tokens(code, template=""):
    return token_grams(code, template_ranges(code, template))


class TokenTests(unittest.TestCase):
    def test_exact_and_format(self):
        code = "x = 1\ny = x"
        for other in (code, "# test\n\nx=1   # inline\ny=x\n"):
            self.assertEqual(jaccard(tokens(code).keys(), tokens(other).keys()), (1, 4, 4))

    def test_sets_and_empty(self):
        a = tokens("a a a a b")
        b = tokens("a a a a c")
        self.assertEqual(jaccard(a.keys(), b.keys()), (1 / 3, 1, 3))
        self.assertEqual(jaccard(a.keys(), tokens("x=2").keys())[0], 0)
        self.assertEqual(jaccard(a.keys(), set())[0], 0)
        self.assertEqual(jaccard(set(), set()), (None, 0, 0))

    def test_template_breaks_window(self):
        block = "import os\nimport sys"
        self.assertFalse(tokens(block, block))
        self.assertFalse(tokens("x\n" + block + "\ny\nz", block))
        self.assertFalse(tokens("x\n# template\ny\nz", "# template"))
        self.assertEqual(list(tokens(block + "\n\na=1", block).values()), [(4, 4)])
        self.assertFalse(tokens('x = """a\nb\nc"""', "b"))

    def test_bad_token_drops_partial_results(self):
        with self.assertRaisesRegex(ValueError, "токенизации"):
            tokens("a=1\nx=(")

    def test_never_execute(self):
        self.assertTrue(tokens("raise RuntimeError('не исполнять')"))


def structure(code, template=""):
    return ast_grams(code, template_ranges(code, template))


class StructureTests(unittest.TestCase):
    def test_normalization_and_references(self):
        code = "def solve(x):\n    a = x + 1\n    return a"
        a = structure(code)
        renamed = structure("def solve(y):\n    b = y + 1\n    return b")
        self.assertEqual(jaccard(a, structure(code))[0], 1)
        self.assertEqual(jaccard(a, renamed)[0], 1)
        self.assertLess(jaccard(a, structure(code.replace("return a", "return x")))[0], 1)
        self.assertLess(jaccard(a, structure("print(3)"))[0], 1)
        self.assertNotEqual(structure("sum(x)"), structure("max(x)"))
        self.assertNotEqual(structure("x.sort()"), structure("x.copy()"))

    def test_source_order(self):
        tree = ast.parse("a = (b + c) * d\nb = c = d = 0")
        _normalize(tree)
        self.assertEqual([n.id for n in ast.walk(tree.body[0]) if isinstance(n, ast.Name)],
                         ["@0", "@3", "@1", "@2"])

    def test_template_and_empty(self):
        self.assertFalse(structure("x=1", "x=1"))
        self.assertEqual(structure("import os\nx=1", "import os"), structure("x=1"))
        self.assertEqual(jaccard(structure(""), structure("x=1"))[0], 0)
        with self.assertRaisesRegex(ValueError, "разрезает"):
            structure("x = (\n    1\n)", "    1")
        with self.assertRaisesRegex(ValueError, "SyntaxError"):
            structure("x =", "x =")

    def test_template_inside_literal_is_not_a_comment(self):
        code = 'x = """a\n# shared\nc"""'
        with self.assertRaisesRegex(ValueError, "литерал"):
            structure(code, "# shared")
        self.assertFalse(structure(code, code))

    def test_unsupported(self):
        with self.assertRaisesRegex(ValueError, "FunctionDef"):
            structure("def solve():\n    def inner(): pass")
        self.assertTrue(structure("raise RuntimeError('не исполнять')"))
