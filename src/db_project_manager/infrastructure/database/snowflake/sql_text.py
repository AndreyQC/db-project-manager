"""SQL text helpers for the Snowflake adapter (task 20261209_001).

``SHOW VIEWS`` / ``SHOW MATERIALIZED VIEWS`` return the whole
``CREATE ... VIEW name (columns) AS <query>`` statement in ``text``, while the
shared templates add their own ``CREATE ... AS`` wrapper — the adapter needs
the bare query. ``SHOW``'s ``arguments`` column packs the return type into the
routine signature (``NAME(TYPE, ...) RETURN TYPE``). Both are extracted with
one small scanner that knows parentheses, string literals, quoted identifiers,
``--`` and nested ``/* */`` comments and ``$$`` dollar quotes; a regex breaks
on the first nested parenthesis or quoted comma.
"""

from __future__ import annotations

from collections.abc import Iterator

_WORD_EXTRA = "_$"


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch in _WORD_EXTRA


def _skip_quoted(s: str, i: int, quote: str) -> int:
    """Index after a quoted run starting at ``s[i]``; the quote is escaped by doubling."""
    j = i + 1
    n = len(s)
    while j < n:
        if s[j] == quote:
            if s[j + 1 : j + 2] == quote:
                j += 2
                continue
            return j + 1
        j += 1
    return n


def _skip_block_comment(s: str, i: int) -> int:
    """Index after a ``/* ... */`` comment starting at ``s[i]``; comments nest."""
    depth = 1
    j = i + 2
    n = len(s)
    while j < n and depth:
        if s.startswith("/*", j):
            depth += 1
            j += 2
        elif s.startswith("*/", j):
            depth -= 1
            j += 2
        else:
            j += 1
    return n if depth else j


def _code_chars(s: str) -> Iterator[tuple[int, str, int]]:
    """Yield ``(index, char, level)`` for every character that is SQL code.

    Level is the number of unclosed parentheses *before* the character, so an
    opening parenthesis and its closing partner bracket ``level + 1``.
    """
    i, n, level = 0, len(s), 0
    while i < n:
        ch = s[i]
        if ch in "'\"":
            i = _skip_quoted(s, i, ch)
            continue
        if s.startswith("--", i):
            j = s.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if s.startswith("/*", i):
            i = _skip_block_comment(s, i)
            continue
        if s.startswith("$$", i):
            j = s.find("$$", i + 2)
            i = n if j < 0 else j + 2
            continue
        yield i, ch, level
        if ch == "(":
            level += 1
        elif ch == ")":
            level = max(level - 1, 0)
        i += 1


def _first_word(s: str) -> str:
    """First code word, uppercased; ``""`` when the text starts with a non-word character."""
    for i, ch, _level in _code_chars(s):
        if not _is_word_char(ch):
            return ""
        j = i
        while j < len(s) and _is_word_char(s[j]):
            j += 1
        return s[i:j].upper()
    return ""


def _find_keyword(s: str, keyword: str) -> int:
    """Index of the first ``keyword`` word at top level, or -1."""
    previous_was_word = False
    end = len(keyword)
    for i, ch, level in _code_chars(s):
        word_char = _is_word_char(ch)
        if (
            level == 0
            and word_char
            and not previous_was_word
            and s[i : i + end].upper() == keyword
            and not (i + end < len(s) and _is_word_char(s[i + end]))
        ):
            return i
        previous_was_word = word_char
    return -1


def _strip_semicolon(text: str) -> str:
    stripped = text.strip()
    while stripped.endswith(";"):
        stripped = stripped[:-1].rstrip()
    return stripped


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('""', '"')
    return token


def _declared_columns(header: str) -> tuple[str, ...] | None:
    """Column names of the ``(col, col ...)`` list that follows the view name.

    ``None`` when the statement has no such list. Other header clauses
    (``CLUSTER BY (...)``, ``COMMENT = '...'``) come after a keyword and are
    not mistaken for the list.
    """
    view_pos = _find_keyword(header, "VIEW")
    if view_pos < 0:
        return None
    p = view_pos + 4
    n = len(header)
    while p < n and header[p].isspace():
        p += 1
    # Qualified name: word characters, ``.`` and quoted parts.
    while p < n:
        ch = header[p]
        if ch == '"':
            p = _skip_quoted(header, p, '"')
        elif _is_word_char(ch) or ch == ".":
            p += 1
        else:
            break
    while p < n and header[p].isspace():
        p += 1
    if p >= n or header[p] != "(":
        return None
    body = header[p:]
    items: list[str] = []
    start = 1
    for i, ch, level in _code_chars(body):
        if level == 1 and ch == ",":
            items.append(body[start:i])
            start = i + 1
        elif level == 1 and ch == ")":
            items.append(body[start:i])
            break
    names = []
    for item in items:
        item = item.strip()
        if not item:
            continue
        if item[0] == '"':
            names.append(_unquote(item[: _skip_quoted(item, 0, '"')]))
        else:
            j = 0
            while j < len(item) and _is_word_char(item[j]):
                j += 1
            # Unquoted identifiers fold to upper case in Snowflake — that is
            # what INFORMATION_SCHEMA reports back (live finding 2026-12-09:
            # ``partition_date`` in the view header vs PARTITION_DATE).
            names.append(item[:j].upper())
    return tuple(names)


def extract_view_query(text: str) -> tuple[str, tuple[str, ...] | None]:
    """Query and declared column names of a view / materialized view from its ``text``.

    Returns ``(query, columns)``; ``columns`` is ``None`` when the statement
    has no explicit column list. Raises :class:`ValueError` when the text is
    not a ``CREATE ... VIEW ... AS <query>`` statement — the caller turns that
    into an error naming the object instead of rendering a double CREATE.
    A bare query (``SELECT ...``) passes through unchanged.

    Args:
        text: ``SHOW VIEWS`` / ``SHOW MATERIALIZED VIEWS`` ``text`` column.
    """
    s = (text or "").strip()
    if not s:
        raise ValueError("пустой текст")
    first = _first_word(s)
    if first != "CREATE":
        if first in ("", "SELECT", "WITH", "VALUES"):
            return _strip_semicolon(s), None
        raise ValueError(f"неожиданное начало текста: {first!r}")
    as_pos = _find_keyword(s, "AS")
    if as_pos < 0:
        raise ValueError("нет AS верхнего уровня")
    query = _strip_semicolon(s[as_pos + 2 :])
    if not query:
        raise ValueError("пустой запрос после AS")
    return query, _declared_columns(s[:as_pos])


def parse_routine_signature(arguments: str) -> str:
    """Argument-type list of a routine from SHOW's ``arguments`` column.

    The column is ``NAME(TYPE, ...) [RETURN TYPE]``; only the text inside the
    signature's parentheses is kept — read to the bracket that closes it even
    when an argument type has parentheses of its own or the return type
    follows (``... RETURN TABLE(VARCHAR)``). Empty string without a signature.

    Args:
        arguments: ``SHOW USER FUNCTIONS`` / ``SHOW PROCEDURES`` ``arguments`` column.
    """
    s = (arguments or "").strip()
    open_pos = -1
    for i, ch, level in _code_chars(s):
        if ch == "(" and level == 0:
            open_pos = i
            break
    if open_pos < 0:
        return ""
    for i, ch, level in _code_chars(s[open_pos:]):
        if ch == ")" and level == 1:
            return s[open_pos + 1 : open_pos + i].strip()
    return s[open_pos + 1 :].strip()
