"""Tests for db_project_manager.application.reverse_engineer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from db_project_manager.application.reverse_engineer import (
    ReverseEngineerError,
    ReverseEngineerService,
    fetch_schema_names,
)
from db_project_manager.domain.connection import ConnectionConfig
from db_project_manager.domain.query import ExplainResult, QueryResult
from db_project_manager.domain.safety import TablePresenceStats
from db_project_manager.infrastructure.database.base import DatabaseAdapter, DatabaseError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _load_structure() -> dict[str, Any]:
    with (FIXTURES / "sample_structure.json").open("r", encoding="utf-8") as f:
        return json.load(f)


class FakeAdapter(DatabaseAdapter):
    """In-memory adapter returning a fixed structure."""

    def __init__(self, structure: dict[str, Any] | None = None, *, fail: bool = False) -> None:
        self._structure = structure if structure is not None else _load_structure()
        self._fail = fail
        self.connected = False
        self.disconnected = False

    def connect(self, cfg: ConnectionConfig) -> None:
        if self._fail:
            raise DatabaseError("connection refused")
        self.connected = True

    # Phase 2 deploy surface (unused by ReverseEngineerService; stubbed for ABC).
    def check_can_create_db(self) -> bool:
        return True

    def get_server_timestamp_utc(self) -> str:
        return "20260101T000000"

    def create_database(self, name: str) -> None:
        pass

    def drop_database(self, name: str) -> None:
        pass

    def execute_script(self, script: str) -> None:
        pass
    def disconnect(self) -> None:
        self.disconnected = True

    def get_database_structure(self) -> dict[str, Any]:
        return self._structure

    # Phase 9 compare surface (unused by ReverseEngineerService; stubbed for ABC).
    def get_table_row_counts(self) -> list[dict[str, Any]]:
        return []

    # Phase 18 reset surface (unused by reverse-engineer; stubbed for ABC).
    def list_schemas(self) -> list[str]:
        return []

    def get_schema_object_counts(self) -> dict[str, int]:
        return {}

    def drop_schema(self, name: str) -> None:  # noqa: ARG002
        raise DatabaseError("reset not supported by fake")

    def drop_schema_contents(self, schema: str) -> None:  # noqa: ARG002
        raise DatabaseError("reset not supported by fake")

    def snapshot_schema_acls(self, schemas: list[str]) -> str:  # noqa: ARG002
        return ""

    def truncate_table(self, schema: str, name: str) -> None:  # noqa: ARG002
        raise DatabaseError("reset not supported by fake")

    def drop_extension(self, name: str) -> None:  # noqa: ARG002
        raise DatabaseError("reset not supported by fake")

    # --- Phase 19: MCP surface (unused by these tests; stubbed for ABC)
    def run_query(self, sql, *, max_rows=50, timeout_s=60, readonly=True):
        return QueryResult(columns=[], rows=[], row_count=0)

    def explain(self, sql, *, analyze=False, fmt="auto", timeout_s=60):
        return ExplainResult(fmt="text", plan="fake plan", analyzed=analyze)

    def list_extensions(self) -> list[dict[str, Any]]:
        return []

    # Phase 11 Safety Gate surface (unused by reverse-engineer; stubbed for ABC).
    def get_table_presence_stats(self) -> list[TablePresenceStats]:
        return []

    # Phase 10 CD Foundation surface (unused by reverse-engineer; stubbed for ABC).
    def get_schema_version(self, schema_name: str) -> str | None:  # noqa: ARG002
        return getattr(self, "_schema_version", None)

    def record_schema_version(self, schema_name: str, version: str, source: str) -> None:  # noqa: ARG002
        pass

    def get_script_history(self, schema_name: str, script_name: str, script_type: str):  # noqa: ARG002
        return None

    def record_script_execution(self, schema_name, record, deploy_version, deploy_source):  # noqa: ARG002
        pass


def _cfg() -> ConnectionConfig:
    return ConnectionConfig(
        host="localhost", port=5432, database="mydb", username="u", password="p", type="postgres"
    )


def test_service_runs_full_flow(tmp_path) -> None:
    adapter = FakeAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    progress_log: list[tuple[str, int, int]] = []
    out = service.run(_cfg(), tmp_path, progress=lambda m, c, t: progress_log.append((m, c, t)))

    assert adapter.connected and adapter.disconnected
    # per-database subdir created
    assert (out / "bookings" / "tables" / "table aircrafts.sql").is_file()
    # progress emitted with growing counter, ends at total
    assert progress_log[0][2] == 4
    assert progress_log[-1] == ("Готово", 4, 4)
    assert out == tmp_path / "mydb"
    # Phase 9: a whole-DB manifest is written to the codebase root.
    from db_project_manager.infrastructure.config.codebase_manifest import read_manifest

    manifest = read_manifest(out)
    assert manifest.db_type == "postgres"
    assert manifest.database == "mydb"


def test_service_wraps_database_error(tmp_path) -> None:
    adapter = FakeAdapter(fail=True)
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    with pytest.raises(ReverseEngineerError, match="connection refused"):
        service.run(_cfg(), tmp_path)


def test_service_disconnects_on_error(tmp_path) -> None:
    adapter = FakeAdapter(fail=True)
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    with pytest.raises(ReverseEngineerError):
        service.run(_cfg(), tmp_path)
    # disconnect is still called in the finally block
    assert adapter.disconnected


def test_service_no_progress_callback(tmp_path) -> None:
    adapter = FakeAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)
    # Must not raise when progress is None.
    out = service.run(_cfg(), tmp_path, progress=None)
    assert out.is_dir()


def test_qualify_refs_hook_invoked_after_generation(tmp_path) -> None:
    """When a qualify_refs_service is wired, it runs after generation and bumps
    the progress total from 4 to 5."""
    adapter = FakeAdapter()
    runs: list[Path] = []

    class _StubQualify:
        def run(self, codebase_dir: Path, *, dry_run: bool = False) -> None:  # noqa: ARG002
            runs.append(Path(codebase_dir))

    service = ReverseEngineerService(
        adapter_factory=lambda _cfg: adapter,
        qualify_refs_service=_StubQualify(),  # type: ignore[arg-type]
    )

    progress_log: list[tuple[str, int, int]] = []
    out = service.run(_cfg(), tmp_path, progress=lambda m, c, t: progress_log.append((m, c, t)))

    assert runs and runs[0] == out
    # Total is now 5 (4 base + 1 qualify step).
    assert progress_log[0][2] == 5
    assert progress_log[-1] == ("Готово", 5, 5)
    assert any("Квалификация" in m for m, _, _ in progress_log)


def test_qualify_refs_error_does_not_fail_reverse(tmp_path) -> None:
    """A qualify-refs failure is swallowed — reverse still returns successfully."""
    adapter = FakeAdapter()

    class _BoomQualify:
        def run(self, codebase_dir: Path, *, dry_run: bool = False) -> None:  # noqa: ARG002
            raise RuntimeError("boom")

    service = ReverseEngineerService(
        adapter_factory=lambda _cfg: adapter,
        qualify_refs_service=_BoomQualify(),  # type: ignore[arg-type]
    )
    out = service.run(_cfg(), tmp_path)
    assert out.is_dir()


# ------------------------------------------- Phase 10 S6: __deploy seed/sync


def _service_with(adapter: FakeAdapter, **kwargs) -> ReverseEngineerService:
    return ReverseEngineerService(adapter_factory=lambda _cfg: adapter, **kwargs)


def test_re_without_deploy_seeds_three_tables(tmp_path) -> None:
    """Sample structure has no __deploy → RE seeds schema + 3 tables from canonical."""
    adapter = FakeAdapter()
    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)

    deploy_tables = out / "__deploy" / "tables"
    assert (deploy_tables / "schema_version.sql").is_file()
    assert (deploy_tables / "script_history.sql").is_file()
    assert (deploy_tables / "script_audit_log.sql").is_file()
    # Schema creation file too.
    assert (out / "__deploy" / "schema __deploy.sql").is_file()


def test_re_seed_files_carry_immutable_marker(tmp_path) -> None:
    """Seeded __deploy files must have project.immutable: true in autodoc."""
    from db_project_manager.infrastructure.sql.autodoc import extract_header

    adapter = FakeAdapter()
    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)

    for name in ("schema_version", "script_history", "script_audit_log"):
        body = (out / "__deploy" / "tables" / f"{name}.sql").read_text(encoding="utf-8")
        meta = extract_header(body)
        assert meta is not None, f"missing autodoc in seeded {name}.sql"
        assert meta["project"].get("immutable") is True


def test_re_seed_matches_canonical_ddl(tmp_path) -> None:
    """The seeded __deploy must pass canonical validation with zero warnings."""
    from db_project_manager.infrastructure.deploy.canonical_ddl import validate_deploy_ddl

    adapter = FakeAdapter()
    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)

    warnings = validate_deploy_ddl(out)
    assert warnings == [], f"seeded DDL differs from canonical: {warnings}"


def test_re_without_deploy_seeds_calver_source_version(tmp_path) -> None:
    """No __deploy in DB, no existing manifest → source_version = calver_seed."""
    from db_project_manager.domain.deploy import CALVER_RE
    from db_project_manager.infrastructure.config.codebase_manifest import read_manifest

    adapter = FakeAdapter()
    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)
    manifest = read_manifest(out)
    assert CALVER_RE.match(manifest.source_version)
    assert manifest.source_version.endswith(".01")  # first release of the day


def test_re_without_deploy_preserves_existing_source_version(tmp_path) -> None:
    """Re-RE without __deploy keeps the previously-seeded source_version."""
    from db_project_manager.infrastructure.config.codebase_manifest import (
        CodebaseManifest,
        write_manifest,
        read_manifest,
    )

    adapter = FakeAdapter()
    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)
    # First RE seeded something like 2026.XX.XX.01; override with a known older value.
    write_manifest(
        CodebaseManifest(
            db_type="postgres",
            database="mydb",
            generated_at="2026-07-29T00:00:00+00:00",
            source_version="2026.07.29.05",
        ),
        out,
    )
    # Second RE on the same target dir — must NOT overwrite 2026.07.29.05 with a fresh seed.
    service.run(_cfg(), tmp_path)
    manifest = read_manifest(out)
    assert manifest.source_version == "2026.07.29.05"


def test_re_with_deploy_syncs_source_version(tmp_path) -> None:
    """DB has __deploy with a recorded version → manifest.source_version mirrors it."""
    from db_project_manager.infrastructure.config.codebase_manifest import read_manifest

    adapter = FakeAdapter()
    adapter._schema_version = "2026.08.10.05"
    # Pretend __deploy is in the DB by patching structure (sync uses adapter.get_schema_version
    # whenever the schema is present; we don't need the rendered files for this assertion).
    structure = adapter._structure
    structure["schemas"].append({"name": "__deploy"})

    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)
    manifest = read_manifest(out)
    assert manifest.source_version == "2026.08.10.05"


def test_re_with_deploy_empty_schema_version_falls_back_to_seed(tmp_path) -> None:
    """DB has __deploy but schema_version is empty → seed + warning, calver_seed used."""
    from db_project_manager.domain.deploy import CALVER_RE
    from db_project_manager.infrastructure.config.codebase_manifest import read_manifest

    adapter = FakeAdapter()
    adapter._schema_version = None  # empty schema_version
    adapter._structure["schemas"].append({"name": "__deploy"})

    service = _service_with(adapter)
    out = service.run(_cfg(), tmp_path)
    manifest = read_manifest(out)
    assert CALVER_RE.match(manifest.source_version)


def test_re_custom_service_schema_name(tmp_path) -> None:
    """service_schema='my_deploy' → files written under my_deploy/, not __deploy/."""
    adapter = FakeAdapter()
    service = _service_with(adapter, service_schema="my_deploy")
    out = service.run(_cfg(), tmp_path)

    assert (out / "my_deploy" / "tables" / "schema_version.sql").is_file()
    assert not (out / "__deploy").is_dir()


# --- schema filter (task 20261209_001) -------------------------------------


class _RecordingAdapter(FakeAdapter):
    """FakeAdapter that remembers the config it was connected with."""

    supports_schema_filter = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.connected_cfg: ConnectionConfig | None = None

    def connect(self, cfg: ConnectionConfig) -> None:
        self.connected_cfg = cfg
        super().connect(cfg)


def test_schemas_filter_reaches_adapter_options(tmp_path) -> None:
    adapter = _RecordingAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    service.run(_cfg(), tmp_path, schemas="A, B*")

    assert adapter.connected_cfg is not None
    assert adapter.connected_cfg.options["schemas"] == "A, B*"


def test_schemas_filter_does_not_mutate_caller_config(tmp_path) -> None:
    adapter = _RecordingAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)
    cfg = _cfg()

    service.run(cfg, tmp_path, schemas="A")

    assert "schemas" not in cfg.options


def test_schemas_filter_unsupported_adapter_refused(tmp_path) -> None:
    adapter = FakeAdapter()  # no supports_schema_filter — PG/GP/CH behaviour
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    with pytest.raises(ReverseEngineerError, match="Фильтр схем не поддерживается"):
        service.run(_cfg(), tmp_path, schemas="A")
    assert not adapter.connected


def test_schemas_blank_is_noop(tmp_path) -> None:
    adapter = _RecordingAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    service.run(_cfg(), tmp_path, schemas="   ")

    assert adapter.connected_cfg is not None
    assert "schemas" not in adapter.connected_cfg.options


def test_read_only_connection_allows_reverse_engineer(tmp_path) -> None:
    """RE reads only — the read_only flag must not block it."""
    adapter = _RecordingAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)

    out = service.run(_cfg().model_copy(update={"read_only": True}), tmp_path)

    assert (out / "dbpm.manifest.json").is_file()


# --- symbol: GUI «Выбрать…» schema picker loader ---------------------------


class _SchemaListAdapter(_RecordingAdapter):
    """RecordingAdapter with a fixed schema list."""

    def __init__(self, names: list[str]) -> None:
        super().__init__()
        self._names = names

    def list_schema_names(self) -> list[str]:
        return self._names


def test_fetch_schema_names_reads_and_disconnects() -> None:
    adapter = _SchemaListAdapter(["B", "A"])

    names = fetch_schema_names(_cfg(), adapter_factory=lambda _cfg: adapter)

    assert names == ["B", "A"]
    assert adapter.connected and adapter.disconnected


def test_fetch_schema_names_unsupported_engine() -> None:
    adapter = FakeAdapter()  # no supports_schema_filter
    with pytest.raises(ReverseEngineerError, match="фильтром схем"):
        fetch_schema_names(_cfg(), adapter_factory=lambda _cfg: adapter)
    assert not adapter.connected


def test_fetch_schema_names_wraps_connect_error_and_disconnects() -> None:
    adapter = _SchemaListAdapter([])
    adapter._fail = True
    with pytest.raises(ReverseEngineerError, match="connection refused"):
        fetch_schema_names(_cfg(), adapter_factory=lambda _cfg: adapter)
    assert adapter.disconnected


def test_detail_callback_reaches_adapter(tmp_path) -> None:
    """The service wires the GUI detail callback into the adapter's reporter."""

    class _DetailAdapter(_RecordingAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.progress_callback = None

        def set_structure_progress(self, callback) -> None:
            self.progress_callback = callback

    adapter = _DetailAdapter()
    service = ReverseEngineerService(adapter_factory=lambda _cfg: adapter)
    seen: list[str] = []

    service.run(_cfg(), tmp_path, detail=seen.append)

    assert adapter.progress_callback is not None
    adapter.progress_callback("Snowflake: CORE — прочитано 10 объектов")
    assert seen == ["Snowflake: CORE — прочитано 10 объектов"]
