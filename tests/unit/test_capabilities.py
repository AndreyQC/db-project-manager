"""Capability matrix and pre-flight checks (task 20261209_002).

The matrix says which actions each engine implements end to end; the check
runs before any connection is opened, so unsupported actions are refused with
a clear message instead of failing (or opening an SSO browser) first.
"""

from __future__ import annotations

import pytest

from db_project_manager.application.capabilities import CapabilityError, require_capability
from db_project_manager.domain.connection import ConnectionConfig
from db_project_manager.infrastructure.database.base import (
    CAP_DEPLOY,
    CAP_EXPLAIN,
    CAP_INIT_SERVICE_SCHEMA,
    CAP_PROFILE,
    CAP_RESET,
    CAP_REVERSE_ENGINEER,
    CAP_SCHEMA_FILTER,
    CAP_WRITE_SCRIPT,
    DatabaseError,
)
from db_project_manager.infrastructure.database.registry import capabilities_for, get_adapter

ALL_BUT_FILTER = frozenset(
    {
        CAP_REVERSE_ENGINEER,
        CAP_DEPLOY,
        CAP_RESET,
        CAP_INIT_SERVICE_SCHEMA,
        CAP_PROFILE,
        CAP_EXPLAIN,
        CAP_WRITE_SCRIPT,
    }
)


def _cfg(db_type: str, **overrides: object) -> ConnectionConfig:
    defaults: dict = {
        "name": "conn",
        "host": "h",
        "database": "db",
        "username": "u",
        "type": db_type,
    }
    defaults.update(overrides)
    return ConnectionConfig(**defaults)


@pytest.mark.parametrize("db_type", ["postgres", "greenplum"])
def test_pg_capabilities(db_type: str) -> None:
    assert capabilities_for(db_type) == ALL_BUT_FILTER


def test_clickhouse_capabilities() -> None:
    assert capabilities_for("clickhouse") == ALL_BUT_FILTER


def test_snowflake_capabilities() -> None:
    assert capabilities_for("snowflake") == frozenset({CAP_REVERSE_ENGINEER, CAP_SCHEMA_FILTER})


def test_snowflake_capabilities_match_schema_filter_flag() -> None:
    adapter = get_adapter(_cfg("snowflake"))
    assert adapter.supports_schema_filter is (CAP_SCHEMA_FILTER in adapter.capabilities)


def test_unknown_type_raises_database_error() -> None:
    with pytest.raises(DatabaseError, match="Неподдерживаемый тип БД"):
        capabilities_for("mssql")


def test_require_capability_passes_for_supported_action() -> None:
    require_capability(_cfg("postgres"), CAP_DEPLOY, "deploy validate")


def test_require_capability_raises_with_action_and_connection() -> None:
    with pytest.raises(CapabilityError) as excinfo:
        require_capability(_cfg("snowflake"), CAP_DEPLOY, "deploy validate")

    message = str(excinfo.value)
    assert "deploy validate" in message
    assert "snowflake" in message
    assert "conn" in message
    assert excinfo.value.action == "deploy validate"
    assert excinfo.value.db_type == "snowflake"


def test_require_capability_uses_database_when_name_missing() -> None:
    cfg = ConnectionConfig(host="h", database="DEV_CIS", username="u", type="snowflake")
    with pytest.raises(CapabilityError, match="DEV_CIS"):
        require_capability(cfg, CAP_RESET, "deploy reset")
