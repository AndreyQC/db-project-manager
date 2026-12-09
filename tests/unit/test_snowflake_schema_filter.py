"""Unit tests for the Snowflake schema filter (task 20261209_001).

The filter comes from ``options.schemas`` set per run by
``ReverseEngineerService``: names and ``*`` / ``?`` masks, case-insensitive.
An exact name that matches nothing is an error (a typo must not silently
shrink the codebase); an empty mask is only a warning.
"""

from __future__ import annotations

from db_project_manager.infrastructure.database.snowflake.schema_filter import (
    parse_schema_filter,
    select_schemas,
)


def test_parse_none_and_empty() -> None:
    assert parse_schema_filter(None) is None
    assert parse_schema_filter("") is None
    assert parse_schema_filter("  ,  ;  ") is None


def test_parse_string_separators() -> None:
    assert parse_schema_filter("A, B; C\nD") == ("A", "B", "C", "D")


def test_parse_list() -> None:
    assert parse_schema_filter([" A ", "B"]) == ("A", "B")


def test_parse_single_other_value() -> None:
    assert parse_schema_filter(42) == ("42",)


def test_select_exact_case_insensitive() -> None:
    selection = select_schemas(["CORE", "OTHER"], ["core"])
    assert selection.selected == ("CORE",)
    assert selection.missing_exact == ()
    assert selection.empty_masks == ()


def test_select_masks() -> None:
    selection = select_schemas(["CIS_DSP", "CIS_RAW", "DWH"], ["cis_*", "D?H"])
    assert selection.selected == ("CIS_DSP", "CIS_RAW", "DWH")


def test_select_preserves_server_order() -> None:
    selection = select_schemas(["B", "A"], ["a", "b"])
    assert selection.selected == ("B", "A")


def test_select_missing_exact_and_empty_mask() -> None:
    selection = select_schemas(["CORE"], ["NOPE", "ZZZ*"])
    assert selection.selected == ()
    assert selection.missing_exact == ("NOPE",)
    assert selection.empty_masks == ("ZZZ*",)


def test_select_duplicate_patterns_do_not_duplicate_names() -> None:
    selection = select_schemas(["CORE"], ["CORE", "core", "COR*"])
    assert selection.selected == ("CORE",)
