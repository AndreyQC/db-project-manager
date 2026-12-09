"""Schema filter of the Snowflake reverse-engineering surface (task 20261209_001).

The filter arrives as ``options.schemas`` (set per run by
``ReverseEngineerService``): schema names and/or ``*`` / ``?`` masks,
case-insensitive. Without it every schema of the database is read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase

_SPLIT_RE = re.compile(r"[,;\n]")
_WILDCARDS = "*?["


def parse_schema_filter(raw: object) -> tuple[str, ...] | None:
    """Patterns from an ``options.schemas`` value; ``None`` means no filter.

    Accepts a comma / semicolon / newline separated string or a list.

    Args:
        raw: Value of ``ConnectionConfig.options["schemas"]``.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        items: list[object] = _SPLIT_RE.split(raw)
    elif isinstance(raw, list | tuple | set | frozenset):
        items = list(raw)
    else:
        items = [raw]
    patterns = tuple(str(item).strip() for item in items if str(item).strip())
    return patterns or None


@dataclass(frozen=True)
class SchemaSelection:
    """Outcome of applying a filter to the schema names of one database."""

    #: Matched names in server order.
    selected: tuple[str, ...]
    #: Patterns without wildcards that matched no schema — a typo, an error.
    missing_exact: tuple[str, ...]
    #: Wildcard patterns that matched nothing — a warning only.
    empty_masks: tuple[str, ...]


def select_schemas(names: Iterable[str], patterns: Sequence[str]) -> SchemaSelection:
    """Match schema names against filter patterns, case-insensitively.

    Args:
        names: Schema names as returned by ``SHOW SCHEMAS``.
        patterns: Parsed filter (see :func:`parse_schema_filter`).
    """
    name_list = list(names)
    upper_names = [name.upper() for name in name_list]
    upper_patterns = [pattern.upper() for pattern in patterns]
    selected = tuple(
        name
        for name, upper_name in zip(name_list, upper_names)
        if any(fnmatchcase(upper_name, upper_pattern) for upper_pattern in upper_patterns)
    )
    missing_exact: list[str] = []
    empty_masks: list[str] = []
    for pattern, upper_pattern in zip(patterns, upper_patterns):
        if not any(fnmatchcase(upper_name, upper_pattern) for upper_name in upper_names):
            (empty_masks if any(ch in pattern for ch in _WILDCARDS) else missing_exact).append(pattern)
    return SchemaSelection(selected, tuple(missing_exact), tuple(empty_masks))
