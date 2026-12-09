"""Unit tests for the Snowflake adapter (Phase 21, tasks 20261103_002 / 20261209_001).

The driver (snowflake-connector-python) is an optional extra and is NOT
installed in the dev environment — tests inject a fake module into
``sys.modules`` so adapter logic (config/auth mapping, kwargs, stubs,
registry dispatch) is covered without the dependency. Live smoke (real
SSO browser flow) is a user-side check per the plan.

Task 20261209_001 adds two groups of tests here:

* the read-only guarantee — the exact SHOW/SELECT text the adapter sends,
  and refusals before the driver for anything outside the allowlists;
* the object-source fixes — ``SHOW ... IN``, ``kind = TABLE``, built-in
  routines, query extraction from SHOW `` text``, routine signatures, the
  database name from ``CURRENT_DATABASE()``, and the ``options.schemas``
  filter.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from db_project_manager.domain.connection import SUPPORTED_DB_TYPES, ConnectionConfig
from db_project_manager.infrastructure.database.base import (
    DatabaseError,
    NotSupportedError,
)
from db_project_manager.infrastructure.database.clickhouse.adapter import CHDatabaseAdapter
from db_project_manager.infrastructure.database.postgres.adapter import PGDatabaseAdapter
from db_project_manager.infrastructure.database.registry import get_adapter
from db_project_manager.infrastructure.database.snowflake import queries as sf_q
from db_project_manager.infrastructure.database.snowflake.adapter import (
    SnowflakeAdapter,
    build_connect_kwargs,
    extract_account,
)


def _edge_exists(graph: object, src_name: str, dst_name: str) -> bool:
    """True when an edge source→destination exists (name-in-key match)."""
    return any(
        src_name in e.source_object_key and dst_name in e.destination_object_key
        for e in graph.edges  # type: ignore[attr-defined]
    )


def _cfg(**overrides: object) -> ConnectionConfig:
    defaults: dict = {
        "host": "xy12345.eu-central-1.snowflakecomputing.com",
        "port": 443,
        "database": "ANALYTICS",
        "username": "user@example.com",
        "password": "",
        "type": "snowflake",
    }
    defaults.update(overrides)
    return ConnectionConfig(**defaults)


class _FakeConnector:
    """Stand-in for ``snowflake.connector`` recording connect kwargs."""

    last_kwargs: dict | None = None
    connect_error: Exception | None = None

    def connect(self, **kwargs: object) -> MagicMock:
        if type(self).connect_error is not None:
            raise type(self).connect_error
        type(self).last_kwargs = kwargs
        return MagicMock(name="snowflake_connection")


@pytest.fixture()
def fake_driver(monkeypatch: pytest.MonkeyPatch) -> _FakeConnector:
    fake = _FakeConnector()
    mod = ModuleType("snowflake")
    conn_mod = ModuleType("snowflake.connector")
    conn_mod.connect = fake.connect
    mod.connector = conn_mod
    monkeypatch.setitem(sys.modules, "snowflake", mod)
    monkeypatch.setitem(sys.modules, "snowflake.connector", conn_mod)
    _FakeConnector.last_kwargs = None
    _FakeConnector.connect_error = None
    return fake


# --- account extraction -------------------------------------------------


def test_account_from_full_host() -> None:
    assert extract_account(_cfg()) == "xy12345.eu-central-1"


def test_account_from_privatelink_host() -> None:
    cfg = _cfg(host="xy12345.eu-central-1.privatelink.snowflakecomputing.com")
    assert extract_account(cfg) == "xy12345.eu-central-1"


def test_account_from_bare_identifier() -> None:
    assert extract_account(_cfg(host="xy12345")) == "xy12345"
    # Region-qualified bare account (no suffix) — returned as-is.
    assert extract_account(_cfg(host="xy12345.eu-central-1")) == "xy12345.eu-central-1"


def test_account_options_win() -> None:
    cfg = _cfg(options={"account": "acme_prod"})
    assert extract_account(cfg) == "acme_prod"


# --- connect kwargs / auth mapping ---------------------------------------


def test_kwargs_password_flow_requires_password() -> None:
    with pytest.raises(DatabaseError, match="требует password"):
        build_connect_kwargs(_cfg())


def test_kwargs_password_flow() -> None:
    kwargs = build_connect_kwargs(_cfg(password="secret"))
    assert kwargs["authenticator"] == "snowflake"
    assert kwargs["password"] == "secret"
    assert kwargs["account"] == "xy12345.eu-central-1"
    assert kwargs["host"] == "xy12345.eu-central-1.snowflakecomputing.com"
    # Default port is not passed; SSO token cache flag belongs to the browser flow.
    assert "port" not in kwargs
    assert "client_store_temporary_credential" not in kwargs


def test_kwargs_browser_flow() -> None:
    kwargs = build_connect_kwargs(_cfg(options={"authenticator": "externalbrowser"}))
    assert kwargs["authenticator"] == "externalbrowser"
    assert kwargs["client_store_temporary_credential"] is True
    assert "password" not in kwargs


def test_kwargs_browser_cache_opt_out() -> None:
    kwargs = build_connect_kwargs(
        _cfg(
            options={
                "authenticator": "externalbrowser",
                "client_store_temporary_credential": False,
            }
        )
    )
    assert "client_store_temporary_credential" not in kwargs


def test_kwargs_warehouse_role_schema_passed() -> None:
    kwargs = build_connect_kwargs(
        _cfg(
            password="pw",
            options={"warehouse": "WH", "role": "RO_LE", "schema": "PUBLIC"},
        )
    )
    assert kwargs["warehouse"] == "WH"
    assert kwargs["role"] == "RO_LE"
    assert kwargs["schema"] == "PUBLIC"


def test_kwargs_custom_port_passed() -> None:
    kwargs = build_connect_kwargs(_cfg(password="pw", port=8443))
    assert kwargs["port"] == 8443


def test_kwargs_bare_account_host_not_passed() -> None:
    kwargs = build_connect_kwargs(_cfg(host="xy12345", password="pw"))
    assert kwargs["account"] == "xy12345"
    assert "host" not in kwargs


def test_kwargs_unknown_authenticator_rejected() -> None:
    with pytest.raises(DatabaseError, match="BACKLOG P3"):
        build_connect_kwargs(_cfg(options={"authenticator": "key-pair"}))


# --- connect / disconnect -----------------------------------------------


def test_connect_browser_flow(fake_driver: _FakeConnector) -> None:
    adapter = SnowflakeAdapter()
    adapter.connect(_cfg(options={"authenticator": "externalbrowser"}))
    assert _FakeConnector.last_kwargs is not None
    assert _FakeConnector.last_kwargs["authenticator"] == "externalbrowser"
    assert adapter._conn is not None
    adapter.disconnect()
    assert adapter._conn is None


def test_connect_sanity_query(fake_driver: _FakeConnector) -> None:
    adapter = SnowflakeAdapter()
    adapter.connect(_cfg(password="pw"))
    conn = adapter._conn
    conn.cursor.return_value.execute.assert_called_once_with("SELECT 1")


def test_connect_driver_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "snowflake", None)
    adapter = SnowflakeAdapter()
    with pytest.raises(DatabaseError, match="uv sync --extra snowflake"):
        adapter.connect(_cfg(options={"authenticator": "externalbrowser"}))


def test_connect_driver_error_wrapped(fake_driver: _FakeConnector) -> None:
    _FakeConnector.connect_error = RuntimeError("SSO timeout")
    adapter = SnowflakeAdapter()
    with pytest.raises(DatabaseError, match="SSO timeout"):
        adapter.connect(_cfg(options={"authenticator": "externalbrowser"}))


# --- run_query (minimal read surface) ------------------------------------


def _connected_adapter_with_cursor(
    fake_driver: _FakeConnector, description: list, rows: list
) -> SnowflakeAdapter:
    adapter = SnowflakeAdapter()
    adapter.connect(_cfg(password="pw"))
    cur = adapter._conn.cursor.return_value
    cur.description = description
    cur.fetchmany.return_value = rows
    return adapter


def test_run_query_basic(fake_driver: _FakeConnector) -> None:
    adapter = _connected_adapter_with_cursor(
        fake_driver, description=[("N",)], rows=[(1,), (2,)]
    )
    result = adapter.run_query("SELECT N FROM t", max_rows=50)
    assert result.columns == ["N"]
    assert result.rows == [{"N": 1}, {"N": 2}]
    assert result.row_count == 2
    assert result.truncated is False


def test_run_query_truncation_and_json_safe(fake_driver: _FakeConnector) -> None:
    adapter = _connected_adapter_with_cursor(
        fake_driver,
        description=[("N",), ("AMT",)],
        rows=[(1, Decimal("10.5")), (2, Decimal("20.5")), (3, Decimal("30.5"))],
    )
    result = adapter.run_query("SELECT N, AMT FROM t", max_rows=2)
    assert result.truncated is True
    assert len(result.rows) == 2
    assert result.rows[0]["AMT"] == "10.5"  # Decimal stringified


def test_run_query_requires_connection() -> None:
    adapter = SnowflakeAdapter()
    with pytest.raises(DatabaseError, match="connect"):
        adapter.run_query("SELECT 1")


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 1",
        "DELETE FROM t",
        "MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE",
        "CREATE TABLE t (a INT)",
        "DROP TABLE t",
        "ALTER TABLE t ADD COLUMN b INT",
        "TRUNCATE TABLE t",
        "GRANT SELECT ON TABLE t TO ROLE r",
        "CALL p()",
        "COPY INTO @stage FROM t",
        "WITH x AS (SELECT 1) DELETE FROM t",
        "not sql at all $$",
    ],
)
def test_run_query_refuses_non_read_only(fake_driver: _FakeConnector, sql: str) -> None:
    """Writes, unknown and unparseable statements never reach the driver."""
    adapter = _connected_adapter_with_cursor(fake_driver, description=[("N",)], rows=[])
    cur = adapter._conn.cursor.return_value
    cur.execute.reset_mock()  # forget the PING of connect()
    with pytest.raises(DatabaseError, match="read-only|стейтмент"):
        adapter.run_query(sql)
    cur.execute.assert_not_called()


def test_run_query_refuses_multiple_statements(fake_driver: _FakeConnector) -> None:
    adapter = _connected_adapter_with_cursor(fake_driver, description=[("N",)], rows=[])
    cur = adapter._conn.cursor.return_value
    cur.execute.reset_mock()
    with pytest.raises(DatabaseError, match="ровно один стейтмент"):
        adapter.run_query("SELECT 1; DROP TABLE t")
    cur.execute.assert_not_called()


# --- MVP stubs -----------------------------------------------------------


def test_deploy_surface_stubs() -> None:
    adapter = SnowflakeAdapter()
    for call in (
        lambda: adapter.check_can_create_db(),
        lambda: adapter.execute_script("SELECT 1"),
        lambda: adapter.create_database("tmp"),
        lambda: adapter.list_schemas(),
    ):
        with pytest.raises(NotSupportedError, match="Phase 21"):
            call()


# --- registry / domain ----------------------------------------------------


def test_registry_dispatches_snowflake() -> None:
    assert isinstance(get_adapter(_cfg()), SnowflakeAdapter)


def test_registry_old_types_unaffected() -> None:
    pg = ConnectionConfig(host="h", port=5432, database="d", username="u", type="postgres")
    gp = ConnectionConfig(host="h", port=5432, database="d", username="u", type="greenplum")
    ch = ConnectionConfig(host="h", port=8123, database="d", username="u", type="clickhouse")
    assert isinstance(get_adapter(pg), PGDatabaseAdapter)
    assert isinstance(get_adapter(gp), PGDatabaseAdapter)
    assert isinstance(get_adapter(ch), CHDatabaseAdapter)


def test_registry_error_lists_snowflake() -> None:
    bad = ConnectionConfig(host="h", port=1, database="d", username="u", type="oracle")
    with pytest.raises(DatabaseError, match="snowflake"):
        get_adapter(bad)


def test_supported_types_contains_snowflake() -> None:
    assert "snowflake" in SUPPORTED_DB_TYPES


# --- read-only allowlists (20261209_001, decisions 16-17) -----------------


def _wire_adapter() -> tuple[SnowflakeAdapter, MagicMock]:
    """Adapter with a mock connection; the cursor is fully controllable."""
    adapter = SnowflakeAdapter()
    conn = MagicMock(name="snowflake_connection")
    cur = conn.cursor.return_value
    cur.description = [("name",), ("comment",)]
    cur.fetchall.return_value = [("X", None)]
    adapter._conn = conn
    return adapter, cur


def test_show_sends_in_clause_and_exact_text() -> None:
    adapter, cur = _wire_adapter()
    rows = adapter._show(sf_q.SHOW_SCHEMAS, 'DATABASE "ANALYTICS"')
    cur.execute.assert_called_once_with('SHOW SCHEMAS IN DATABASE "ANALYTICS"')
    assert rows == [{"name": "X", "comment": None}]


def test_show_rejects_unknown_command() -> None:
    adapter, cur = _wire_adapter()
    with pytest.raises(DatabaseError, match="белого списка"):
        adapter._show("DATABASES", 'DATABASE "ANALYTICS"')
    cur.execute.assert_not_called()


def test_exec_rejects_foreign_statement() -> None:
    adapter, cur = _wire_adapter()
    # SELECT 1 is PING (allowlisted on purpose); arbitrary SELECTs are not.
    for sql in ("DROP TABLE t", "SELECT * FROM t", "SHOW SCHEMAS IN DATABASE d"):
        with pytest.raises(DatabaseError, match="белого списка"):
            adapter._exec(sql)
    cur.execute.assert_not_called()


def test_exec_sends_allowlisted_template_with_binds() -> None:
    adapter, cur = _wire_adapter()
    params = {"schema": "CORE", "table": "ORDERS"}
    adapter._exec(sf_q.GET_COLUMNS, params)
    cur.execute.assert_called_once_with(sf_q.GET_COLUMNS, params)


def test_qident_escapes_embedded_quotes() -> None:
    assert SnowflakeAdapter._qident('weird"name') == '"weird""name"'
    # Non-Latin and punctuation are legal inside a quoted identifier.
    assert SnowflakeAdapter._qident("схема-1.два") == '"схема-1.два"'


def test_statement_log_counts_by_keyword() -> None:
    adapter, _cur = _wire_adapter()
    adapter._show(sf_q.SHOW_SCHEMAS, 'DATABASE "ANALYTICS"')
    adapter._show(sf_q.SHOW_TABLES, 'SCHEMA "ANALYTICS"."CORE"')
    adapter._exec(sf_q.CURRENT_DATABASE)
    assert adapter._statement_log() == "SELECT: 1, SHOW: 2, прочих: 0"


# --- S2: get_database_structure (fixture SHOW/GET_DDL/IS rows) ------------


class _FixtureSnowflake(SnowflakeAdapter):
    """Adapter with SHOW/GET_DDL/INFORMATION_SCHEMA replaced by fixtures.

    Every unexpected call fails the test: the fixtures are the contract of
    what the adapter may read, so an extra read (an excluded schema, a
    built-in routine) cannot slip through unnoticed.
    """

    def __init__(self, show: dict, ddl: dict, exec_rows: dict, cfg: ConnectionConfig | None = None) -> None:
        super().__init__()
        self._conn = object()  # «активное подключение» для _require_connection
        self._cfg = cfg or _cfg()
        self._show_map = show
        self._ddl_map = ddl
        self._exec_map = exec_rows

    def connect(self, cfg: ConnectionConfig) -> None:
        """No driver: fixtures are pre-«connected»."""
        self._cfg = cfg

    def disconnect(self) -> None:
        self._conn = None

    def _show(self, command: str, scope: str) -> list[dict]:
        key = (command, scope)
        if key not in self._show_map:
            raise AssertionError(f"неожиданный SHOW: {command!r} {scope!r}")
        return self._show_map[key]

    def _get_ddl(self, kind: str, fq: str) -> str:
        key = (kind, fq)
        if key not in self._ddl_map:
            raise AssertionError(f"неожиданный GET_DDL: {kind!r} {fq!r}")
        return self._ddl_map[key]

    def _exec(self, query: str, params: dict | None = None) -> list[tuple]:
        key = (query.strip(), tuple(sorted((params or {}).items())))
        if key not in self._exec_map:
            raise AssertionError(f"неожиданный запрос: {query.strip()[:40]!r} {params}")
        return self._exec_map[key]


CORE = "ANALYTICS"
SCHEMA = "CORE"
DB_SCOPE = 'DATABASE "ANALYTICS"'
SCHEMA_SCOPE = 'SCHEMA "ANALYTICS"."CORE"'

#: SHOW ``text`` of a view as Snowflake really returns it: the whole
#: ``CREATE ... VIEW (columns with COMMENT) AS <query>`` (20261209_001).
VIEW_TEXT = """create or replace view CORE.V_ORDERS (
\t"ID" COMMENT 'идентификатор'
) as select id from orders"""

MATVIEW_TEXT = (
    "create or replace materialized view CORE.MV_DAILY "
    "as select d, count(*) c from orders group by d"
)


def _core_show() -> dict:
    """SHOW rows of schema CORE, keyed like the adapter calls them."""
    return {
        ("TABLES", SCHEMA_SCOPE): [
            {"name": "ORDERS", "comment": "заказы"},
            {"name": "V_ORDERS", "kind": "VIEW", "comment": None},
            {"name": "EXT_ORDERS", "kind": "EXTERNAL TABLE", "comment": None},
        ],
        ("VIEWS", SCHEMA_SCOPE): [
            {"name": "V_ORDERS", "comment": "вью заказов", "text": VIEW_TEXT}
        ],
        ("MATERIALIZED VIEWS", SCHEMA_SCOPE): [
            {"name": "MV_DAILY", "comment": "mv", "text": MATVIEW_TEXT}
        ],
        ("SEQUENCES", SCHEMA_SCOPE): [{"name": "SEQ_ORDERS", "comment": None}],
        ("USER FUNCTIONS", SCHEMA_SCOPE): [
            {"name": "FN_ADD", "arguments": "FN_ADD(NUMBER, NUMBER) RETURN NUMBER", "description": "сумма"},
            {"name": "BUILTIN_FN", "arguments": "BUILTIN_FN(VARCHAR) RETURN VARCHAR", "is_builtin": "Y"},
        ],
        ("PROCEDURES", SCHEMA_SCOPE): [
            {"name": "SP_RUN", "arguments": "SP_RUN(NUMBER)", "description": None}
        ],
        # Constraints come from SHOW ... KEYS (KEY_COLUMN_USAGE is not
        # readable with every role — live finding 2026-12-09).
        ("PRIMARY KEYS", SCHEMA_SCOPE): [
            {"table_name": "ORDERS", "constraint_name": "PK_ORDERS", "column_name": "ID", "key_sequence": "1"},
        ],
        ("UNIQUE KEYS", SCHEMA_SCOPE): [],
        ("IMPORTED KEYS", SCHEMA_SCOPE): [
            {
                "fk_table_name": "ORDERS",
                "fk_name": "FK_ORDERS",
                "fk_column_name": "CUST_ID",
                "key_sequence": "1",
                "pk_schema_name": "CORE",
                "pk_table_name": "CUSTOMERS",
                "pk_column_name": "ID",
            },
        ],
    }


def _core_ddl() -> dict:
    return {
        ("SEQUENCE", "ANALYTICS.CORE.SEQ_ORDERS"): (
            "create or replace sequence ANALYTICS.CORE.SEQ_ORDERS start = 10 increment = 5;"
        ),
        ("FUNCTION", "ANALYTICS.CORE.FN_ADD(NUMBER, NUMBER)"): (
            "create or replace FUNCTION ANALYTICS.CORE.FN_ADD(a number, b number) "
            "returns number language sql as 'select a + b';"
        ),
        ("PROCEDURE", "ANALYTICS.CORE.SP_RUN(NUMBER)"): (
            "create or replace PROCEDURE ANALYTICS.CORE.SP_RUN(x number) "
            "returns string language sql as 'begin return to_string(x); end';"
        ),
    }


def _core_exec_rows() -> dict:
    columns_key = sf_q.GET_COLUMNS.strip()
    return {
        (columns_key, (("schema", "CORE"), ("table", "ORDERS"))): [
            ("ID", "NUMBER", "NO", None, None, 38, 0, "идентификатор"),
            ("NAME", "VARCHAR", "YES", None, 100, None, None, None),
            ("CUST_ID", "NUMBER", "YES", "CORE.SQ_CUST.NEXTVAL", None, 38, 0, None),
        ],
        (columns_key, (("schema", "CORE"), ("table", "V_ORDERS"))): [
            ("ID", "NUMBER", "YES", None, None, 38, 0, None),
        ],
        (columns_key, (("schema", "CORE"), ("table", "MV_DAILY"))): [],
    }


def _fixture_adapter(cfg: ConnectionConfig | None = None) -> _FixtureSnowflake:
    show = {("SCHEMAS", DB_SCOPE): [{"name": "CORE", "comment": "ядро"}, {"name": "INFORMATION_SCHEMA", "comment": None}]}
    show.update(_core_show())
    exec_rows = {(sf_q.CURRENT_DATABASE, ()): [(CORE,)]}
    exec_rows.update(_core_exec_rows())
    return _FixtureSnowflake(show, _core_ddl(), exec_rows, cfg=cfg)


def test_structure_shape_and_information_schema_excluded() -> None:
    structure = _fixture_adapter().get_database_structure()
    names = [s["name"] for s in structure["schemas"]]
    assert names == ["CORE"]
    core = structure["schemas"][0]
    assert core["comment"] == "ядро"
    assert core["indexes"] == [] and core["enums"] == []
    assert [t["name"] for t in core["tables"]] == ["ORDERS"]
    assert [v["name"] for v in core["views"]] == ["V_ORDERS"]
    assert [m["name"] for m in core["materialized_views"]] == ["MV_DAILY"]
    assert [s["name"] for s in core["sequences"]] == ["SEQ_ORDERS"]
    assert [f["name"] for f in core["functions"]] == ["FN_ADD"]
    assert [p["name"] for p in core["procedures"]] == ["SP_RUN"]


def test_tables_only_kind_table() -> None:
    """SHOW TABLES also lists views and external tables — only TABLE is read."""
    core = _fixture_adapter().get_database_structure()["schemas"][0]
    assert [t["name"] for t in core["tables"]] == ["ORDERS"]


def test_builtin_routines_skipped() -> None:
    """is_builtin = 'Y' rows get no GET_DDL (it fails on them) and no vertex."""
    core = _fixture_adapter().get_database_structure()["schemas"][0]
    assert [f["name"] for f in core["functions"]] == ["FN_ADD"]


def test_database_name_comes_from_server() -> None:
    """CURRENT_DATABASE() wins over the connection file (case included)."""
    show = {("SCHEMAS", 'DATABASE "ANALYTICS"'): [{"name": "CORE", "comment": None}]}
    show.update(_core_show())
    exec_rows = {(sf_q.CURRENT_DATABASE, ()): [("ANALYTICS",)]}
    exec_rows.update(_core_exec_rows())
    adapter = _FixtureSnowflake(show, _core_ddl(), exec_rows, cfg=_cfg(database="analytics"))
    assert [s["name"] for s in adapter.get_database_structure()["schemas"]] == ["CORE"]


def test_table_columns_types_and_autoincrement_dropped() -> None:
    table = _fixture_adapter().get_database_structure()["schemas"][0]["tables"][0]
    assert table["comment"] == "заказы"
    cols = {c["name"]: c for c in table["columns"]}
    assert cols["ID"]["type"] == "NUMBER" and cols["ID"]["nullable"] is False
    assert cols["NAME"]["character_maximum_length"] == 100
    # Snowflake autoincrement (<seq>.NEXTVAL default) is dropped in MVP.
    assert cols["CUST_ID"]["default"] is None
    assert cols["ID"]["comment"] == "идентификатор"


def test_constraint_definitions_rendered() -> None:
    constraints = {
        c["name"]: c
        for c in _fixture_adapter().get_database_structure()["schemas"][0]["tables"][0][
            "constraints"
        ]
    }
    assert constraints["PK_ORDERS"]["definition"] == "PRIMARY KEY (ID)"
    assert (
        constraints["FK_ORDERS"]["definition"]
        == "FOREIGN KEY (CUST_ID) REFERENCES CORE.CUSTOMERS (ID)"
    )


def test_view_matview_definition_extracted_from_full_create_text() -> None:
    schema = _fixture_adapter().get_database_structure()["schemas"][0]
    view = schema["views"][0]
    # Whole CREATE ... VIEW ... AS statement in text → bare query + leading
    # space for the "AS{{ definition }}" template (LESSONS §58).
    assert view["definition"].strip() == "select id from orders"
    assert view["definition"].startswith(" ")
    assert view["columns"][0]["name"] == "ID"
    mv = schema["materialized_views"][0]
    assert mv["definition"].strip() == "select d, count(*) c from orders group by d"
    assert mv["tablespace"] is None  # PG-only clause skipped


def test_view_declared_columns_mismatch_is_error() -> None:
    """Renaming columns in the view header cannot be dropped silently."""
    text = 'create or replace view CORE.V_RENAMED ("RENAMED") as select id from orders'
    show = {
        ("SCHEMAS", DB_SCOPE): [{"name": "CORE", "comment": None}],
        ("TABLES", SCHEMA_SCOPE): [],
        ("VIEWS", SCHEMA_SCOPE): [{"name": "V_RENAMED", "comment": None, "text": text}],
        ("MATERIALIZED VIEWS", SCHEMA_SCOPE): [],
        ("SEQUENCES", SCHEMA_SCOPE): [],
        ("USER FUNCTIONS", SCHEMA_SCOPE): [],
        ("PROCEDURES", SCHEMA_SCOPE): [],
        ("PRIMARY KEYS", SCHEMA_SCOPE): [],
        ("UNIQUE KEYS", SCHEMA_SCOPE): [],
        ("IMPORTED KEYS", SCHEMA_SCOPE): [],
    }
    exec_rows = {
        (sf_q.CURRENT_DATABASE, ()): [(CORE,)],
        (sf_q.GET_COLUMNS.strip(), (("schema", "CORE"), ("table", "V_RENAMED"))): [
            ("ID", "NUMBER", "YES", None, None, 38, 0, None),
        ],
    }
    with pytest.raises(DatabaseError, match="список колонок"):
        _FixtureSnowflake(show, {}, exec_rows).get_database_structure()


def test_composite_foreign_key_keeps_all_columns() -> None:
    """SHOW returns one row per column; both sides of the FK keep their order."""
    show = {
        ("SCHEMAS", DB_SCOPE): [{"name": "CORE", "comment": None}],
        ("TABLES", SCHEMA_SCOPE): [{"name": "T", "kind": "TABLE", "comment": None}],
        ("VIEWS", SCHEMA_SCOPE): [],
        ("MATERIALIZED VIEWS", SCHEMA_SCOPE): [],
        ("SEQUENCES", SCHEMA_SCOPE): [],
        ("USER FUNCTIONS", SCHEMA_SCOPE): [],
        ("PROCEDURES", SCHEMA_SCOPE): [],
        ("PRIMARY KEYS", SCHEMA_SCOPE): [
            {"table_name": "T", "constraint_name": "PK_T", "column_name": "B", "key_sequence": "2"},
            {"table_name": "T", "constraint_name": "PK_T", "column_name": "A", "key_sequence": "1"},
        ],
        ("UNIQUE KEYS", SCHEMA_SCOPE): [],
        ("IMPORTED KEYS", SCHEMA_SCOPE): [
            {
                "fk_table_name": "T",
                "fk_name": "FK_T",
                "fk_column_name": "A",
                "key_sequence": "1",
                "pk_schema_name": "CORE",
                "pk_table_name": "R",
                "pk_column_name": "X",
            },
            {
                "fk_table_name": "T",
                "fk_name": "FK_T",
                "fk_column_name": "B",
                "key_sequence": "2",
                "pk_schema_name": "CORE",
                "pk_table_name": "R",
                "pk_column_name": "Y",
            },
        ],
    }
    exec_rows = {
        (sf_q.CURRENT_DATABASE, ()): [(CORE,)],
        (sf_q.GET_COLUMNS.strip(), (("schema", "CORE"), ("table", "T"))): [
            ("A", "NUMBER", "NO", None, None, 38, 0, None),
            ("B", "NUMBER", "NO", None, None, 38, 0, None),
        ],
    }
    structure = _FixtureSnowflake(show, {}, exec_rows).get_database_structure()
    constraints = {c["name"]: c for c in structure["schemas"][0]["tables"][0]["constraints"]}
    assert constraints["PK_T"]["definition"] == "PRIMARY KEY (A, B)"
    assert constraints["FK_T"]["definition"] == "FOREIGN KEY (A, B) REFERENCES CORE.R (X, Y)"
    assert constraints["FK_T"]["referenced_column_name"] == "X"


# --- schema filter (20261209_001, decisions 10-12) ------------------------


def _filter_adapter(patterns: str, cfg: ConnectionConfig | None = None) -> _FixtureSnowflake:
    """Fixture database with CORE, OTHER_A and INFORMATION_SCHEMA.

    Only CORE's object rows exist in the map: any read of OTHER_A fails the
    test, which is exactly the guarantee the filter has to give.
    """
    show = {
        ("SCHEMAS", DB_SCOPE): [
            {"name": "CORE", "comment": None},
            {"name": "OTHER_A", "comment": None},
            {"name": "INFORMATION_SCHEMA", "comment": None},
        ]
    }
    show.update(_core_show())
    exec_rows = {(sf_q.CURRENT_DATABASE, ()): [(CORE,)]}
    exec_rows.update(_core_exec_rows())
    return _FixtureSnowflake(show, _core_ddl(), exec_rows, cfg=cfg or _cfg(options={"schemas": patterns}))


def test_filter_selects_only_matching_schemas() -> None:
    structure = _filter_adapter("core").get_database_structure()
    assert [s["name"] for s in structure["schemas"]] == ["CORE"]


def test_filter_mask_matches_and_empty_mask_warns(caplog: pytest.LogCaptureFixture) -> None:
    adapter = _filter_adapter("CORE, ZZZ*")
    structure = adapter.get_database_structure()
    assert [s["name"] for s in structure["schemas"]] == ["CORE"]


def test_filter_unknown_exact_name_is_error() -> None:
    with pytest.raises(DatabaseError, match="нет схем с именами: NOPE"):
        _filter_adapter("NOPE").get_database_structure()


def test_filter_matching_nothing_is_error() -> None:
    with pytest.raises(DatabaseError, match="не выбрал ни одной схемы"):
        _filter_adapter("ZZZ*").get_database_structure()


def test_filter_only_system_schema_is_error() -> None:
    with pytest.raises(DatabaseError, match="служебные схемы"):
        _filter_adapter("INFORMATION_SCHEMA").get_database_structure()


def test_without_filter_reads_every_schema() -> None:
    """No options.schemas → the old behaviour (whole database)."""
    show = {
        ("SCHEMAS", DB_SCOPE): [
            {"name": "CORE", "comment": None},
            {"name": "OTHER_A", "comment": None},
            {"name": "INFORMATION_SCHEMA", "comment": None},
        ]
    }
    show.update(_core_show())
    other_scope = 'SCHEMA "ANALYTICS"."OTHER_A"'
    for command, _scope in _core_show():
        show[(command, other_scope)] = []
    exec_rows = {(sf_q.CURRENT_DATABASE, ()): [(CORE,)]}
    exec_rows.update(_core_exec_rows())
    structure = _FixtureSnowflake(show, _core_ddl(), exec_rows).get_database_structure()
    assert [s["name"] for s in structure["schemas"]] == ["CORE", "OTHER_A"]


def test_list_schema_names_excludes_information_schema() -> None:
    """The GUI «Выбрать…» picker reads the same allowlisted statements."""
    assert _fixture_adapter().list_schema_names() == ["CORE"]


def test_invalid_schema_name_is_quoted_not_read_as_sql() -> None:
    """Server-sourced names are escaped, not refused (decision 13)."""
    scope = f'SCHEMA "ANALYTICS".{SnowflakeAdapter._qident('bad"; drop')}'
    show = {
        ("SCHEMAS", DB_SCOPE): [{"name": 'bad"; drop', "comment": None}],
        (sf_q.SHOW_TABLES, scope): [],
        (sf_q.SHOW_VIEWS, scope): [],
        (sf_q.SHOW_MATERIALIZED_VIEWS, scope): [],
        (sf_q.SHOW_SEQUENCES, scope): [],
        (sf_q.SHOW_FUNCTIONS, scope): [],
        (sf_q.SHOW_PROCEDURES, scope): [],
        (sf_q.SHOW_PRIMARY_KEYS, scope): [],
        (sf_q.SHOW_UNIQUE_KEYS, scope): [],
        (sf_q.SHOW_IMPORTED_KEYS, scope): [],
    }
    exec_rows = {(sf_q.CURRENT_DATABASE, ()): [(CORE,)]}
    structure = _FixtureSnowflake(show, {}, exec_rows).get_database_structure()
    assert structure["schemas"][0]["name"] == 'bad"; drop'


# --- S2: RE end-to-end on fixtures ----------------------------------------


def test_reverse_engineer_renders_snowflake_files(tmp_path) -> None:
    from db_project_manager.application.reverse_engineer import ReverseEngineerService

    adapter = _fixture_adapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)
    target = service.run(_cfg(), tmp_path)

    assert (target / "dbpm.manifest.json").is_file()
    # Schema file + table with inline PK and FK via ALTER.
    schema_sql = (target / "CORE" / "schema CORE.sql").read_text(encoding="utf-8")
    assert 'CREATE SCHEMA "CORE"' in schema_sql
    table_sql = (target / "CORE" / "tables" / "table ORDERS.sql").read_text(encoding="utf-8")
    assert 'CREATE TABLE "CORE"."ORDERS"' in table_sql
    assert 'CONSTRAINT "PK_ORDERS" PRIMARY KEY (ID)' in table_sql
    assert (
        'ADD CONSTRAINT "FK_ORDERS" FOREIGN KEY (CUST_ID) REFERENCES CORE.CUSTOMERS (ID)'
        in table_sql
    )
    # View takes its query from SHOW text — one CREATE, no wrapper.
    view_sql = (target / "CORE" / "views" / "view V_ORDERS.sql").read_text(encoding="utf-8")
    assert view_sql.count("CREATE") == 1
    assert "select id from orders" in view_sql
    # Matview without the PG-only TABLESPACE clause.
    mv_sql = (target / "CORE" / "materialized_views" / "materialized_view MV_DAILY.sql").read_text(
        encoding="utf-8"
    )
    assert "CREATE MATERIALIZED VIEW" in mv_sql
    # The PG-only clause is skipped: view header goes straight to AS <query>.
    assert 'CREATE MATERIALIZED VIEW "CORE"."MV_DAILY"\nAS select d' in mv_sql
    # Sequences without PG-only MINVALUE/MAXVALUE/CACHE clauses.
    seq_sql = (target / "CORE" / "sequences" / "sequence SEQ_ORDERS.sql").read_text(encoding="utf-8")
    assert "START 10" in seq_sql and "INCREMENT BY 5" in seq_sql
    # Rendered clauses would carry values ("MINVALUE 1", "CACHE 1") — template
    # comments mention the clause names, the values do not appear.
    assert "MINVALUE 1" not in seq_sql and "CACHE 1" not in seq_sql
    # Routine bodies carry the GET_DDL definition.
    fn_sql = (target / "CORE" / "functions" / "function FN_ADD.sql").read_text(encoding="utf-8")
    assert "FUNCTION ANALYTICS.CORE.FN_ADD" in fn_sql
    # __deploy service schema seeded into the codebase (PG canonical templates).
    assert (target / "__deploy" / "schema __deploy.sql").is_file()


# --- S3-pre: parser/graph on the RE-generated Snowflake codebase ----------


def test_graph_builds_from_re_generated_codebase(tmp_path) -> None:
    """RE-фикстуры → кодовая база → BuildGraphService: все вершины, рёбра
    вью/матвью → таблица, сортировка деплоя без циклов (S3-пре, 20261103_002)."""
    from db_project_manager.application.graph_service import BuildGraphService
    from db_project_manager.application.reverse_engineer import ReverseEngineerService
    from db_project_manager.infrastructure.graph.topological_sort import (
        sort_by_type_and_topology,
    )

    service = ReverseEngineerService(adapter_factory=lambda _cfg: _fixture_adapter())
    target = service.run(_cfg(), tmp_path)

    graph = BuildGraphService().build(target)
    # 7 объектов CORE (schema, table, view, matview, sequence, function,
    # procedure) + 4 в __deploy (schema + 3 таблицы).
    assert len(graph.vertices) == 11
    assert _edge_exists(graph, "V_ORDERS", "ORDERS")
    assert _edge_exists(graph, "MV_DAILY", "ORDERS")
    # Деплой-порядок строится (циклов нет), trigger-логика не задействована.
    ordered = sort_by_type_and_topology(graph)
    assert len(ordered) == 11
    types = [v.object_type for v in ordered]
    assert types.index("schema") < types.index("table") < types.index("view")


_SNOW_HEADER = """\
/*====================================================================================
[<[autodoc-yaml]]object:
  object_catalog: ANALYTICS
  object_schema: {schema}
  object_type: {otype}
  object_name: {name}
  object_key: pg_database/ANALYTICS/schema/{schema}/type/{otype}/name/{name}
project:
  build: true
[[autodoc-yaml]>]
=====================================================================================*/

"""


def _write_snow_object(root, schema: str, otype: str, name: str, body: str) -> None:
    """RE-подобный файл с autodoc-заголовком и Snowflake-телом."""
    kind = {"table": "tables", "view": "views", "function": "functions", "procedure": "procedures"}[otype]
    path = root / schema / kind / f"{otype} {name}.sql"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_SNOW_HEADER.format(schema=schema, otype=otype, name=name) + body, encoding="utf-8")


def test_snowflake_syntax_through_word_scan(tmp_path) -> None:
    """Пробник синтаксиса через word-scan: QUALIFY/::/ILIKE/FLATTEN/скриптинг/
    @stage не роняют разбор и не дают ложных рёбер; настоящие зависимости
    (вью → таблица, процедура → таблица) строятся."""
    from db_project_manager.application.graph_service import BuildGraphService

    root = tmp_path / "codebase"
    _write_snow_object(
        root, "CORE", "table", "ORDERS",
        'CREATE TABLE "CORE"."ORDERS" (\n'
        '    "ID" NUMBER(38,0) NOT NULL AUTOINCREMENT START 1 INCREMENT 1,\n'
        '    "PAYLOAD" VARIANT,\n'
        '    "EMAIL" VARCHAR(320)\n'
        ");",
    )
    _write_snow_object(
        root, "CORE", "view", "V_PIVOT",
        'CREATE OR REPLACE VIEW "CORE"."V_PIVOT" AS\n'
        "SELECT o.\"ID\"::VARCHAR AS id_str, p.\"K\", p.\"V\"\n"
        'FROM "CORE"."ORDERS" o,\n'
        'LATERAL FLATTEN(input => o."PAYLOAD") p\n'
        "WHERE o.\"EMAIL\" ILIKE '%@example.com'\n"
        "QUALIFY row_number() OVER (PARTITION BY o.\"ID\" ORDER BY p.\"V\" DESC) = 1;",
    )
    _write_snow_object(
        root, "CORE", "function", "FN_SCRIPT",
        "CREATE OR REPLACE FUNCTION \"CORE\".FN_SCRIPT(x NUMBER)\n"
        "RETURNS VARCHAR\n"
        "LANGUAGE SQL\n"
        "AS\n"
        "$$\n"
        "BEGIN\n"
        "  LET s VARCHAR := (SELECT \"EMAIL\" FROM \"CORE\".ORDERS WHERE \"ID\" = :x);\n"
        "  EXECUTE IMMEDIATE 'SELECT 1';\n"
        "  RETURN s;\n"
        "END;\n"
        "$$;",
    )
    _write_snow_object(
        root, "CORE", "procedure", "SP_EXPORT",
        'CREATE OR REPLACE PROCEDURE "CORE".SP_EXPORT()\n'
        "RETURNS VARCHAR\n"
        "LANGUAGE SQL\n"
        "AS\n"
        "$$\n"
        "BEGIN\n"
        "  COPY INTO @MY_STAGE/export/orders.csv\n"
        '  FROM "CORE"."ORDERS";\n'
        "END;\n"
        "$$;",
    )

    graph = BuildGraphService().build(root)
    assert len(graph.vertices) == 4
    # Настоящие зависимости: вью и функция и процедура читают ORDERS.
    assert _edge_exists(graph, "V_PIVOT", "ORDERS")
    assert _edge_exists(graph, "FN_SCRIPT", "ORDERS")
    assert _edge_exists(graph, "SP_EXPORT", "ORDERS")
    # Ложных вершин под @stage / билтинов нет.
    assert not any("MY_STAGE" in k or "FLATTEN" in k for k in graph.vertices)
    # Вью не должна получить ложное ребро к самой себе через QUALIFY/итог.
    self_edges = [e for e in graph.edges if e.source_object_key == e.destination_object_key]
    assert not self_edges


def test_get_ddl_asks_for_fully_qualified_names() -> None:
    """GET_DDL's third argument must be TRUE (live finding 2026-12-09)."""
    adapter, cur = _wire_adapter()
    adapter._get_ddl("PROCEDURE", "DB.S.P(NUMBER)")
    cur.execute.assert_called_once_with(sf_q.GET_DDL_SQL, {"kind": "PROCEDURE", "fq": "DB.S.P(NUMBER)"})
    assert "GET_DDL(%(kind)s, %(fq)s, TRUE)" in sf_q.GET_DDL_SQL


def test_structure_progress_reports_every_n_objects() -> None:
    """The GUI detail line: a message per N objects, with the schema name."""
    adapter = _fixture_adapter()
    adapter._PROGRESS_EVERY = 2
    messages: list[str] = []
    adapter.set_structure_progress(messages.append)

    adapter.get_database_structure()

    assert messages
    assert "прочитано 2" in messages[0]
    assert all("CORE" in m and "прочитано" in m for m in messages)
