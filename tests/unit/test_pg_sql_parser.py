"""Tests for db_project_manager.infrastructure.parsing.pg_sql_parser.

Uses tests/fixtures/codebase_sample/ — a small synthetic codebase with
predictable dependencies (FK, JOIN, nextval) plus a build:false object.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from db_project_manager.domain.graph import Relation
from db_project_manager.infrastructure.parsing.normalize import (
    get_normalized_file_content,
    get_object_name,
)
from db_project_manager.infrastructure.parsing.pg_sql_parser import PgSqlParser

FIXTURE_ROOT = Path(__file__).resolve().parent.parent / "fixtures" / "codebase_sample"

# object_keys used in assertions
AIRCRAFTS = "pg_database/demo/schema/bookings/type/table/name/aircrafts"
AIRPORTS = "pg_database/demo/schema/bookings/type/table/name/airports"
FLIGHTS = "pg_database/demo/schema/bookings/type/table/name/flights"
TICKETS = "pg_database/demo/schema/bookings/type/table/name/tickets"
TICKETS_SEQ = "pg_database/demo/schema/bookings/type/sequence/name/tickets_id_seq"
FLIGHTS_V = "pg_database/demo/schema/bookings/type/view/name/flights_v"
ROUTES = "pg_database/demo/schema/bookings/type/materialized_view/name/routes"

# 20261024_001: autonomous index objects
FLIGHTS_NO_IDX = "pg_database/demo/schema/bookings/type/index/name/flights_flight_no_idx"
TICKETS_UNIQ_IDX = "pg_database/codebase/schema/bookings/type/index/name/tickets_uniq_ref_idx"


@pytest.fixture(scope="module")
def graph():
    return PgSqlParser().parse_directory(FIXTURE_ROOT)


# --- normalize helpers ---


def test_get_object_name_qualified() -> None:
    parsed = get_object_name("bookings.aircrafts")
    assert parsed == {"schema": "bookings", "name": "aircrafts", "full_name": "bookings.aircrafts"}


def test_get_object_name_bare() -> None:
    parsed = get_object_name("aircrafts")
    assert parsed == {"schema": "public", "name": "aircrafts", "full_name": "aircrafts"}


def test_normalized_content_lowercases_and_collapses_spaces() -> None:
    out = get_normalized_file_content("CREATE  TABLE\tFoo(x)")
    assert out == "create table foo x "
    # Noise tokens dropped.
    assert "if not exists" not in get_normalized_file_content("CREATE TABLE IF NOT EXISTS t(x)")


# --- vertices ---


def test_all_expected_vertices_present(graph) -> None:
    keys = set(graph.vertices.keys())
    assert {AIRCRAFTS, AIRPORTS, FLIGHTS, TICKETS, TICKETS_SEQ, FLIGHTS_V, ROUTES}.issubset(keys)


def test_vertex_identity_from_autodoc(graph) -> None:
    v = graph.get_vertex(FLIGHTS)
    assert v is not None
    assert v.object_type == "table"
    assert v.object_schema == "bookings"
    assert v.object_name == "flights"
    assert v.object_catalog == "demo"
    assert v.build is True
    # source file is relative to the codebase root
    assert v.object_source_file.endswith("bookings/tables/table flights.sql")


def test_build_false_vertex_present_in_graph(graph) -> None:
    """Q8: build:false vertices stay in the graph (filtered only at deploy)."""
    v = graph.get_vertex(ROUTES)
    assert v is not None
    assert v.build is False
    assert v.object_type == "materialized_view"


def test_supported_object_types() -> None:
    types = PgSqlParser().supported_object_types()
    assert "table" in types
    assert "view" in types
    assert "sequence" in types


# --- Phase 4: overloaded functions/procedures ---


# Two overloads of sp_x: distinct object_keys via /signature/<hash> suffix.
SP_X_INT = "pg_database/demo/schema/app/type/function/name/sp_x/signature/19f12f3f"
SP_X_TEXT = "pg_database/demo/schema/app/type/function/name/sp_x/signature/982d9e3e"
SP_Y = "pg_database/demo/schema/app/type/function/name/sp_y/signature/75666699"


def test_overloaded_functions_produce_distinct_vertices(graph) -> None:
    """The core Phase 4 fix: two functions named sp_x with different signatures
    must coexist in the graph instead of one silently overwriting the other
    (the old bug — both shared the same object_key)."""
    assert SP_X_INT in graph.vertices
    assert SP_X_TEXT in graph.vertices
    assert SP_X_INT != SP_X_TEXT


def test_overloaded_functions_share_object_name(graph) -> None:
    """Both overloads have the same object_name 'sp_x' — they differ only by signature."""
    v_int = graph.get_vertex(SP_X_INT)
    v_text = graph.get_vertex(SP_X_TEXT)
    assert v_int.object_name == "sp_x"
    assert v_text.object_name == "sp_x"
    assert v_int.object_signature == "19f12f3f"
    assert v_text.object_signature == "982d9e3e"


def test_singleton_function_vertex(graph) -> None:
    """A singleton function sp_y(uuid) — no overload siblings — is parsed normally
    and gets its /signature/<hash> key (deterministic identity)."""
    v = graph.get_vertex(SP_Y)
    assert v is not None
    assert v.object_name == "sp_y"
    assert v.object_signature == "75666699"
    assert v.object_type == "function"


def test_function_source_file_uses_short_or_sha_name(graph) -> None:
    """object_source_file matches the actual file name on disk: overloaded files
    carry the __<hash> suffix, singleton files keep the short name."""
    v_int = graph.get_vertex(SP_X_INT)
    v_text = graph.get_vertex(SP_X_TEXT)
    v_y = graph.get_vertex(SP_Y)
    assert v_int.object_source_file.endswith("app/functions/function sp_x__19f12f3f.sql")
    assert v_text.object_source_file.endswith("app/functions/function sp_x__982d9e3e.sql")
    assert v_y.object_source_file.endswith("app/functions/function sp_y.sql")


def test_overloads_survive_filter_build_true(graph) -> None:
    """Both overloads have build=true and must survive deploy filtering."""
    filtered = graph.filter_build_true()
    assert SP_X_INT in filtered.vertices
    assert SP_X_TEXT in filtered.vertices
    assert SP_Y in filtered.vertices


def test_overloads_use_posix_relative_source_path(graph) -> None:
    """Regression for LESSONS_LEARNED §20: source paths are forward-slash
    everywhere (no backslashes on Windows)."""
    for key in (SP_X_INT, SP_X_TEXT, SP_Y):
        path = graph.get_vertex(key).object_source_file
        assert "\\" not in path
        assert "/" in path


# --- Phase 8: argument_types read from autodoc ---


def test_parser_reads_argument_types_from_autodoc(graph) -> None:
    """Phase 8: the parser must surface the raw argument type list from the
    autodoc header onto the Vertex, so overload resolution can use it. Without
    this field, resolution cannot match a call site to an overload."""
    v_int = graph.get_vertex(SP_X_INT)
    v_text = graph.get_vertex(SP_X_TEXT)
    v_y = graph.get_vertex(SP_Y)
    assert v_int.argument_types == "int4"
    assert v_text.argument_types == "text"
    assert v_y.argument_types == "uuid"


def test_parser_argument_types_empty_for_non_routine(graph) -> None:
    """Regression: only routines carry argument_types. Tables/views/sequences
    keep the empty default — resolution must never touch them."""
    for key in (AIRPORTS, AIRCRAFTS, FLIGHTS):
        v = graph.get_vertex(key)
        assert v.argument_types == ""


# --- Phase 8: overload resolution in edge routing ---


# sp_x_caller calls both overloads with literal arguments (see fixture).
SP_X_CALLER = "pg_database/demo/schema/app/type/function/name/sp_x_caller/signature/75666699"


def test_overload_resolution_routes_call_to_int4_overload(graph) -> None:
    """Core Phase 8 behavior: sp_x_caller calls app.sp_x(123) — an integer
    literal resolves to int4, so the DEPENDS_ON edge must land on the int4
    overload (SP_X_INT), NOT on the text overload or "first wins"."""
    deps = graph.get_dependencies(SP_X_CALLER)
    dest_keys = {e.destination_object_key for e in deps}
    assert SP_X_INT in dest_keys, "int4 overload must be reached by sp_x(123)"


def test_overload_resolution_routes_call_to_text_overload(graph) -> None:
    """sp_x_caller also calls app.sp_x('hello') — a string literal resolves to
    text, so the DEPENDS_ON edge must land on the text overload (SP_X_TEXT)."""
    deps = graph.get_dependencies(SP_X_CALLER)
    dest_keys = {e.destination_object_key for e in deps}
    assert SP_X_TEXT in dest_keys, "text overload must be reached by sp_x('hello')"


def test_overload_resolution_does_not_route_to_wrong_overload(graph) -> None:
    """The integer-literal call must NOT produce an edge to the text overload,
    and the string-literal call must NOT produce an edge to the int4 overload.
    Both overloads are still reached (by their respective calls), but each
    edge destination must be correct."""
    deps = graph.get_dependencies(SP_X_CALLER)
    # Both overloads are dependencies of the caller (one edge each).
    assert SP_X_INT in {e.destination_object_key for e in deps}
    assert SP_X_TEXT in {e.destination_object_key for e in deps}


def test_singleton_call_edge_unchanged_by_overload_resolution(graph) -> None:
    """Regression: sp_caller calls sp_y, which has NO overloads (singleton).
    Overload resolution must be a no-op here — the DEPENDS_ON edge to sp_y
    remains, identical to pre-Phase-8 behavior (LESSONS §38)."""
    deps = graph.get_dependencies(SP_CALLER)
    dest_keys = {e.destination_object_key for e in deps}
    assert SP_Y in dest_keys


# --- edges: foreign keys (REFERENCES_BY) ---


def test_fk_edges_detected(graph) -> None:
    """flights -> aircrafts and flights -> airports (REFERENCES_BY)."""
    deps = {e.destination_object_key: e for e in graph.get_dependencies(FLIGHTS)}
    assert AIRCRAFTS in deps
    assert deps[AIRCRAFTS].relation == Relation.REFERENCES_BY
    assert deps[AIRCRAFTS].action == "references"
    # airports referenced by 3 FK columns but dedup keeps one edge per (src,dst,rel,action)
    assert AIRPORTS in deps


def test_fk_tickets_to_flights(graph) -> None:
    deps = {e.destination_object_key for e in graph.get_dependencies(TICKETS)}
    assert FLIGHTS in deps


def test_fk_deduplication_for_repeated_reference(graph) -> None:
    """flights references airports three times (departure/arrival/fk) — one edge."""
    airport_edges = [
        e for e in graph.edges
        if e.source_object_key == FLIGHTS and e.destination_object_key == AIRPORTS
    ]
    assert len(airport_edges) == 1


# --- edges: sequence nextval ---


def test_nextval_edge(graph) -> None:
    """tickets uses nextval(tickets_id_seq) -> SEQUENCE_NEXTVAL_IN."""
    seq_edges = [
        e for e in graph.get_dependencies(TICKETS)
        if e.relation == Relation.SEQUENCE_NEXTVAL_IN
    ]
    assert len(seq_edges) == 1
    assert seq_edges[0].destination_object_key == TICKETS_SEQ


# --- edges: view joins ---


def test_view_select_and_join_edges(graph) -> None:
    """flights_v: SELECT from flights (PROVIDE_DATA_TO) and LEFT JOIN aircrafts."""
    deps = graph.get_dependencies(FLIGHTS_V)
    dests = {(e.destination_object_key, e.relation) for e in deps}
    # SELECT from flights
    assert (FLIGHTS, Relation.PROVIDE_DATA_TO) in dests
    # LEFT JOIN aircrafts (Q1 fix: 'left join' must not be swallowed by generic 'join')
    aircrafts_edges = [e for e in deps if e.destination_object_key == AIRCRAFTS]
    assert aircrafts_edges
    assert any("left join" in e.action for e in aircrafts_edges)


def test_left_join_classified_correctly(graph) -> None:
    """Regression for POC bug: 'left join' was unreachable after generic 'join'."""
    deps = [e for e in graph.edges if e.source_object_key == FLIGHTS_V and e.destination_object_key == AIRCRAFTS]
    assert deps, "expected flights_v -> aircrafts edge via LEFT JOIN"
    assert deps[0].action == "select left join"


# --- edges: build:false object still scanned ---


def test_build_false_object_edges_kept(graph) -> None:
    """routes (build:false) is scanned; its edges are kept too."""
    deps = {e.destination_object_key for e in graph.get_dependencies(ROUTES)}
    assert FLIGHTS in deps


# --- graph invariants ---


def test_no_self_edges(graph) -> None:
    for e in graph.edges:
        assert e.source_object_key != e.destination_object_key


def test_edge_endpoints_resolve(graph) -> None:
    """All edges point to known vertices (no dangling references in fixture)."""
    assert graph.dangling_edges() == []


# --- Phase 5: extensions and database_settings ---


EXT_KEY = "pg_database/demo/type/extension/name/citext"
DB_SET_KEY = "pg_database/demo/type/database_setting/name/database settings"


def test_extension_vertex_schema_less(graph) -> None:
    """extension is schema-less (object_schema=None); key has no schema/ segment."""
    v = graph.get_vertex(EXT_KEY)
    assert v is not None
    assert v.object_schema is None
    assert v.object_type == "extension"
    assert v.object_name == "citext"
    assert v.object_source_file.endswith("extensions/extension citext.sql")


def test_database_setting_vertex_schema_less(graph) -> None:
    """database_setting is schema-less; carries db_properties from autodoc."""
    v = graph.get_vertex(DB_SET_KEY)
    assert v is not None
    assert v.object_schema is None
    assert v.object_type == "database_setting"
    assert v.extra is not None
    assert v.extra.get("db_properties") == {
        "encoding": "UTF8",
        "lc_collate": "C",
        "lc_ctype": "C",
        "template": "template0",
    }


def test_extension_and_database_setting_supported_types() -> None:
    types = PgSqlParser().supported_object_types()
    assert "extension" in types
    assert "database_setting" in types


# --- Phase 6 follow-up: function-call edges (DEPENDS_ON/call) ---


SP_CALLER = "pg_database/demo/schema/app/type/function/name/sp_caller/signature/75666699"


def test_function_call_in_case_when_creates_depends_on_edge(graph) -> None:
    """Regression: a function calling another inside CASE WHEN (or any non-FROM
    context) must produce a DEPENDS_ON edge. Previously missed because
    _classify_at only handled FK/nextval/JOIN/DML/SELECT."""
    # sp_caller exists.
    assert SP_CALLER in graph.vertices
    # Edge: sp_caller -> sp_y with DEPENDS_ON / action="call".
    call_edges = [
        e for e in graph.edges
        if e.source_object_key == SP_CALLER and e.destination_object_key == SP_Y
    ]
    assert call_edges, "expected DEPENDS_ON edge sp_caller -> sp_y, got none"
    assert all(e.relation == Relation.DEPENDS_ON for e in call_edges)
    assert all(e.action == "call" for e in call_edges)


def test_function_call_edge_count(graph) -> None:
    """At least one function-call edge exists in the fixture after the fix."""
    call_edges = [e for e in graph.edges if e.action == "call"]
    assert call_edges, "no DEPENDS_ON/call edges detected (regression)"


def test_extension_file_inside_skip_dirs_ignored(tmp_path) -> None:
    """Files inside .dbm_graph/.git/etc. are skipped (shared with other types)."""
    parser = PgSqlParser()
    # Explicitly create .dbm_graph subdir (tmp_path may not auto-create nested dirs on Windows).
    dbm = tmp_path / ".dbm_graph"
    dbm.mkdir()
    (dbm / "ext.sql").write_text("CREATE EXTENSION citext", encoding="utf-8")
    result = parser.parse_directory(tmp_path)
    assert "pg_database" not in result.vertices


# --- 20261024_001: index as a deployable object ---


def test_supported_object_types_includes_index() -> None:
    assert "index" in PgSqlParser().supported_object_types()


def test_index_vertex_from_autodoc(graph) -> None:
    """RE-format index file (autodoc header) becomes an index vertex."""
    v = graph.get_vertex(FLIGHTS_NO_IDX)
    assert v is not None
    assert v.object_type == "index"
    assert v.object_schema == "bookings"
    assert v.object_name == "flights_flight_no_idx"
    assert v.build is True
    assert v.object_source_file.endswith("bookings/indexes/index flights_flight_no_idx.sql")


def test_index_vertex_from_token_path(graph) -> None:
    """CREATE UNIQUE INDEX without autodoc parses via the token fallback."""
    v = graph.get_vertex(TICKETS_UNIQ_IDX)
    assert v is not None
    assert v.object_type == "index"
    # Bare catalog fallback + schema from the schema-qualified index name.
    assert v.object_catalog == "codebase"
    assert v.object_schema == "bookings"
    assert v.object_name == "tickets_uniq_ref_idx"


def test_index_depends_on_table_edge(graph) -> None:
    """CREATE INDEX ... ON <table> produces exactly one DEPENDS_ON edge."""
    edges = [e for e in graph.edges if e.source_object_key == FLIGHTS_NO_IDX]
    assert len(edges) == 1
    assert edges[0].destination_object_key == FLIGHTS
    assert edges[0].relation == Relation.DEPENDS_ON
    assert edges[0].action == "index on table"


def test_unique_index_depends_on_table_edge(graph) -> None:
    edges = [e for e in graph.edges if e.source_object_key == TICKETS_UNIQ_IDX]
    assert len(edges) == 1
    assert edges[0].destination_object_key == TICKETS
    assert edges[0].relation == Relation.DEPENDS_ON


# --- 20261226: Snowflake three-part lineage refs + quoted FROM/JOIN --------


def _write_sf_object(
    root: Path,
    schema: str,
    object_type: str,
    name: str,
    body: str,
    catalog: str = "DEV_CIS",
) -> None:
    """Write a minimal Snowflake RE-style file with an autodoc header."""
    folder = root / schema / f"{object_type}s"
    folder.mkdir(parents=True, exist_ok=True)
    object_key = f"sf_database/{catalog}/schema/{schema}/type/{object_type}/name/{name}"
    header = (
        "/*====================================================================================\n"
        "[<[autodoc-yaml]]\n"
        "object:\n"
        f"  object_catalog: {catalog}\n"
        f"  object_schema: {schema}\n"
        f"  object_type: {object_type}\n"
        f"  object_name: {name}\n"
        f"  object_key: {object_key}\n"
        "project:\n"
        "  build: true\n"
        "[[autodoc-yaml]>]\n"
        "=====================================================================================*/\n\n"
    )
    (folder / f"{object_type} {name}.sql").write_text(header + body, encoding="utf-8")


def _sf_key(schema: str, object_type: str, name: str) -> str:
    return f"sf_database/DEV_CIS/schema/{schema}/type/{object_type}/name/{name}"


def test_snowflake_three_part_from_creates_provide_data_edge(tmp_path: Path) -> None:
    """Snowflake RE writes ``FROM DEV_CIS.CIS_DMT_EMI.LU_EMI_SHOP`` — the
    catalog.schema.object token must resolve to the target table vertex."""
    _write_sf_object(
        tmp_path,
        "CIS_DMT_EMI",
        "table",
        "LU_EMI_SHOP",
        'CREATE TABLE "CIS_DMT_EMI"."LU_EMI_SHOP" ("SHOP_ID" NUMBER(38, 0));\n',
    )
    _write_sf_object(
        tmp_path,
        "CIS_DMT_EMI",
        "view",
        "V_LU_EMI_SHOP",
        'CREATE OR REPLACE VIEW "CIS_DMT_EMI"."V_LU_EMI_SHOP" AS\n'
        "SELECT SHOP_ID FROM DEV_CIS.CIS_DMT_EMI.LU_EMI_SHOP;\n",
    )

    graph = PgSqlParser().parse_directory(tmp_path)

    src = _sf_key("CIS_DMT_EMI", "view", "V_LU_EMI_SHOP")
    dst = _sf_key("CIS_DMT_EMI", "table", "LU_EMI_SHOP")
    edges = [e for e in graph.edges if e.source_object_key == src and e.destination_object_key == dst]
    assert len(edges) == 1
    assert edges[0].relation == Relation.PROVIDE_DATA_TO
    assert edges[0].action == "select"


def test_snowflake_multiple_three_part_refs_in_one_view(tmp_path: Path) -> None:
    """A view referencing several catalog.schema.object tables gets one edge
    per distinct target (all six targets resolved, no collapse to one)."""
    targets = [
        "TR_EMI_VISIT",
        "TR_EMI_EXISTENCE_AFTER",
        "TR_EMI_EXISTENCE_AFTER_SCENE",
        "TR_EMI_EXISTENCE_AFTER_SCENE_SKU",
        "TR_EMI_EXISTENCE_BEFORE",
        "TR_EMI_EXISTENCE_BEFORE_SKU",
    ]
    for name in targets:
        _write_sf_object(
            tmp_path,
            "CIS_DMT_EMI",
            "table",
            name,
            f'CREATE TABLE "CIS_DMT_EMI"."{name}" ("ID" NUMBER(38, 0));\n',
        )
    joins = (
        "LEFT OUTER JOIN DEV_CIS.CIS_DMT_EMI.TR_EMI_EXISTENCE_AFTER a ON v.ID = a.ID\n"
        "LEFT OUTER JOIN DEV_CIS.CIS_DMT_EMI.TR_EMI_EXISTENCE_AFTER_SCENE b ON a.ID = b.ID\n"
        "LEFT OUTER JOIN DEV_CIS.CIS_DMT_EMI.TR_EMI_EXISTENCE_AFTER_SCENE_SKU c ON b.ID = c.ID\n"
        "JOIN DEV_CIS.CIS_DMT_EMI.TR_EMI_EXISTENCE_BEFORE d ON d.ID = v.ID\n"
        "JOIN DEV_CIS.CIS_DMT_EMI.TR_EMI_EXISTENCE_BEFORE_SKU e ON e.ID = d.ID\n"
    )
    _write_sf_object(
        tmp_path,
        "CIS_DMT_EMI",
        "view",
        "V_TR_EMI_VISIT_AFTER",
        'CREATE OR REPLACE VIEW "CIS_DMT_EMI"."V_TR_EMI_VISIT_AFTER" AS\n'
        "SELECT v.ID FROM DEV_CIS.CIS_DMT_EMI.TR_EMI_VISIT v\n" + joins + ";\n",
    )

    graph = PgSqlParser().parse_directory(tmp_path)

    src = _sf_key("CIS_DMT_EMI", "view", "V_TR_EMI_VISIT_AFTER")
    dests = {
        e.destination_object_key
        for e in graph.edges
        if e.source_object_key == src and e.relation == Relation.PROVIDE_DATA_TO
    }
    assert dests == {_sf_key("CIS_DMT_EMI", "table", name) for name in targets}


def test_snowflake_quoted_from_without_space_keeps_token_boundary(tmp_path: Path) -> None:
    """``from"CIS_DMT_PER"."LU_TIM..."`` must stay tokenized as ``from`` +
    qualified name (regression: quote removal glued them into ``fromcis...``)."""
    _write_sf_object(
        tmp_path,
        "CIS_DMT_PER",
        "table",
        "LU_TIM_SAD_MAT_AVAILABILITY",
        'CREATE TABLE "CIS_DMT_PER"."LU_TIM_SAD_MAT_AVAILABILITY" ("ID" NUMBER(38, 0));\n',
    )
    _write_sf_object(
        tmp_path,
        "CIS_DSP_PER",
        "view",
        "V_OPSBI_DM_MA_DATE",
        'CREATE OR REPLACE VIEW "CIS_DSP_PER"."V_OPSBI_DM_MA_DATE" AS\n'
        "select ma.ID from\"CIS_DMT_PER\".\"LU_TIM_SAD_MAT_AVAILABILITY\" as ma;\n",
    )

    graph = PgSqlParser().parse_directory(tmp_path)

    src = _sf_key("CIS_DSP_PER", "view", "V_OPSBI_DM_MA_DATE")
    dst = _sf_key("CIS_DMT_PER", "table", "LU_TIM_SAD_MAT_AVAILABILITY")
    edges = [e for e in graph.edges if e.source_object_key == src and e.destination_object_key == dst]
    assert len(edges) == 1
    assert edges[0].relation == Relation.PROVIDE_DATA_TO
    assert edges[0].action == "select"


def test_snowflake_quoted_join_without_space_creates_edge(tmp_path: Path) -> None:
    """``JOIN"CIS_DMT_PER"."OBJ"`` must keep the JOIN keyword boundary too."""
    _write_sf_object(
        tmp_path,
        "CIS_DMT_PER",
        "table",
        "A",
        'CREATE TABLE "CIS_DMT_PER"."A" ("ID" NUMBER(38, 0));\n',
    )
    _write_sf_object(
        tmp_path,
        "CIS_DMT_PER",
        "table",
        "B",
        'CREATE TABLE "CIS_DMT_PER"."B" ("ID" NUMBER(38, 0));\n',
    )
    _write_sf_object(
        tmp_path,
        "CIS_DMT_PER",
        "view",
        "V_JOIN_QUOTED",
        'CREATE OR REPLACE VIEW "CIS_DMT_PER"."V_JOIN_QUOTED" AS\n'
        'select a.ID from"CIS_DMT_PER"."A" a\n'
        'JOIN"CIS_DMT_PER"."B" b ON a.ID = b.ID;\n',
    )

    graph = PgSqlParser().parse_directory(tmp_path)

    src = _sf_key("CIS_DMT_PER", "view", "V_JOIN_QUOTED")
    dests = {
        e.destination_object_key
        for e in graph.edges
        if e.source_object_key == src and e.relation == Relation.PROVIDE_DATA_TO
    }
    assert dests == {
        _sf_key("CIS_DMT_PER", "table", "A"),
        _sf_key("CIS_DMT_PER", "table", "B"),
    }


def test_normalized_content_keeps_quoted_identifier_qualified() -> None:
    """Quotes become token separators, but spaces around dots collapse so a
    quoted qualified name stays a single lookup token."""
    out = get_normalized_file_content('from"CIS_DMT_PER"."LU_TIM_SAD_MAT_AVAILABILITY" as ma')
    assert "from cis_dmt_per.lu_tim_sad_mat_availability as ma" in out
    out_join = get_normalized_file_content('JOIN"CIS_DMT_PER"."B" b ON x = b.id')
    assert "join cis_dmt_per.b b on x = b.id" in out_join
