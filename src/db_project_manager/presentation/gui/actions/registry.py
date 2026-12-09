"""Declarative registry of GUI actions (the dropdown content).

Adding a new action = appending one ActionSpec here (+ settings model, dialog,
worker, build_cli). MainWindow and ActionPanelWidget stay unchanged.

Factories are lazy: dialogs/workers are imported inside the factory functions
so this module can be imported in unit tests without instantiating Qt widgets.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel
from PySide6.QtWidgets import QDialog, QWidget
from PySide6.QtCore import QRunnable

from db_project_manager.infrastructure.config.connection_store import ConnectionStore
from db_project_manager.infrastructure.database.base import (
    CAP_DEPLOY,
    CAP_INIT_SERVICE_SCHEMA,
    CAP_RESET,
)

from db_project_manager.presentation.gui.actions.cli import (
    build_cli_compare,
    build_cli_deploy_analyze,
    build_cli_deploy_apply,
    build_cli_deploy_init_service_schema,
    build_cli_deploy_plan,
    build_cli_deploy_reset,
    build_cli_deploy_validate,
    build_cli_graph_prepare,
    build_cli_reverse_engineer,
    build_cli_yaml_apply,
    build_cli_yaml_generate,
)
from db_project_manager.presentation.gui.actions.models import (
    CompareSettings,
    DeployAnalyzeSettings,
    DeployApplySettings,
    DeployInitServiceSchemaSettings,
    DeployResetSettings,
    DeployValidateSettings,
    GraphPrepareSettings,
    ReverseEngineerSettings,
    YamlApplySettings,
    YamlGenerateSettings,
)


@dataclass(frozen=True)
class ActionSpec:
    """One executable GUI action."""

    action_id: str
    title: str
    settings_model: type[BaseModel]
    # (store, settings, parent) -> configured modal dialog ("Настроить…")
    make_dialog: Callable[[ConnectionStore, BaseModel, QWidget | None], QDialog]
    # (store, settings) -> runnable for "Выполнить"
    make_worker: Callable[[ConnectionStore, BaseModel], QRunnable]
    # (settings, store) -> CLI command string for "Копировать CLI"
    build_cli: Callable[[BaseModel, ConnectionStore], str]
    # Settings fields that must be non-empty before "Выполнить"
    required_fields: tuple[str, ...]
    #: Engine capability this action needs (task 20261209_002). None = every
    #: engine may run it. Checked before the worker starts, without connecting.
    capability: str | None = None
    #: User-facing action name for the capability warning ("deploy apply").
    capability_action: str = ""
    #: Settings field holding the connection name (checked against capability).
    connection_field: str = ""


def _make_reverse_engineer_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import ReverseEngineerDialog

    return ReverseEngineerDialog(store, settings, parent)


def _make_deploy_validate_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import DeployValidateDialog

    return DeployValidateDialog(store, settings, parent)


def _make_graph_prepare_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import GraphPrepareDialog

    return GraphPrepareDialog(store, settings, parent)


def _make_deploy_analyze_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import DeployAnalyzeDialog

    return DeployAnalyzeDialog(store, settings, parent)


def _make_compare_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import CompareDialog

    return CompareDialog(store, settings, parent)


def _make_reverse_engineer_worker(store, settings: ReverseEngineerSettings):
    from db_project_manager.presentation.gui.widgets.workers import ReverseEngineerWorker

    return ReverseEngineerWorker(
        store.load_by_name(settings.connection), settings.output_dir, schemas=settings.schemas
    )


def _make_deploy_validate_worker(store, settings: DeployValidateSettings):
    from db_project_manager.presentation.gui.widgets.workers import DeployValidateWorker

    return DeployValidateWorker(
        store.load_by_name(settings.connection),
        settings.codebase_dir,
        prefix=settings.prefix or None,
        keep_db=settings.keep_db,
        continue_on_error=settings.continue_on_error,
    )


def _make_graph_prepare_worker(store, settings: GraphPrepareSettings):
    del store  # graph actions do not use a connection
    from db_project_manager.presentation.gui.widgets.workers import GraphBuildWorker

    return GraphBuildWorker(
        settings.codebase_dir,
        fmt=settings.format,
        validate=settings.validate_graph,
        output_dir=settings.output_dir or None,
    )


def _make_deploy_analyze_worker(store, settings: DeployAnalyzeSettings):
    from db_project_manager.presentation.gui.widgets.workers import DeployAnalyzeWorker

    return DeployAnalyzeWorker(
        store.load_by_name(settings.target_connection),
        settings.codebase_dir,
        settings.output_dir,
    )


def _side_spec(label: str, connection: str, dir_: str, store: ConnectionStore):
    """Build a compare SideSpec from XOR fields.

    Exactly one of ``connection`` / ``dir_`` must be set; raises ValueError
    otherwise (both set → ambiguous, neither → not configured). The ValueError
    propagates from ``make_worker`` and is surfaced by MainWindow.
    """
    from db_project_manager.application.compare_service import SideSpec
    from db_project_manager.domain.diff import SnapshotSourceKind

    if connection and dir_:
        raise ValueError(
            f"На сторону {label} указаны и подключение, и каталог — выберите одно."
        )
    if connection:
        return SideSpec(
            SnapshotSourceKind.DB,
            str(store.path_for(connection)),
            conn_cfg=store.load_by_name(connection),
        )
    if dir_:
        return SideSpec(SnapshotSourceKind.DIR, dir_)
    raise ValueError(f"Сторона {label} не настроена: укажите подключение или каталог.")


def _make_compare_worker(store, settings: CompareSettings):
    from db_project_manager.presentation.gui.widgets.workers import CompareWorker

    return CompareWorker(
        _side_spec("source", settings.source_connection, settings.source_dir, store),
        _side_spec("target", settings.target_connection, settings.target_dir, store),
        settings.output_dir,
        keep_model_dir=settings.keep_model_dir,
    )


def _make_yaml_generate_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import YamlGenerateDialog

    return YamlGenerateDialog(store, settings, parent)


def _make_yaml_apply_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import YamlApplyDialog

    return YamlApplyDialog(store, settings, parent)


def _make_yaml_generate_worker(store, settings: YamlGenerateSettings):
    del store  # yaml generate does not use connections
    from db_project_manager.presentation.gui.widgets.workers import YamlGenerateWorker

    return YamlGenerateWorker(
        settings.source_dir,
        settings.db_type,
        settings.output_file,
        source_version=settings.source_version,
    )


def _make_yaml_apply_worker(store, settings: YamlApplySettings):
    del store  # yaml apply does not use connections
    from db_project_manager.presentation.gui.widgets.workers import YamlApplyWorker

    from db_project_manager.infrastructure.config.app_config import load_cfg

    return YamlApplyWorker(
        settings.yaml_file,
        settings.target_db_type,
        settings.output_dir,
        service_schema=load_cfg(None).deploy.service_schema,
        convert_external_to_tables=settings.convert_external_to_tables,
    )


def _make_deploy_plan_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import DeployPlanDialog

    return DeployPlanDialog(store, settings, parent)


def _make_deploy_apply_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import DeployApplyDialog

    return DeployApplyDialog(store, settings, parent)


def _make_deploy_plan_worker(store, settings: DeployApplySettings):
    from db_project_manager.presentation.gui.widgets.workers import DeployPlanWorker

    return DeployPlanWorker(
        store.load_by_name(settings.target_connection),
        settings.codebase_dir,
        settings.output_dir,
        include_drops=settings.include_drops,
    )


def _make_deploy_apply_worker(store, settings: DeployApplySettings):
    from db_project_manager.presentation.gui.widgets.workers import DeployApplyWorker

    return DeployApplyWorker(
        store.load_by_name(settings.target_connection),
        settings.codebase_dir,
        settings.output_dir,
        include_drops=settings.include_drops,
        no_rehearsal=settings.no_rehearsal,
        keep_rehearsal_db=settings.keep_rehearsal_db,
    )


def _make_deploy_init_service_schema_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import (
        DeployInitServiceSchemaDialog,
    )

    return DeployInitServiceSchemaDialog(store, settings, parent)


def _make_deploy_init_service_schema_worker(store, settings: DeployInitServiceSchemaSettings):
    from db_project_manager.presentation.gui.widgets.workers import (
        DeployInitServiceSchemaWorker,
    )

    return DeployInitServiceSchemaWorker(
        store.load_by_name(settings.target_connection),
    )


def _make_deploy_reset_dialog(store, settings, parent):
    from db_project_manager.presentation.gui.actions.dialogs import DeployResetDialog

    return DeployResetDialog(store, settings, parent)


def _make_deploy_reset_worker(store, settings: DeployResetSettings):
    from db_project_manager.presentation.gui.widgets.workers import DeployResetWorker

    return DeployResetWorker(
        store.load_by_name(settings.target_connection),
        settings.codebase_dir,
        settings.output_dir,
        dry_run=settings.dry_run,
    )


ACTIONS: list[ActionSpec] = [
    ActionSpec(
        action_id="reverse_engineer",
        title="Создать проект базы по подключению",
        settings_model=ReverseEngineerSettings,
        make_dialog=_make_reverse_engineer_dialog,
        make_worker=_make_reverse_engineer_worker,
        build_cli=build_cli_reverse_engineer,
        required_fields=("connection", "output_dir"),
    ),
    ActionSpec(
        action_id="deploy_validate",
        title="Выполнить тестовый деплой из проекта базы",
        settings_model=DeployValidateSettings,
        make_dialog=_make_deploy_validate_dialog,
        make_worker=_make_deploy_validate_worker,
        build_cli=build_cli_deploy_validate,
        required_fields=("codebase_dir", "connection"),
        capability=CAP_DEPLOY,
        capability_action="deploy validate",
        connection_field="connection",
    ),
    ActionSpec(
        action_id="deploy_analyze",
        title="Safety gate: проанализировать деплой на существующую БД (dry-run)",
        settings_model=DeployAnalyzeSettings,
        make_dialog=_make_deploy_analyze_dialog,
        make_worker=_make_deploy_analyze_worker,
        build_cli=build_cli_deploy_analyze,
        required_fields=("codebase_dir", "target_connection", "output_dir"),
    ),
    ActionSpec(
        action_id="graph_prepare",
        title="Подготовить граф для просмотра в Gephi",
        settings_model=GraphPrepareSettings,
        make_dialog=_make_graph_prepare_dialog,
        make_worker=_make_graph_prepare_worker,
        build_cli=build_cli_graph_prepare,
        required_fields=("codebase_dir",),
    ),
    ActionSpec(
        action_id="compare",
        title="Сравнить состояния (БД или каталог reverse-engineer)",
        settings_model=CompareSettings,
        make_dialog=_make_compare_dialog,
        make_worker=_make_compare_worker,
        build_cli=build_cli_compare,
        required_fields=("output_dir",),
    ),
    ActionSpec(
        action_id="yaml_generate",
        title="YAML: сгенерировать из каталога SQL (GP/PG → YAML)",
        settings_model=YamlGenerateSettings,
        make_dialog=_make_yaml_generate_dialog,
        make_worker=_make_yaml_generate_worker,
        build_cli=build_cli_yaml_generate,
        required_fields=("source_dir", "output_file"),
    ),
    ActionSpec(
        action_id="yaml_apply",
        title="YAML: применить к каталогу (YAML → GP/PG codebase)",
        settings_model=YamlApplySettings,
        make_dialog=_make_yaml_apply_dialog,
        make_worker=_make_yaml_apply_worker,
        build_cli=build_cli_yaml_apply,
        required_fields=("yaml_file", "output_dir"),
    ),
    ActionSpec(
        action_id="deploy_plan",
        title="Сформировать план деплоя на существующую БД (dry-run)",
        settings_model=DeployApplySettings,
        make_dialog=_make_deploy_plan_dialog,
        make_worker=_make_deploy_plan_worker,
        build_cli=build_cli_deploy_plan,
        required_fields=("codebase_dir", "target_connection", "output_dir"),
        capability=CAP_DEPLOY,
        capability_action="deploy plan",
        connection_field="target_connection",
    ),
    ActionSpec(
        action_id="deploy_apply",
        title="Применить деплой к существующей БД (мутирует данные)",
        settings_model=DeployApplySettings,
        make_dialog=_make_deploy_apply_dialog,
        make_worker=_make_deploy_apply_worker,
        build_cli=build_cli_deploy_apply,
        required_fields=("codebase_dir", "target_connection", "output_dir"),
        capability=CAP_DEPLOY,
        capability_action="deploy apply",
        connection_field="target_connection",
    ),
    ActionSpec(
        action_id="deploy_init_service_schema",
        title="Инициализировать __deploy на целевой БД (idempotent bootstrap)",
        settings_model=DeployInitServiceSchemaSettings,
        make_dialog=_make_deploy_init_service_schema_dialog,
        make_worker=_make_deploy_init_service_schema_worker,
        build_cli=build_cli_deploy_init_service_schema,
        required_fields=("target_connection",),
        capability=CAP_INIT_SERVICE_SCHEMA,
        capability_action="deploy init-service-schema",
        connection_field="target_connection",
    ),
    ActionSpec(
        action_id="deploy_reset",
        title="Сбросить пользовательские схемы БД (deploy reset, деструктивно)",
        settings_model=DeployResetSettings,
        make_dialog=_make_deploy_reset_dialog,
        make_worker=_make_deploy_reset_worker,
        build_cli=build_cli_deploy_reset,
        required_fields=("codebase_dir", "target_connection", "output_dir"),
        capability=CAP_RESET,
        capability_action="deploy reset",
        connection_field="target_connection",
    ),
]


def get_action(action_id: str) -> ActionSpec:
    """Look up an action spec by id."""
    for spec in ACTIONS:
        if spec.action_id == action_id:
            return spec
    raise KeyError(f"Неизвестное действие: {action_id!r}")
