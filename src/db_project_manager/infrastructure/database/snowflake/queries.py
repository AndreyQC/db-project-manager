"""SQL for the Snowflake adapter (Phase 21, task 20261103_002).

Object listing uses ``SHOW`` commands (they carry comments and, for views /
materialized views, the defining query text); typed fields come from
INFORMATION_SCHEMA; object bodies come from ``GET_DDL``. SHOW cannot bind
parameters: its scope is built from server-sourced names, escaped and
double-quoted by the adapter. Everything else is bound.

Constraints come from ``SHOW PRIMARY / IMPORTED / UNIQUE KEYS`` rather than
``INFORMATION_SCHEMA.KEY_COLUMN_USAGE``: the view is not readable with every
role (live finding 2026-12-09, error 002003 on KEY_COLUMN_USAGE), while the
SHOW commands need neither warehouse nor INFORMATION_SCHEMA privileges.

Bind style is pyformat — the only one the driver accepts: ``:name`` fails with
«Bind variable not set», ``?`` with a tuple raises TypeError (20261209_001).

Every statement the adapter may send is defined here and allowlisted (task
20261209_001, decisions 16–17): :data:`SHOW_COMMANDS` for ``_show``,
:data:`RE_STATEMENTS` for ``_exec``. Anything else is refused before the driver
is called.
"""

#: Sanity check issued right after connect (exercises the wire and the
#: session context: warehouse/role/database resolve before real work).
PING = "SELECT 1"

#: Name of the database the session is attached to. Taken from the server,
#: not from the connection file: a quoted ``"dev_cis"`` in the file is not the
#: same database as ``DEV_CIS``.
CURRENT_DATABASE = "SELECT CURRENT_DATABASE()"

#: Columns of one table / view / materialized view, ordered.
#: COMMENT is present on INFORMATION_SCHEMA.COLUMNS.
GET_COLUMNS = """
    SELECT
        COLUMN_NAME,
        DATA_TYPE,
        IS_NULLABLE,
        COLUMN_DEFAULT,
        CHARACTER_MAXIMUM_LENGTH,
        NUMERIC_PRECISION,
        NUMERIC_SCALE,
        COMMENT
    FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = %(schema)s
      AND TABLE_NAME = %(table)s
    ORDER BY ORDINAL_POSITION
"""

#: Per-object DDL. ``kind`` must be one of GET_DDL_KINDS (adapter-validated);
#: ``fq`` = "DB.SCHEMA.NAME" (["(TYPE, ...)"] for routines) — adapter-built.
#: The third argument makes the returned DDL fully qualified: without it
#: Snowflake renders the bare object name (live finding 2026-12-09:
#: ``CREATE OR REPLACE PROCEDURE "SP_FA_BUILD"(...)`` without the schema).
GET_DDL_SQL = "SELECT GET_DDL(%(kind)s, %(fq)s, TRUE)"

#: Whitelist for GET_DDL's first argument (adapter interpolates nothing else).
GET_DDL_KINDS = (
    "TABLE",
    "VIEW",
    "MATERIALIZED VIEW",
    "SEQUENCE",
    "FUNCTION",
    "PROCEDURE",
)

# --- allowlists (task 20261209_001, decisions 16–17) ---------------------- #

#: SHOW commands the adapter may issue.
SHOW_SCHEMAS = "SCHEMAS"
SHOW_TABLES = "TABLES"
SHOW_VIEWS = "VIEWS"
SHOW_MATERIALIZED_VIEWS = "MATERIALIZED VIEWS"
SHOW_SEQUENCES = "SEQUENCES"
SHOW_FUNCTIONS = "USER FUNCTIONS"
SHOW_PROCEDURES = "PROCEDURES"
SHOW_PRIMARY_KEYS = "PRIMARY KEYS"
SHOW_IMPORTED_KEYS = "IMPORTED KEYS"
SHOW_UNIQUE_KEYS = "UNIQUE KEYS"

SHOW_COMMANDS = frozenset(
    {
        SHOW_SCHEMAS,
        SHOW_TABLES,
        SHOW_VIEWS,
        SHOW_MATERIALIZED_VIEWS,
        SHOW_SEQUENCES,
        SHOW_FUNCTIONS,
        SHOW_PROCEDURES,
        SHOW_PRIMARY_KEYS,
        SHOW_IMPORTED_KEYS,
        SHOW_UNIQUE_KEYS,
    }
)

#: Statements the reverse-engineering surface may send through ``_exec``.
RE_STATEMENTS = frozenset(
    {
        PING,
        CURRENT_DATABASE,
        GET_COLUMNS.strip(),
        GET_DDL_SQL,
    }
)
