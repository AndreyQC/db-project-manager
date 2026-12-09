"""Snowflake database adapter (Phase 21, task 20261103_002).

MVP scope (plan 20261103_002): connect with browser SSO registration
(``authenticator="externalbrowser"``, token cached in the OS credential
store) + password fallback, the read surface (``run_query``) and the
reverse-engineering surface (``get_database_structure`` via SHOW +
INFORMATION_SCHEMA + GET_DDL). The deploy/reset/safety surface is a
deliberate stub (:class:`NotSupportedError`) — deploying into Snowflake
is a separate follow-up phase, mirroring the CH adapter's staged rollout.

Object sources (see queries.py docstring):

* listing + comments + query text — ``SHOW`` commands (dict rows);
* columns — INFORMATION_SCHEMA with bind parameters;
* constraints — ``SHOW PRIMARY / IMPORTED / UNIQUE KEYS`` (one pass per
  schema; INFORMATION_SCHEMA.KEY_COLUMN_USAGE is not readable with every
  role — live finding 2026-12-09);
* routine bodies — ``GET_DDL`` (views take their query from SHOW text).

Read-only by construction (task 20261209_001): the driver is reached in
exactly four places (``PING``, ``_show``, ``_exec``, ``run_query``) and each
one is checked before anything is sent. Reverse engineering may only issue
the allowlisted SHOW commands and statement templates of ``queries.py``;
``run_query`` passes a single statement classified read-only. Every mutating
method is a stub that raises before touching the connection.

Account identifier mapping (no domain-model changes, plan §Architecture):

* ``options.account`` wins over everything;
* ``host = <account>.privatelink.snowflakecomputing.com`` or
  ``<account>.snowflakecomputing.com`` → account = host without the
  suffix, the host is passed to the driver as-is;
* any other host is treated as a bare (region-qualified) account
  identifier — ``xy12345``, ``xy12345.eu-central-1`` — and is NOT passed
  as ``host`` (the connector builds the URL from the account).

MVP limitations (documented in the plan / result):

* autoincrement columns: Snowflake renders them as ``AUTOINCREMENT`` (no
  PG ``GENERATED ... AS IDENTITY`` analog) — the default
  (``<seq>.NEXTVAL``) is dropped, the column is emitted plain;
* CHECK constraints are skipped (Snowflake CHECK is hybrid-table-only);
* indexes: Snowflake has none on standard tables (hybrid-table indexes
  are out of MVP) — ``indexes: []``;
* only ``kind = TABLE`` rows of ``SHOW TABLES`` are read (external, dynamic
  and other table kinds are skipped and counted).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from typing import Any, ClassVar

from loguru import logger

from db_project_manager.domain.connection import ConnectionConfig
from db_project_manager.domain.deploy import ScriptRecord
from db_project_manager.domain.query import ExplainResult, QueryResult
from db_project_manager.domain.safety import TablePresenceStats
from db_project_manager.infrastructure.database.base import (
    CAP_REVERSE_ENGINEER,
    CAP_SCHEMA_FILTER,
    DatabaseAdapter,
    DatabaseError,
    NotSupportedError,
)
from db_project_manager.infrastructure.database.postgres.keywords import get_reserved
from db_project_manager.infrastructure.database.snowflake import queries as q
from db_project_manager.infrastructure.database.snowflake.schema_filter import (
    parse_schema_filter,
    select_schemas,
)
from db_project_manager.infrastructure.database.snowflake.sql_text import (
    extract_view_query,
    parse_routine_signature,
)
from db_project_manager.infrastructure.sql.classify import classify_script

#: Host suffixes Snowflake routes by; the account is the host minus suffix.
_HOST_SUFFIXES = (".privatelink.snowflakecomputing.com", ".snowflakecomputing.com")

#: MVP auth methods (plan 20261103_002, USER_INPUT-1: externalbrowser +
#: password fallback; key-pair is BACKLOG P3).
_AUTH_EXTERNALBROWSER = "externalbrowser"
_AUTH_PASSWORD = "snowflake"
_MVP_AUTHENTICATORS = (_AUTH_EXTERNALBROWSER, _AUTH_PASSWORD)

#: sqlglot dialect of the statements ``run_query`` may see.
_DIALECT = "snowflake"

#: Identifiers that need no quoting inside a GET_DDL name string: the server
#: folds unquoted names to upper case, so an upper-case name reads the same
#: quoted or not; anything else (lower case of a quoted name, special
#: characters) is quoted.
_UNQUOTED_RE = re.compile(r"[A-Z_][A-Z0-9_$]*")

#: Message shared by all deliberate deploy/reset/safety stubs.
_DEPLOY_STUB_MSG = (
    "Snowflake: деплой-сурфейс вне MVP Phase 21 (20261103_002) — "
    "деплой в Snowflake будет отдельной фазой"
)


def extract_account(cfg: ConnectionConfig) -> str:
    """Return the Snowflake account identifier for the connection config.

    Resolution order (see module docstring): ``options.account`` → host
    minus the Snowflake/privatelink suffix → the host as a bare account
    identifier.
    """
    account = str(cfg.options.get("account") or "").strip().rstrip(".")
    if account:
        return account
    host = (cfg.host or "").strip().rstrip(".")
    lowered = host.lower()
    for suffix in _HOST_SUFFIXES:
        if lowered.endswith(suffix):
            return host[: -len(suffix)]
    return host


def build_connect_kwargs(cfg: ConnectionConfig) -> dict[str, Any]:
    """Build the kwargs dict for ``snowflake.connector.connect``.

    Pure function (no I/O) so unit tests cover the auth/config mapping
    without the driver installed. Raises :class:`DatabaseError` on an
    unsupported authenticator or a missing password for the password flow.
    """
    authenticator = str(cfg.options.get("authenticator") or _AUTH_PASSWORD).lower()
    if authenticator not in _MVP_AUTHENTICATORS:
        raise DatabaseError(
            f"Snowflake MVP поддерживает authenticator 'externalbrowser' (браузерная SSO) "
            f"и 'snowflake' (пароль); получено {authenticator!r}. Key-pair — BACKLOG P3."
        )
    kwargs: dict[str, Any] = {
        "account": extract_account(cfg),
        "user": cfg.username,
        "database": cfg.database,
        "authenticator": authenticator,
    }
    host = (cfg.host or "").strip().rstrip(".")
    # Pass host only when it is a real hostname; a bare account identifier
    # must NOT go into host= (the connector builds the URL from account=).
    if host.lower().endswith(_HOST_SUFFIXES):
        kwargs["host"] = host
    if cfg.port and cfg.port != 443:
        kwargs["port"] = cfg.port
    for opt_key, kwarg in (("warehouse", "warehouse"), ("role", "role"), ("schema", "schema")):
        if cfg.options.get(opt_key):
            kwargs[kwarg] = cfg.options[opt_key]
    if authenticator == _AUTH_EXTERNALBROWSER:
        # Cache the SSO token in the OS credential store (Windows: WAM /
        # Credential Manager) — the browser opens once per token lifetime.
        # Requires the connector's secure-local-storage extra (in [snowflake]).
        if cfg.options.get("client_store_temporary_credential", True):
            kwargs["client_store_temporary_credential"] = True
        # The password field is ignored by the browser flow — not passed.
    else:
        if not cfg.password:
            raise DatabaseError(
                "authenticator 'snowflake' требует password "
                "(crypto__… в connections/*.yaml). Для входа через браузер "
                "укажите authenticator: externalbrowser."
            )
        kwargs["password"] = cfg.password
    return kwargs


def _json_safe(value: Any) -> Any:
    """Stringify driver-specific types so rows stay JSON-serializable."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


class SnowflakeAdapter(DatabaseAdapter):
    """Adapter for Snowflake (Phase 21 MVP: connect + run_query + RE)."""

    # Snowflake has no read-only transactions in the PG sense, and the
    # per-statement timeout (STATEMENT_TIMEOUT_IN_SECONDS) is a session-level
    # ALTER — out of MVP. The upstream SQL classifier is the only safety net.
    supports_readonly_txn: ClassVar[bool] = False
    supports_statement_timeout: ClassVar[bool] = False

    #: The adapter honours the ``options.schemas`` reverse-engineering filter
    #: (task 20261209_001); the service checks this before connecting.
    supports_schema_filter: ClassVar[bool] = True

    #: Phase 21 MVP: reverse-engineering only. Deploy/reset/profile/explain
    #: and writes are not implemented (task 20261209_002) — actions that need
    #: them are refused before connecting.
    capabilities: ClassVar[frozenset[str]] = frozenset(
        {CAP_REVERSE_ENGINEER, CAP_SCHEMA_FILTER}
    )

    #: System schema excluded from RE (the only one INFORMATION_SCHEMA-level).
    _SYSTEM_SCHEMAS = frozenset({"INFORMATION_SCHEMA"})

    def __init__(self) -> None:
        self._conn: Any = None
        self._cfg: ConnectionConfig | None = None
        #: Sent statements per first keyword — the read-only evidence line.
        self._stmt_counts: Counter[str] = Counter()
        #: Optional per-object progress of get_database_structure (GUI status).
        self._structure_progress: Callable[[str], None] | None = None
        self._objects_seen = 0
        self._progress_schema = ""

    def set_structure_progress(self, callback: Callable[[str], None] | None) -> None:
        """Report progress while reading the structure (message per N objects).

        Optional surface: ``ReverseEngineerService`` sets it when the caller
        (GUI) wants per-object feedback; the base ``DatabaseAdapter`` contract
        is unchanged.
        """
        self._structure_progress = callback

    # ------------------------------------------------------------------ #
    # connection lifecycle
    # ------------------------------------------------------------------ #

    def connect(self, cfg: ConnectionConfig) -> None:
        """Open a Snowflake connection.

        The driver is ``snowflake-connector-python`` (optional extra
        ``[snowflake]``), imported lazily so the dev environment does not
        need it. Browser SSO opens the default browser on first connect;
        subsequent connects reuse the cached token when
        ``client_store_temporary_credential`` is enabled (default).
        """
        self._cfg = cfg
        try:
            from snowflake import connector as sf_connector  # lazy; optional dep
        except ImportError as e:  # pragma: no cover - depends on env
            raise DatabaseError(
                "Snowflake driver 'snowflake-connector-python' is not installed. "
                "Run: uv sync --extra snowflake"
            ) from e

        kwargs = build_connect_kwargs(cfg)
        try:
            conn = sf_connector.connect(**kwargs)
        except Exception as e:
            raise DatabaseError(
                f"Не удалось подключиться к Snowflake ({cfg.host}, "
                f"authenticator={kwargs.get('authenticator')!r}): {e}"
            ) from e
        try:
            cur = conn.cursor()
            self._note(q.PING)
            cur.execute(q.PING)
            cur.close()
        except Exception as e:
            try:
                conn.close()
            except Exception:  # noqa: S110 - best-effort cleanup
                pass
            raise DatabaseError(f"Snowflake: sanity-запрос не выполнен: {e}") from e
        self._conn = conn
        logger.info(
            f"Подключено к Snowflake: account={kwargs.get('account')!r} "
            f"db={cfg.database!r} (user={cfg.username}, "
            f"auth={kwargs.get('authenticator')!r})"
        )

    def disconnect(self) -> None:
        """Close the active connection (no-op if none)."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                logger.warning("Snowflake: ошибка при закрытии соединения (проигнорирована)")
            finally:
                self._conn = None

    def _require_connection(self) -> None:
        if self._conn is None:
            raise DatabaseError("Нет активного подключения к Snowflake (вызовите connect)")

    # ------------------------------------------------------------------ #
    # Phase 1: reverse-engineering surface
    # ------------------------------------------------------------------ #

    def get_database_structure(self) -> dict[str, Any]:
        """Return the full database structure as a nested dict.

        Same shape as the PG adapter ({"schemas": [...], "reserved_keywords",
        "extensions", "database"}) so SQLGenerator renders unchanged. Per
        schema: tables (``kind = TABLE``), views, materialized_views,
        sequences, functions, procedures; ``indexes: []`` (Snowflake has no
        standard-table indexes), ``enums: []``.

        The database name comes from the server (``CURRENT_DATABASE()``).
        ``options.schemas`` (task 20261209_001) limits the run to the matching
        schemas — the excluded ones are never read.
        """
        self._require_connection()
        before = self._stmt_counts.copy()
        self._objects_seen = 0
        db_rows = self._exec(q.CURRENT_DATABASE)
        db = str(db_rows[0][0] or "").strip() if db_rows else ""
        if not db:
            raise DatabaseError("Snowflake: CURRENT_DATABASE() вернул пустое имя базы")

        patterns = parse_schema_filter(self._cfg.options.get("schemas") if self._cfg else None)
        rows = self._select_schema_rows(self._show(q.SHOW_SCHEMAS, f"DATABASE {self._qident(db)}"), patterns)

        schemas = []
        for row in rows:
            name = str(row.get("name") or "")
            if name and name.upper() not in self._SYSTEM_SCHEMAS:
                schemas.append(self._get_schema_structure(db, name, row.get("comment")))
        if patterns is not None and not schemas:
            raise DatabaseError(
                "Snowflake: фильтр схем выбрал только служебные схемы (INFORMATION_SCHEMA)"
            )

        logger.info(f"Структура получена: схем = {len(schemas)}")
        logger.info(f"Snowflake RE: операторов отправлено — {self._statement_log(before)}")
        return {
            "schemas": schemas,
            "reserved_keywords": get_reserved(),
            "extensions": [],
            "database": {"properties": {}, "settings": []},
        }

    def list_schema_names(self) -> list[str]:
        """User schema names of the session database (read-only).

        Backs the GUI «Выбрать…» picker of the schema filter; the same
        allowlisted statements as reverse engineering (CURRENT_DATABASE +
        SHOW SCHEMAS), INFORMATION_SCHEMA excluded.
        """
        self._require_connection()
        rows = self._exec(q.CURRENT_DATABASE)
        db = str(rows[0][0] or "").strip() if rows else ""
        if not db:
            raise DatabaseError("Snowflake: CURRENT_DATABASE() вернул пустое имя базы")
        names = []
        for row in self._show(q.SHOW_SCHEMAS, f"DATABASE {self._qident(db)}"):
            name = str(row.get("name") or "")
            if name and name.upper() not in self._SYSTEM_SCHEMAS:
                names.append(name)
        return names

    def _get_schema_structure(self, db: str, schema: str, comment: Any) -> dict[str, Any]:
        # Constraints are a per-schema SHOW pass, not a query per table.
        self._progress_schema = schema
        constraints = self._get_constraints(db, schema)
        return {
            "name": schema,
            "comment": comment,
            "sequences": self._get_sequences(db, schema),
            "tables": self._get_tables(db, schema, constraints),
            "indexes": [],
            "views": self._get_views(db, schema),
            "materialized_views": self._get_matviews(db, schema),
            "functions": self._get_routines(db, schema, q.SHOW_FUNCTIONS, "FUNCTION"),
            "procedures": self._get_routines(db, schema, q.SHOW_PROCEDURES, "PROCEDURE"),
            "enums": [],
        }

    def _select_schema_rows(
        self, rows: list[dict[str, Any]], patterns: tuple[str, ...] | None
    ) -> list[dict[str, Any]]:
        """Apply the schema filter to the SHOW SCHEMAS rows.

        An exact name that matches nothing is an error — a typo must not turn
        into a silently smaller codebase; an empty mask is a warning only.
        """
        if patterns is None:
            return rows
        names = [str(row.get("name") or "") for row in rows]
        selection = select_schemas(names, patterns)
        if selection.missing_exact:
            raise DatabaseError(
                f"Snowflake: фильтр схем — в базе нет схем с именами: {', '.join(selection.missing_exact)}"
            )
        for pattern in selection.empty_masks:
            logger.warning(f"Snowflake: фильтр схем — маска {pattern!r} не совпала ни с одной схемой")
        if not selection.selected:
            raise DatabaseError("Snowflake: фильтр схем не выбрал ни одной схемы")
        chosen = set(selection.selected)
        kept = [row for row in rows if str(row.get("name") or "") in chosen]
        logger.info(
            f"Snowflake: фильтр схем — схем в базе {len(rows)}, выбрано {len(kept)}, "
            f"пропущено {len(rows) - len(kept)}"
        )
        return kept

    # --- SHOW / GET_DDL plumbing -------------------------------------------

    @staticmethod
    def _qident(name: Any) -> str:
        """Quote a server-sourced identifier for a SHOW scope.

        The names come from the server's own SHOW output, so the only job is
        to keep them one identifier: ``"`` is doubled, anything else is legal
        inside quotes (hyphens, dots, spaces, non-Latin letters).
        """
        return '"' + str(name or "").replace('"', '""') + '"'

    @classmethod
    def _ddl_ident(cls, name: str) -> str:
        """Identifier for a GET_DDL name string (quoted only when it must be)."""
        return name if _UNQUOTED_RE.fullmatch(name) else cls._qident(name)

    @staticmethod
    def _schema_scope(db: str, schema: str) -> str:
        return f'SCHEMA {SnowflakeAdapter._qident(db)}.{SnowflakeAdapter._qident(schema)}'

    def _note(self, sql: str) -> None:
        """Count a statement that is about to be sent, by its first keyword."""
        first = sql.lstrip().split(None, 1)
        self._stmt_counts[(first[0] if first else "").upper()] += 1

    def _statement_log(self, since: Counter | None = None) -> str:
        """Sent statements per type for one run: ``SELECT: n, SHOW: m, прочих: 0``."""
        counts = self._stmt_counts - (since if since is not None else Counter())
        selects = counts.get("SELECT", 0)
        shows = counts.get("SHOW", 0)
        others = sum(counts.values()) - selects - shows
        return f"SELECT: {selects}, SHOW: {shows}, прочих: {others}"

    def _show(self, command: str, scope: str) -> list[dict[str, Any]]:
        """Run an allowlisted SHOW command, return rows as dicts keyed by column name."""
        if command not in q.SHOW_COMMANDS:
            raise DatabaseError(f"Snowflake: SHOW {command!r} — команда вне белого списка адаптера")
        sql = f"SHOW {command} IN {scope}"
        self._note(sql)
        cur = self._conn.cursor()
        try:
            cur.execute(sql)
            cols = [d[0] for d in cur.description or []]
            return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]
        except Exception as e:
            raise DatabaseError(f"Snowflake SHOW {command} failed: {e}") from e
        finally:
            cur.close()

    def _exec(self, query: str, params: dict[str, Any] | None = None) -> list[tuple]:
        """Run an allowlisted bind-parameter query, return raw rows."""
        if query.strip() not in q.RE_STATEMENTS:
            raise DatabaseError(
                f"Snowflake: запрос вне белого списка адаптера: {query.strip()[:60]!r}"
            )
        self._note(query)
        cur = self._conn.cursor()
        try:
            cur.execute(query, params or {})
            return list(cur.fetchall())
        except Exception as e:
            raise DatabaseError(f"Snowflake query failed: {e}") from e
        finally:
            cur.close()

    def _get_ddl(self, kind: str, fq: str) -> str:
        """Object DDL via GET_DDL; kind is whitelist-validated (queries.py).

        ``GET_DDL(..., TRUE)`` asks for fully qualified names — the default
        renders the bare name, which would create the routine in whatever
        schema happens to be current at deploy time (live finding 2026-12-09).
        """
        if kind not in q.GET_DDL_KINDS:
            raise DatabaseError(f"Недопустимый GET_DDL kind: {kind!r}")
        rows = self._exec(q.GET_DDL_SQL, {"kind": kind, "fq": fq})
        return str(rows[0][0] or "").strip().rstrip(";") if rows else ""

    # --- per-kind builders ---------------------------------------------------

    def _get_tables(
        self, db: str, schema: str, constraints: dict[str, list[dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        """Regular tables.

        ``SHOW TABLES`` lists views and the other table kinds too; only
        ``kind = TABLE`` is read, the rest is skipped and counted.
        """
        tables = []
        skipped: Counter[str] = Counter()
        for row in self._show(q.SHOW_TABLES, self._schema_scope(db, schema)):
            name = str(row.get("name") or "")
            if not name:
                continue
            kind = str(row.get("kind") or "").strip().upper() or "TABLE"
            if kind != "TABLE":
                skipped[kind] += 1
                continue
            tables.append(self._build_table(db, schema, name, row.get("comment"), constraints.get(name, [])))
        if skipped:
            detail = ", ".join(f"{k}: {v}" for k, v in sorted(skipped.items()))
            logger.warning(f"Snowflake RE: схема {schema} — в SHOW TABLES пропущено ({detail})")
        return tables

    def _build_table(
        self,
        db: str,
        schema: str,
        name: str,
        comment: Any,
        constraints: list[dict[str, Any]],
    ) -> dict[str, Any]:
        col_rows = self._exec(q.GET_COLUMNS, {"schema": schema, "table": name})
        columns = []
        for col_name, col_type, nullable, col_default, char_len, num_p, num_s, col_comment in col_rows:
            default = col_default
            is_identity = False
            # Snowflake autoincrement surfaces as <schema>.<seq>.NEXTVAL in
            # COLUMN_DEFAULT; PG's GENERATED AS IDENTITY template branch does
            # not apply (Snowflake uses AUTOINCREMENT) — MVP drops the clause
            # (plan: MVP limitations).
            if default and "nextval" in str(default).lower():
                default, is_identity = None, False
            columns.append(
                {
                    "name": col_name,
                    "type": col_type,
                    "nullable": nullable == "YES",
                    "default": default,
                    "character_maximum_length": char_len,
                    "numeric_precision": num_p,
                    "numeric_scale": num_s,
                    "comment": col_comment,
                    "is_identity": is_identity,
                    "identity_generation": None,
                }
            )
        self._tick(name)
        return {
            "schema": schema,
            "name": name,
            "comment": comment,
            "columns": columns,
            "constraints": constraints,
            "primary_keys": [],
            "indexes": [],
            "distribution": None,
            "storage_options": None,
        }

    #: Constraint kinds in the order they are emitted into CREATE TABLE.
    _CONSTRAINT_ORDER: ClassVar[dict[str, int]] = {
        "PRIMARY KEY": 0,
        "UNIQUE": 1,
        "FOREIGN KEY": 2,
    }

    def _get_constraints(self, db: str, schema: str) -> dict[str, list[dict[str, Any]]]:
        """PK / UNIQUE / FK of every table, from ``SHOW ... KEYS``.

        Returns ``{table_name: [constraint, ...]}`` with PG-shaped dicts whose
        ``definition`` (PK/UNIQUE column lists, FK targets) is rendered here —
        the shared table template interpolates it verbatim. CHECK constraints
        never appear (Snowflake CHECK is hybrid-table-only).

        ``INFORMATION_SCHEMA.KEY_COLUMN_USAGE`` is not readable with every
        role (live finding 2026-12-09: error 002003 with role DEV_CIS), while
        the SHOW commands need neither a warehouse nor INFORMATION_SCHEMA
        privileges — and they are one pass per schema, not a query per table.

        Composite keys keep all columns: SHOW returns one row per column with
        ``key_sequence`` (as a string), ordered here numerically; a composite
        FK lists every referenced column.
        """
        scope = self._schema_scope(db, schema)
        grouped: dict[str, dict[str, dict[str, Any]]] = {}

        def collect(command: str, type_name: str, table_key: str, name_key: str, col_key: str) -> None:
            for row in self._show(command, scope):
                table = str(row.get(table_key) or "")
                cname = str(row.get(name_key) or "")
                col = row.get(col_key)
                if not table or not cname or col is None:
                    continue
                entry = grouped.setdefault(table, {}).setdefault(
                    cname,
                    {
                        "name": cname,
                        "type": type_name,
                        "schema": schema,
                        "table_name": table,
                        "columns": [],
                        "referenced_table_schema": None,
                        "referenced_table_name": None,
                        "referenced_column_name": None,
                        "definition": "",
                        "comment": row.get("comment"),
                        "_seq": [],
                        "_ref_seq": [],
                    },
                )
                seq = int(str(row.get("key_sequence") or 0))
                entry["_seq"].append((seq, str(col)))
                if type_name == "FOREIGN KEY":
                    entry["referenced_table_schema"] = row.get("pk_schema_name")
                    entry["referenced_table_name"] = row.get("pk_table_name")
                    ref_col = row.get("pk_column_name")
                    if ref_col is not None:
                        entry["_ref_seq"].append((seq, str(ref_col)))

        collect(q.SHOW_PRIMARY_KEYS, "PRIMARY KEY", "table_name", "constraint_name", "column_name")
        collect(q.SHOW_UNIQUE_KEYS, "UNIQUE", "table_name", "constraint_name", "column_name")
        collect(q.SHOW_IMPORTED_KEYS, "FOREIGN KEY", "fk_table_name", "fk_name", "fk_column_name")

        result: dict[str, list[dict[str, Any]]] = {}
        for table, by_name in grouped.items():
            entries = []
            for entry in by_name.values():
                columns = [col for _seq, col in sorted(entry.pop("_seq"))]
                entry["columns"] = columns
                if entry["type"] == "FOREIGN KEY":
                    ref_columns = [col for _seq, col in sorted(entry.pop("_ref_seq"))]
                    entry["referenced_column_name"] = ref_columns[0] if ref_columns else None
                    entry["definition"] = (
                        f"FOREIGN KEY ({', '.join(columns)}) REFERENCES "
                        f"{entry['referenced_table_schema']}.{entry['referenced_table_name']}"
                        f" ({', '.join(ref_columns)})"
                    )
                elif entry["type"] == "PRIMARY KEY":
                    entry["definition"] = f"PRIMARY KEY ({', '.join(columns)})"
                else:
                    entry["definition"] = f"UNIQUE ({', '.join(columns)})"
                entries.append(entry)
            entries.sort(key=lambda e: (self._CONSTRAINT_ORDER.get(e["type"], 9), str(e["name"])))
            result[table] = entries
        return result

    def _object_columns(self, schema: str, name: str) -> list[dict[str, Any]]:
        """Column names and comments of a view / materialized view."""
        return [
            {"name": c[0], "comment": c[7]}
            for c in self._exec(q.GET_COLUMNS, {"schema": schema, "table": name})
        ]

    def _view_definition(
        self,
        schema: str,
        name: str,
        text: str,
        columns: list[dict[str, Any]],
        what: str,
    ) -> str:
        """Query text of a view / materialized view, with the leading space the templates need.

        SHOW ``text`` is the whole ``CREATE ... VIEW`` statement while the
        shared templates add their own ``CREATE ... AS`` — a second one is
        the double-CREATE bug of LESSONS §58. A declared column list that
        renames the query's output cannot be dropped silently: it is checked
        against INFORMATION_SCHEMA.COLUMNS and a mismatch is an error naming
        the object.
        """
        try:
            query, declared = extract_view_query(text)
        except ValueError as e:
            raise DatabaseError(
                f"Snowflake: {what} {schema}.{name}: не удалось извлечь запрос из text ({e})"
            ) from e
        if declared is not None:
            actual = tuple(str(c["name"]) for c in columns)
            if actual != declared:
                raise DatabaseError(
                    f"Snowflake: {what} {schema}.{name}: список колонок в text не совпадает "
                    f"с INFORMATION_SCHEMA.COLUMNS ({', '.join(declared)} ≠ {', '.join(actual)})"
                )
        return " " + query

    def _get_views(self, db: str, schema: str) -> list[dict[str, Any]]:
        views = []
        for row in self._show(q.SHOW_VIEWS, self._schema_scope(db, schema)):
            name = str(row.get("name") or "")
            if not name:
                continue
            columns = self._object_columns(schema, name)
            views.append(
                {
                    "schema": schema,
                    "name": name,
                    "comment": row.get("comment"),
                    "definition": self._view_definition(
                        schema, name, str(row.get("text") or ""), columns, "view"
                    ),
                    "columns": columns,
                }
            )
            self._tick(name)
        return views

    def _get_matviews(self, db: str, schema: str) -> list[dict[str, Any]]:
        matviews = []
        for row in self._show(q.SHOW_MATERIALIZED_VIEWS, self._schema_scope(db, schema)):
            name = str(row.get("name") or "")
            if not name:
                continue
            columns = self._object_columns(schema, name)
            matviews.append(
                {
                    "schema": schema,
                    "name": name,
                    # No tablespaces in Snowflake — the shared template skips
                    # the clause (Phase 21); PG always passes one (pg_default).
                    "tablespace": None,
                    "data_status": "",
                    "comment": row.get("comment"),
                    "definition": self._view_definition(
                        schema, name, str(row.get("text") or ""), columns, "materialized view"
                    ),
                    "columns": columns,
                }
            )
            self._tick(name)
        return matviews

    def _get_sequences(self, db: str, schema: str) -> list[dict[str, Any]]:
        """Sequences from SHOW + GET_DDL field parsing.

        Snowflake sequences only carry START/INCREMENT (no MINVALUE/MAXVALUE/
        CACHE/CYCLE) — the shared template skips absent clauses.
        """
        ddl_re_start = re.compile(r"start\s*=\s*(\d+)", re.IGNORECASE)
        ddl_re_incr = re.compile(r"increment\s*=\s*(\d+)", re.IGNORECASE)
        sequences = []
        for row in self._show(q.SHOW_SEQUENCES, self._schema_scope(db, schema)):
            name = str(row.get("name") or "")
            if not name:
                continue
            ddl = self._get_ddl(
                "SEQUENCE",
                f"{self._ddl_ident(db)}.{self._ddl_ident(schema)}.{self._ddl_ident(name)}",
            )
            m_start = ddl_re_start.search(ddl)
            m_incr = ddl_re_incr.search(ddl)
            sequences.append(
                {
                    "schema": schema,
                    "name": name,
                    "comment": row.get("comment"),
                    "owning_table": None,
                    "owning_column": None,
                    "data_type": "NUMBER",
                    "start": int(m_start.group(1)) if m_start else 1,
                    "increment": int(m_incr.group(1)) if m_incr else 1,
                    "maxvalue": None,
                    "minvalue": None,
                    "cache": None,
                    "cycle": None,
                    "last_value": None,
                }
            )
            self._tick(name)
        return sequences

    def _get_routines(self, db: str, schema: str, show_command: str, ddl_kind: str) -> list[dict[str, Any]]:
        """User functions / procedures via SHOW + GET_DDL body.

        SHOW's ``arguments`` column carries the signature —
        ``NAME(TYPE, ...) RETURN TYPE`` for functions, ``NAME(TYPE, ...)``
        for procedures; the parenthesized part becomes ``argument_types``
        (overload key) and the GET_DDL fq string. Built-in routines
        (``is_builtin = 'Y'``, no schema of their own) are skipped: GET_DDL
        on them fails «does not exist or not authorized».
        """
        routines = []
        skipped_builtin = 0
        for row in self._show(show_command, self._schema_scope(db, schema)):
            name = str(row.get("name") or "")
            if not name:
                continue
            if str(row.get("is_builtin") or "").strip().upper() == "Y":
                skipped_builtin += 1
                continue
            arg_types = parse_routine_signature(str(row.get("arguments") or ""))
            fq = (
                f"{self._ddl_ident(db)}.{self._ddl_ident(schema)}.{self._ddl_ident(name)}({arg_types})"
            )
            definition = self._get_ddl(ddl_kind, fq)
            routines.append(
                {
                    "schema": schema,
                    "name": name,
                    "argument_types": arg_types,
                    "definition": definition,
                    "comment": row.get("description") or row.get("comment"),
                }
            )
            self._tick(name)
        if skipped_builtin:
            logger.info(f"Snowflake RE: схема {schema} — в {show_command} пропущено встроенных: {skipped_builtin}")
        return routines

    #: How many objects are read between progress messages (GUI status line).
    _PROGRESS_EVERY: ClassVar[int] = 10

    def _tick(self, name: str) -> None:
        """Count one read object and report progress every _PROGRESS_EVERY."""
        self._objects_seen += 1
        if self._structure_progress is not None and self._objects_seen % self._PROGRESS_EVERY == 0:
            self._structure_progress(
                f"Snowflake: {self._progress_schema} — прочитано {self._objects_seen} объектов ({name})"
            )

    # ------------------------------------------------------------------ #
    # Phase 19: MCP query surface
    # ------------------------------------------------------------------ #

    def run_query(
        self,
        sql: str,
        *,
        max_rows: int = 50,
        timeout_s: int = 60,
        readonly: bool = True,
    ) -> QueryResult:
        """Execute one read-only statement; no read-only backstop (see ClassVars).

        The statement is classified here, not only by the caller: anything
        but a single read-only statement is refused before the driver is
        called (task 20261209_001, decision 18).
        """
        import time

        self._require_connection()
        verdict = classify_script(sql, dialect=_DIALECT)
        if len(verdict.statements) != 1:
            raise DatabaseError(
                f"Snowflake run_query: ровно один стейтмент (получено {len(verdict.statements)})"
            )
        if not verdict.is_read_only:
            raise DatabaseError(f"Snowflake run_query: только read-only SQL. Отказано: {verdict.summary()}")
        start = time.monotonic()
        cur = self._conn.cursor()
        try:
            cur.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows_raw = cur.fetchmany(max_rows + 1) if columns else []
        except Exception as e:
            raise DatabaseError(f"Snowflake query failed: {e}") from e
        truncated = len(rows_raw) > max_rows
        rows = [dict(zip(columns, (_json_safe(v) for v in row), strict=False)) for row in rows_raw[:max_rows]]
        notices = (
            ["Snowflake: read-only backstop отсутствует (нет RO-транзакций)"]
            if readonly
            else []
        )
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            duration_ms=int((time.monotonic() - start) * 1000),
            notices=notices,
        )

    def explain(
        self,
        sql: str,
        *,
        analyze: bool = False,
        fmt: str = "auto",
        timeout_s: int = 60,
    ) -> ExplainResult:
        raise NotSupportedError(
            "Snowflake: EXPLAIN-сурфейс вне MVP Phase 21 (после live-проверок)"
        )

    # ------------------------------------------------------------------ #
    # Deploy / reset / safety surfaces — deliberate stubs (Phase 21 план)
    # ------------------------------------------------------------------ #

    def check_can_create_db(self) -> bool:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_server_timestamp_utc(self) -> str:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def create_database(
        self,
        name: str,
        *,
        encoding: str | None = None,
        lc_collate: str | None = None,
        lc_ctype: str | None = None,
        template: str | None = None,
    ) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def drop_database(self, name: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def execute_script(self, script: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_table_row_counts(self) -> list[dict[str, Any]]:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_table_presence_stats(self) -> list[TablePresenceStats]:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_schema_version(self, schema_name: str) -> str | None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def record_schema_version(self, schema_name: str, version: str, source: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_script_history(
        self, schema_name: str, script_name: str, script_type: str
    ) -> ScriptRecord | None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def record_script_execution(
        self,
        schema_name: str,
        record: ScriptRecord,
        deploy_version: str,
        deploy_source: str,
    ) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def list_schemas(self) -> list[str]:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def get_schema_object_counts(self) -> dict[str, int]:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def drop_schema(self, name: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def drop_schema_contents(self, schema: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def snapshot_schema_acls(self, schemas: list[str]) -> str:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def truncate_table(self, schema: str, name: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def drop_extension(self, name: str) -> None:
        raise NotSupportedError(_DEPLOY_STUB_MSG)

    def list_extensions(self) -> list[dict[str, Any]]:
        raise NotSupportedError(_DEPLOY_STUB_MSG)
