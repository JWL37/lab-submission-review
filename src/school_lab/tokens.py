"""Первая позиция каждой уникальной тройки в исходном коде."""

from collections import deque
from io import StringIO
import tokenize

type Span = tuple[int, int]
type Token = tuple[int, str]
type Gram = tuple[Token, Token, Token]

IGNORED = {
    tokenize.COMMENT, tokenize.ENCODING, tokenize.INDENT, tokenize.DEDENT,
    tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER,
}


def token_grams(code: str, excluded: tuple[Span, ...]) -> dict[Gram, Span]:
    positions = {}
    window = deque(maxlen=3)
    blocks = iter(excluded)
    block = next(blocks, None)
    try:
        for token in tokenize.generate_tokens(StringIO(code, newline=None).readline):
            if token.type in IGNORED:
                continue
            if token.type == tokenize.ERRORTOKEN:
                raise ValueError(f"Недопустимый токен в строке {token.start[0]}")
            window.append(((token.type, token.string), token.start[0]))
            if len(window) < 3:
                continue
            start, end = window[0][1], token.end[0]
            while block and block[1] < start:
                block = next(blocks, None)
            if block and block[0] <= end:
                continue
            key = (window[0][0], window[1][0], window[2][0])
            positions.setdefault(key, (start, end))
    except (tokenize.TokenError, SyntaxError) as error:
        raise ValueError(f"Ошибка токенизации: {error}") from error
    return positions
