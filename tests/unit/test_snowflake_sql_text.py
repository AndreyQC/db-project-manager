"""Unit tests for the Snowflake SQL text helpers (task 20261209_001).

``extract_view_query`` turns SHOW's whole ``CREATE ... VIEW ... AS <query>``
text into the bare query (the shared template adds its own CREATE — LESSONS
§58); ``parse_routine_signature`` reads the argument list out of
``NAME(TYPE, ...) RETURN TYPE`` without swallowing the return type.
"""

from __future__ import annotations

import pytest

from db_project_manager.infrastructure.database.snowflake.sql_text import (
    extract_view_query,
    parse_routine_signature,
)


# --- extract_view_query ---------------------------------------------------


def test_bare_select_passes_through() -> None:
    query, columns = extract_view_query("select id from orders;")
    assert query == "select id from orders"
    assert columns is None


def test_create_view_with_column_comments() -> None:
    text = """create or replace view CORE.V_ORDERS (
\t"ID" COMMENT 'идентификатор',
\tNAME COMMENT 'имя'
) as select id, name from orders;"""
    query, columns = extract_view_query(text)
    assert query == "select id, name from orders"
    assert columns == ("ID", "NAME")


def test_as_inside_quoted_text_is_not_the_separator() -> None:
    text = 'create or replace view v ("A" COMMENT \'as alias\') as select 1 as "A"'
    query, columns = extract_view_query(text)
    assert query == 'select 1 as "A"'
    assert columns == ("A",)


def test_unquoted_column_names_fold_to_upper_case() -> None:
    """Snowflake folds unquoted identifiers; INFORMATION_SCHEMA reports them upper."""
    text = 'create view v (id, partition_date, "MixedCase") as select 1, 2, 3'
    _query, columns = extract_view_query(text)
    assert columns == ("ID", "PARTITION_DATE", "MixedCase")


def test_header_clauses_do_not_look_like_a_column_list() -> None:
    text = (
        "create materialized view mv cluster by (d) comment = 'daily' "
        "as select d, count(*) from t group by d"
    )
    query, columns = extract_view_query(text)
    assert query == "select d, count(*) from t group by d"
    assert columns is None


def test_parentheses_and_quotes_in_query_survive() -> None:
    text = 'create view v as select coalesce(a, 0) as "x)as(" from t where s = \'a as b\''
    query, _columns = extract_view_query(text)
    assert query == 'select coalesce(a, 0) as "x)as(" from t where s = \'a as b\''


def test_as_in_comment_is_not_the_separator() -> None:
    """The query after the real AS is kept verbatim, comments included."""
    text = "create view v as /* as */ select 1"
    query, _columns = extract_view_query(text)
    assert query == "/* as */ select 1"


def test_line_comment_hiding_as() -> None:
    text = "create view v -- as in a comment\nas select 1"
    query, _columns = extract_view_query(text)
    assert query == "select 1"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "create view v select 1",
        "drop view v",
    ],
)
def test_unusable_text_raises(text: str) -> None:
    with pytest.raises(ValueError):
        extract_view_query(text)


def test_create_view_without_query_raises() -> None:
    with pytest.raises(ValueError, match="пустой запрос"):
        extract_view_query("create view v as")


# --- parse_routine_signature ---------------------------------------------


def test_signature_plain() -> None:
    assert parse_routine_signature("FN_ADD(NUMBER, NUMBER) RETURN NUMBER") == "NUMBER, NUMBER"


def test_signature_procedure_without_return() -> None:
    assert parse_routine_signature("SP_RUN(NUMBER)") == "NUMBER"


def test_signature_return_type_with_parentheses() -> None:
    # The greedy ``(.*)\)`` of the old regex swallowed " RETURN VARCHAR(10)".
    assert parse_routine_signature("FN(VARCHAR) RETURN VARCHAR(10)") == "VARCHAR"


def test_signature_return_table() -> None:
    assert parse_routine_signature("FN(NUMBER) RETURN TABLE(VARCHAR)") == "NUMBER"


def test_signature_argument_with_type_parameters() -> None:
    assert parse_routine_signature("FN(NUMBER(38,0), VARCHAR(100)) RETURN NUMBER") == (
        "NUMBER(38,0), VARCHAR(100)"
    )


def test_signature_plain_and_return() -> None:
    assert parse_routine_signature("FN(VARCHAR) RETURN VARCHAR") == "VARCHAR"


def test_signature_absent() -> None:
    assert parse_routine_signature("") == ""
    assert parse_routine_signature("NO_PARENS") == ""
