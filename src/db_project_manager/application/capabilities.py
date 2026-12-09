"""Engine capability checks (task 20261209_002).

Every action that an engine does not implement is refused BEFORE connecting —
for Snowflake that also means before the SSO browser opens. The check reads
:attr:`DatabaseAdapter.capabilities` through the registry, so no adapter is
created and no I/O happens.

Layering with the other gates:

* capability (engine does not implement the action at all) — this module;
* ``read_only`` connection flag (engine can write, this connection must not) —
  :meth:`ConnectionConfig.read_only_refusal`;
* per-service policy (permissions, allow_drop_schemas, mcp.allow_writes).
"""

from __future__ import annotations

from db_project_manager.domain.connection import ConnectionConfig
from db_project_manager.infrastructure.database.base import DatabaseError
from db_project_manager.infrastructure.database.registry import capabilities_for


class CapabilityError(Exception):
    """Action not implemented for the connection's engine.

    Attributes:
        action: User-facing action name, e.g. ``"deploy validate"``.
        db_type: Connection type, e.g. ``"snowflake"``.
        connection: Connection name (or database) for the message.
    """

    def __init__(self, action: str, db_type: str, connection: str) -> None:
        self.action = action
        self.db_type = db_type
        self.connection = connection
        super().__init__(
            f"Функция «{action}» не реализована для типа подключения «{db_type}» "
            f"(подключение «{connection}»)."
        )


def require_capability(cfg: ConnectionConfig, capability: str, action: str) -> None:
    """Raise :class:`CapabilityError` when the engine lacks ``capability``.

    Args:
        cfg: Connection to check (only its type is used — no I/O).
        capability: One of the ``CAP_*`` keys from ``database.base``.
        action: User-facing action name for the message.

    Unknown connection types are reported the same way: the engine supports no
    tool action at all.
    """
    try:
        supported = capabilities_for(cfg.type)
    except DatabaseError as e:
        raise CapabilityError(action, cfg.type, cfg.name or cfg.database) from e
    if capability not in supported:
        raise CapabilityError(action, cfg.type, cfg.name or cfg.database)