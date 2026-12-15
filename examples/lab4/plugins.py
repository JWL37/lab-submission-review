"""Доверенные учебные проверки. Состояние сценария не зависит от порядка потоков."""

from school_lab.analysis import LengthAnalyzer
from school_lab.runner import Plugin
from school_lab.retry import DependencyUnavailable, InvalidCode
from school_lab.structure import ast_grams


class FlakyAnalyzer(LengthAnalyzer):
    analyzer_id = "flaky"

    def __init__(self, position: int = 1):
        self.position = position

    def analyze(self, submission, context):
        if self.position <= 2:
            raise DependencyUnavailable("Учебный секрет EXCEPTION_SECRET")
        return super().analyze(submission, context)


class OfflineAnalyzer(LengthAnalyzer):
    analyzer_id = "offline"

    def analyze(self, submission, context):
        raise DependencyUnavailable("Учебная зависимость недоступна")


class SyntaxAnalyzer(LengthAnalyzer):
    analyzer_id = "syntax"

    def analyze(self, submission, context):
        try:
            ast_grams(submission.code, ())
        except ValueError as exc:
            raise InvalidCode("Код не подходит для анализа AST") from exc
        return super().analyze(submission, context)


PLUGINS = {
    "flaky": Plugin(FlakyAnalyzer.analyzer_version, FlakyAnalyzer),
    "offline": Plugin(OfflineAnalyzer.analyzer_version, lambda position: OfflineAnalyzer()),
    "syntax": Plugin(SyntaxAnalyzer.analyzer_version, lambda position: SyntaxAnalyzer()),
}
