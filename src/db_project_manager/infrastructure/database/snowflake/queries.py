"""SQL for the Snowflake adapter (Phase 21, task 20261103_002).

Object listing uses ``SHOW`` commands (they carry comments and, for views /
materialized views, the defining query text); typed fields come from
INFORMATION_SCHEMA; object bodies come from ``GET_DDL``. SHOW cannot bind
parameters: its scope is built from server-sourced names, escaped and
double-quoted by the adapter. Everything else is bound.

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

#: Constraints of one table with their columns and, for FKs, the referenced
#: (schema, table, column) resolved through UNIQUE_CONSTRAINT_NAME. CHECK
#: rows are filtered out downstream (Snowflake CHECK is hybrid-table-only).
GET_CONSTRAINTS = """
    SELECT
        tc.CONSTRAINT_NAME,
        tc.CONSTRAINT_TYPE,
        tc.TABLE_NAME,
        kcu.COLUMN_NAME,
        rc.UNIQUE_CONSTRAINT_NAME,
        ref_tc.TABLE_SCHEMA,
        ref_tc.TABLE_NAME,
        ref_kcu.COLUMN_NAME
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
    LEFT JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
        ON kcu.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA
        AND kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
    LEFT JOIN INFORMATION_SCHEMA.REFERENTIAL_CONSTRAINTS rc
        ON rc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA
        AND rc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
    LEFT JOIN INFORMATION_SCHEMA.TABLE_CONSTRAINTS ref_tc
        ON ref_tc.CONSTRAINT_SCHEMA = rc.UNIQUE_CONSTRAINT_SCHEMA
        AND ref_tc.CONSTRAINT_NAME = rc.UNIQUE_CONSTRAINT_NAME
    LEFT JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE ref_kcu
        ON ref_kcu.CONSTRAINT_SCHEMA = rc.UNIQUE_CONSTRAINT_SCHEMA
        AND ref_kcu.CONSTRAINT_NAME = rc.UNIQUE_CONSTRAINT_NAME
    WHERE tc.TABLE_SCHEMA = %(schema)s
      AND tc.TABLE_NAME = %(table)s
    ORDER BY tc.CONSTRAINT_NAME, kcu.ORDINAL_POSITION
"""

#: Per-object DDL. ``kind`` must be one of GET_DDL_KINDS (adapter-validated);
#: ``fq`` = "DB.SCHEMA.NAME" (["(TYPE, ...)"] for routines) — adapter-built.
GET_DDL_SQL = "SELECT GET_DDL(%(kind)s, %(fq)s)"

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

SHOW_COMMANDS = frozenset(
    {
        SHOW_SCHEMAS,
        SHOW_TABLES,
        SHOW_VIEWS,
        SHOW_MATERIALIZED_VIEWS,
        SHOW_SEQUENCES,
        SHOW_FUNCTIONS,
        SHOW_PROCEDURES,
    }
)

#: Statements the reverse-engineering surface may send through ``_exec``.
RE_STATEMENTS = frozenset(
    {
        PING,
        CURRENT_DATABASE,
        GET_COLUMNS.strip(),
        GET_CONSTRAINTS.strip(),
        GET_DDL_SQL,
    }
)
