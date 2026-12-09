"""Registry mapping connection type -> adapter class.

Lets CLI/GUI pick the right adapter from ConnectionConfig.type without knowing
concrete classes. New DBMS support = register an adapter here.

:func:`capabilities_for` exposes an adapter's declared capabilities without
creating an instance or opening a connection (task 20261209_002): actions an
engine does not implement are refused before connecting.
"""

from __future__ import annotations

from db_project_manager.domain.connection import ConnectionConfig
from db_project_manager.infrastructure.database.base import DatabaseAdapter, DatabaseError
from db_project_manager.infrastructure.database.clickhouse.adapter import CHDatabaseAdapter
from db_project_manager.infrastructure.database.postgres.adapter import PGDatabaseAdapter
from db_project_manager.infrastructure.database.snowflake.adapter import SnowflakeAdapter

_ADAPTER_CLASSES: dict[str, type[DatabaseAdapter]] = {
    "postgres": PGDatabaseAdapter,
    "greenplum": PGDatabaseAdapter,
    "clickhouse": CHDatabaseAdapter,
    "snowflake": SnowflakeAdapter,
}

_SUPPORTED_TYPES = ", ".join(_ADAPTER_CLASSES)


def _adapter_class(db_type: str) -> type[DatabaseAdapter]:
    cls = _ADAPTER_CLASSES.get(str(db_type).lower())
    if cls is None:
        raise DatabaseError(
            f"Неподдерживаемый тип БД: {db_type!r}. Поддерживаются: {_SUPPORTED_TYPES}."
        )
    return cls


def get_adapter(cfg: ConnectionConfig) -> DatabaseAdapter:
    """Return an adapter instance appropriate for the connection type."""
    return _adapter_class(cfg.type)()


def capabilities_for(db_type: str) -> frozenset[str]:
    """Capabilities of the adapter for ``db_type`` (no instance, no I/O).

    Raises :class:`DatabaseError` for an unregistered type — the same error
    ``get_adapter`` would raise, so callers can pre-flight before connecting.
    """
    return _adapter_class(db_type).capabilities
