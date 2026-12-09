"""The read_only connection flag and the mutating-action gates (task 20261209_001).

A connection marked ``read_only: true`` must refuse every action that writes
or creates objects — before a connection is opened. Reverse engineering and
dry-run planning keep working: they only read.
"""

from __future__ import annotations

import pytest

from db_project_manager.application.deploy_apply_service import DeployApplyService
from db_project_manager.application.deploy_service import DeployError, DeployValidateService
from db_project_manager.application.mcp_service import (
    MCPPermissionError,
    MCPQueryService,
    ManagedConnection,
)
from db_project_manager.application.schema_reset_service import (
    SchemaResetRejected,
    SchemaResetService,
)
from db_project_manager.application.service_schema_initializer import (
    ServiceSchemaInitializer,
    ServiceSchemaInitializerError,
)
from db_project_manager.domain.connection import ConnectionConfig, McpSettings

from tests.unit.test_mcp_service import RecordingAdapter


def _cfg(read_only: bool = True, **overrides: object) -> ConnectionConfig:
    defaults: dict = {
        "name": "ro_dev",
        "host": "localhost",
        "database": "db",
        "username": "u",
        "read_only": read_only,
    }
    defaults.update(overrides)
    return ConnectionConfig(**defaults)


def _boom(_cfg: ConnectionConfig) -> None:
    """Adapter factory that fails the test if a read-only run gets this far."""
    raise AssertionError("adapter must not be created for a read_only connection")


def test_read_only_refusal_message() -> None:
    assert _cfg(read_only=False).read_only_refusal("deploy apply") is None
    message = _cfg().read_only_refusal("deploy apply")
    assert message is not None
    assert "read_only" in message and "deploy apply" in message and "ro_dev" in message


def test_deploy_validate_refused(tmp_path) -> None:
    service = DeployValidateService(adapter_factory=_boom)
    with pytest.raises(DeployError, match="Только чтение"):
        service.run(_cfg(), tmp_path)


def test_deploy_apply_refused(tmp_path) -> None:
    service = DeployApplyService(adapter_factory=_boom)
    with pytest.raises(DeployError, match="Только чтение"):
        service.apply(tmp_path, _cfg(), tmp_path / "out")


def test_schema_reset_collect_refused(tmp_path) -> None:
    """Refused before the manifest is even read — no codebase is needed."""
    service = SchemaResetService(adapter_factory=_boom)
    with pytest.raises(SchemaResetRejected, match="Только чтение"):
        service.collect(tmp_path, _cfg(allow_drop_schemas=True))


def test_init_service_schema_refused() -> None:
    service = ServiceSchemaInitializer(adapter_factory=_boom)
    with pytest.raises(ServiceSchemaInitializerError, match="Только чтение"):
        service.run(_cfg())


def test_mcp_run_script_refused_even_with_allow_writes() -> None:
    conn = ManagedConnection(
        cfg=_cfg(mcp=McpSettings(allow_writes=True)), adapter=RecordingAdapter()
    )
    with pytest.raises(MCPPermissionError, match="Только чтение"):
        MCPQueryService().run_script(conn, "INSERT INTO t VALUES (1)")
    assert conn.adapter.executed_scripts == []


def test_mcp_query_still_reads() -> None:
    """The read-only query tool is not blocked by the flag."""
    conn = ManagedConnection(cfg=_cfg(), adapter=RecordingAdapter())
    result = MCPQueryService().query(conn, "SELECT 1")
    assert result.row_count == 1
