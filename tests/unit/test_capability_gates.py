"""Pre-flight capability gates in services and CLI (task 20261209_002).

Every mutating action on an engine that does not implement it must fail BEFORE
an adapter is created / a connection is opened (Snowflake SSO would otherwise
open a browser first).
"""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from db_project_manager.application.capabilities import CapabilityError
from db_project_manager.application.deploy_apply_service import DeployApplyService
from db_project_manager.application.deploy_service import DeployValidateService
from db_project_manager.application.mcp_service import MCPQueryService, ManagedConnection
from db_project_manager.application.reverse_engineer import ReverseEngineerError, ReverseEngineerService
from db_project_manager.application.schema_reset_service import SchemaResetService
from db_project_manager.application.service_schema_initializer import ServiceSchemaInitializer
from db_project_manager.domain.connection import ConnectionConfig, McpSettings
from db_project_manager.presentation.cli import main as cli_main

from tests.unit.test_mcp_service import RecordingAdapter


def _snowflake_cfg(**overrides: object) -> ConnectionConfig:
    defaults: dict = {
        "name": "DEV_CIS",
        "host": "h",
        "database": "DEV_CIS",
        "username": "u",
        "type": "snowflake",
    }
    defaults.update(overrides)
    return ConnectionConfig(**defaults)


def _boom(_cfg: ConnectionConfig) -> None:
    """Adapter factory that fails the test if a gated action gets this far."""
    raise AssertionError("adapter must not be created for an unsupported engine")


# --- services refuse before creating an adapter ---------------------------


def test_deploy_validate_refused_before_adapter(tmp_path) -> None:
    service = DeployValidateService(adapter_factory=_boom)
    with pytest.raises(CapabilityError, match="deploy validate"):
        service.run(_snowflake_cfg(), tmp_path)


def test_deploy_plan_refused_before_adapter(tmp_path) -> None:
    service = DeployApplyService(adapter_factory=_boom)
    with pytest.raises(CapabilityError, match="deploy plan"):
        service.plan(tmp_path, _snowflake_cfg(), tmp_path / "out")


def test_deploy_apply_refused_before_adapter(tmp_path) -> None:
    service = DeployApplyService(adapter_factory=_boom)
    with pytest.raises(CapabilityError, match="deploy apply"):
        service.apply(tmp_path, _snowflake_cfg(), tmp_path / "out")


def test_reset_collect_refused_before_adapter(tmp_path) -> None:
    service = SchemaResetService(adapter_factory=_boom)
    with pytest.raises(CapabilityError, match="deploy reset"):
        service.collect(tmp_path, _snowflake_cfg(allow_drop_schemas=True))


def test_init_service_schema_refused_before_adapter() -> None:
    service = ServiceSchemaInitializer(adapter_factory=_boom)
    with pytest.raises(CapabilityError, match="init-service-schema"):
        service.run(_snowflake_cfg())


def test_mcp_explain_refused() -> None:
    conn = ManagedConnection(cfg=_snowflake_cfg(), adapter=RecordingAdapter())
    with pytest.raises(CapabilityError, match="explain"):
        MCPQueryService().explain(conn, "SELECT 1")


def test_mcp_run_script_refused_even_with_allow_writes() -> None:
    conn = ManagedConnection(
        cfg=_snowflake_cfg(mcp=McpSettings(allow_writes=True)), adapter=RecordingAdapter()
    )
    with pytest.raises(CapabilityError, match="run_script"):
        MCPQueryService().run_script(conn, "INSERT INTO t VALUES (1)")
    assert conn.adapter.executed_scripts == []


# --- reverse-engineer: unknown type becomes a clean service error ----------


def test_reverse_engineer_unknown_type_wrapped(tmp_path) -> None:
    cfg = ConnectionConfig(host="h", database="d", username="u", type="mssql")
    service = ReverseEngineerService()  # default factory: real registry
    with pytest.raises(ReverseEngineerError, match="Неподдерживаемый тип БД"):
        service.run(cfg, tmp_path)


# --- CLI: message + exit code instead of a traceback ----------------------


def _run_cli(monkeypatch, argv: list[str], cfg: ConnectionConfig):  # noqa: ANN001, ANN202
    monkeypatch.setattr(cli_main, "_load_connection", lambda _path: cfg)
    monkeypatch.setattr(cli_main, "configure_logging", lambda **_kwargs: None)
    return CliRunner().invoke(cli_main.app, argv)


def test_cli_deploy_validate_refuses_unsupported_engine(tmp_path, monkeypatch) -> None:
    result = _run_cli(
        monkeypatch,
        ["deploy", "validate", "--dir", str(tmp_path), "--connection-file", "unused.yaml"],
        _snowflake_cfg(),
    )
    assert result.exit_code == 2, result.output
    assert "не реализована" in result.output
    assert "snowflake" in result.output


def test_cli_reverse_engineer_unknown_type_clean_error(tmp_path, monkeypatch) -> None:
    cfg = ConnectionConfig(host="h", database="d", username="u", type="mssql")
    result = _run_cli(
        monkeypatch,
        ["reverse-engineer", "--connection-file", "unused.yaml", "--output", str(tmp_path)],
        cfg,
    )
    assert result.exit_code == 1, result.output
    assert "Неподдерживаемый тип БД" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
