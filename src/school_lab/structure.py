"""Структурные признаки учебных функций без исполнения и координат в ключе."""

import ast
from collections.abc import Iterator

from .tokens import Span

type Structure = tuple[str, str, str]
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _exclude(tree: ast.Module, code: str, spans: tuple[Span, ...]) -> None:
    if not spans:
        return
    blocked = {i for start, end in spans for i in range(start, end + 1)}
    removed = set()
    for node in ast.walk(tree):
        for _, children in ast.iter_fields(node):
            if not isinstance(children, list):
                continue
            for child in children.copy():
                if not isinstance(child, ast.stmt):
                    continue
                decorators = getattr(child, "decorator_list", [])
                start = decorators[0].lineno if decorators else child.lineno
                lines = range(start, child.end_lineno + 1)
                if blocked.issuperset(lines):
                    children.remove(child)
                    removed.update(lines)
    if removed == blocked:
        return
    for node in ast.walk(tree):
        # Строка с # внутри литерала остаётся частью значения.
        if isinstance(node, ast.Constant) and node.lineno < node.end_lineno:
            if not blocked.isdisjoint(range(node.lineno, node.end_lineno + 1)):
                raise ValueError(f"Шаблон разрезает литерал в строке {node.lineno}")
    lines = code.splitlines()
    for i in sorted(blocked - removed):
        if lines[i - 1].strip() and not lines[i - 1].lstrip().startswith("#"):
            raise ValueError(f"Шаблон разрезает инструкцию в строке {i}")


def _normalize(tree: ast.Module) -> None:
    # Не смешиваем локальные имена разных функций.
    scopes = [stmt for stmt in tree.body if isinstance(stmt, FUNCTIONS)]
    module = ast.Module(body=[s for s in tree.body if s not in scopes], type_ignores=[])
    for scope in [module, *scopes]:
        names = []
        local = set()
        for node in ast.walk(scope):
            if isinstance(node, (ast.ClassDef, ast.Lambda, ast.Global, ast.Nonlocal,
                                 ast.Match, ast.ExceptHandler, ast.TypeAlias)) or (
                node is not scope and isinstance(node, FUNCTIONS)
            ):
                raise ValueError(f"Не поддерживается нормализация {type(node).__name__}")
            if isinstance(node, ast.arg):
                local.add(node.arg)
                names.append(node)
            elif isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Store):
                    local.add(node.id)
                names.append(node)
        mapping = {}
        for node in sorted(names, key=lambda n: (n.lineno, n.col_offset)):
            field = "arg" if isinstance(node, ast.arg) else "id"
            name = getattr(node, field)
            if name in local:
                setattr(node, field, mapping.setdefault(name, f"@{len(mapping)}"))


def _elements(node: ast.AST) -> Iterator[str]:
    yield type(node).__name__
    for field, value in ast.iter_fields(node):
        yield "." + field
        for child in value if isinstance(value, list) else (value,):
            if isinstance(child, ast.AST):
                yield from _elements(child)
            else:
                yield "=" + repr(child)
    yield ")"


def ast_grams(code: str, excluded: tuple[Span, ...]) -> set[Structure]:
    try:
        tree = ast.parse(code)
        _exclude(tree, code, excluded)
        if not tree.body:
            return set()
        _normalize(tree)
        elements = list(_elements(tree))
        return set(zip(elements, elements[1:], elements[2:]))
    except SyntaxError as error:
        raise ValueError(f"SyntaxError, строка {error.lineno}: {error.msg}") from error
    except RecursionError as error:
        raise ValueError("Слишком глубокое дерево AST") from error
