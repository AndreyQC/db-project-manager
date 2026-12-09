"""CLI entry point (typer).

Layout:
    db-pm reverse-engineer --connection-file <conn.yaml> --output <dir>
    db-pm graph     build|export|show|validate  --dir <dir> [...]
    db-pm deploy    validate                    --dir <dir> --connection-file <conn.yaml> [...]
    db-pm deploy    analyze                     --dir <dir> --target-connection-file <conn.yaml> [...]
    db-pm deploy    plan                        --dir <dir> --target-connection-file <conn.yaml> [...]
    db-pm deploy    apply                       --dir <dir> --target-connection-file <conn.yaml> [...]
    db-pm deploy    reset                       --dir <dir> --target-connection-file <conn.yaml> [...]
    db-pm crypto    keygen|encrypt              (секреты для connections/*.yaml)
    db-pm profile   <connection> --tables ...   (профайлинг таблиц, Phase 20)

Connection management (create/edit) is UI-only; the CLI consumes a connection
file produced in the GUI (see roadmap §8).
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Optional

import typer

from db_project_manager.application.capabilities import CapabilityError
from db_project_manager.application.deploy_apply_service import (
    DeployApplyError,
    DeployApplyRejected,
    DeployApplyService,
)
from db_project_manager.application.deploy_service import (
    DeployPermissionError,
    DeployValidateService,
)
from db_project_manager.application.graph_service import BuildGraphService
from db_project_manager.application.profiling_service import ProfilingError, ProfilingService
from db_project_manager.application.safety_gate_service import (
    SafetyGateError,
    SafetyGateService,
)
from db_project_manager.application.service_schema_initializer import (
    ServiceSchemaInitializer,
    ServiceSchemaInitializerError,
)
from db_project_manager.application.reverse_engineer import (
    ReverseEngineerError,
    build_default_service,
)
from db_project_manager.application.schema_reset_service import (
    SchemaResetError,
    SchemaResetRejected,
    SchemaResetService,
)
from db_project_manager.domain.graph import CycleError
from db_project_manager.infrastructure.config.app_config import load_cfg
from db_project_manager.infrastructure.config.codebase_manifest import (
    MANIFEST_FILENAME,
    ManifestError,
    read_manifest,
)
from db_project_manager.infrastructure.config.connection_store import (
    ConnectionStore,
    ConnectionStoreError,
)
from db_project_manager.infrastructure.crypto.crypto_util import (
    generate_fernet_key,
    get_encrypted_text,
)
from db_project_manager.infrastructure.files.run_naming import create_run_dir
from db_project_manager.infrastructure.deploy.safety_report import rows_phrase
from db_project_manager.infrastructure.graph import graph_store
from db_project_manager.infrastructure.graph.export import export_graph
from db_project_manager.infrastructure.logging_setup import configure as configure_logging
from db_project_manager.infrastructure.params import UnresolvedParamError

app = typer.Typer(no_args_is_help=True, add_completion=False, help="DB Project Manager CLI.")
graph_app = typer.Typer(no_args_is_help=True, help="Граф зависимостей кодовой базы.")
deploy_app = typer.Typer(no_args_is_help=True, help="Деплой кодовой базы в базу данных.")
compare_app = typer.Typer(no_args_is_help=True, help="Сравнение состояния БД и кодовой базы.")
yaml_app = typer.Typer(no_args_is_help=True, help="YAML project: generate from directory or apply to target.")
crypto_app = typer.Typer(no_args_is_help=True, help="Шифрование секретов (Fernet, формат crypto__ENV__токен).")
app.add_typer(graph_app, name="graph")
app.add_typer(deploy_app, name="deploy")
app.add_typer(compare_app, name="compare")
app.add_typer(yaml_app, name="yaml")
app.add_typer(crypto_app, name="crypto")


@app.callback()
def _main() -> None:
    """DB Project Manager — work with database structure from the command line."""


def _load_connection(connection_file: Path) -> object:
    """Load a ConnectionConfig from file or exit with a clear message."""
    store = ConnectionStore()
    try:
        return store.load(connection_file)
    except ConnectionStoreError as e:
        typer.secho(f"Ошибка загрузки подключения: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e


def _parse_cli_params(items: list[str] | None) -> dict[str, str]:
    """Разобрать повторяемый ``--param name=value`` в словарь.

    Значение может содержать ``=`` — режем по первому. Пустое значение
    допустимо (``--param x=`` → пустая строка).
    """
    result: dict[str, str] = {}
    for item in items or []:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            raise typer.BadParameter(
                f"Ожидался формат --param name=value, получено: {item!r}"
            )
        result[name.strip()] = value
    return result


def _merge_deploy_params(conn_cfg: object, cli_items: list[str] | None) -> dict[str, str]:
    """Переопределения деплоя: ``params:`` подключения < ``--param`` CLI.

    База (``dbpm.params.yaml`` кодовой базы) подмешивается дальше по цепочке —
    в effective_params внутри сервисов.
    """
    overrides: dict[str, str] = dict(getattr(conn_cfg, "params", None) or {})
    overrides.update(_parse_cli_params(cli_items))
    return overrides


#: Повторяемая опция параметров подстановки (20261027_001).
_PARAM_OPTION = Annotated[
    Optional[list[str]],
    typer.Option(
        "--param",
        help="Параметр подстановки {{name}}=значение (повторяемый). Приоритет: "
        "--param > params: подключения > dbpm.params.yaml кодовой базы.",
    ),
]


_NO_RUN_SUBDIR_OPTION = Annotated[
    bool,
    typer.Option(
        "--no-run-subdir",
        help="Писать отчёты прямо в --output-dir (плоская раскладка), "
        "без уникального подкаталога прогона.",
    ),
]


# --- profile (Phase 20) ---


def _safe_path_part(name: str) -> str:
    """Имя подключения/схемы/таблицы → безопасный фрагмент пути."""
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", name) or "_"


def _make_cli_password_prompt() -> Callable[[str, str], str]:
    """Промпт пароля для CLI: env-ключ недоступен, секрет — только в памяти.

    Реальный терминал (tty) — getpass с отключённым эхом; конвейер/файл
    (автоматизация) — чтение строки из stdin. Прямо getpass нельзя: в
    portable-бандле без консоли win_getpass уходит в msvcrt и блокируется
    (читает консоль, а не stdin). Введённый пароль кэшируется по имени
    env-ключа: конфиг подключения грузится дважды (гейт + connect), и
    несколько подключений на одном ключе должны спрашивать пароль один раз.
    """
    cache: dict[str, str] = {}

    def prompt(env_var: str, description: str) -> str:
        if env_var in cache:
            return cache[env_var]
        import getpass
        import sys

        typer.echo(f"! env-ключ {env_var} недоступен — {description}")
        if sys.stdin is not None and sys.stdin.isatty():
            answer = getpass.getpass("Пароль (скрытый ввод): ")
        else:
            typer.echo("(stdin не терминал — пароль читается из потока, эхо включено)")
            answer = sys.stdin.readline() if sys.stdin is not None else ""
            answer = answer.rstrip("\r\n")
            if not answer:
                typer.secho("Ошибка: пароль не передан", fg=typer.colors.RED, err=True)
                raise typer.Exit(code=2)
        cache[env_var] = answer
        return answer

    return prompt


@app.command("profile")
def profile(
    connection: Annotated[
        str,
        typer.Argument(help="Имя подключения из каталога connections/ (как в GUI/MCP)."),
    ],
    tables: Annotated[
        str,
        typer.Option(
            "--tables",
            help="Квалифицированные имена таблиц через запятую: schema.table,schema2.table2 "
            '(допустимы "квотированные" идентификаторы)',
        ),
    ],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", help="Каталог отчётов (по умолчанию reports/)."),
    ] = None,
    connections_dir: Annotated[
        Path,
        typer.Option("--connections-dir", help="Каталог подключений (по умолчанию connections/)."),
    ] = Path("connections"),
) -> None:
    """Профайлинг таблиц: JSON-профили в reports/<connection>/ (Phase 20).

    Только read-only агрегаты (ANALYZE не запускается); таблицы выше порога
    pg_total_relation_size считаются по сэмплу. Требует блока
    profiling: enabled=true в файле подключения. Если env-ключ расшифровки
    недоступен — пароль запрашивается интерактивно (скрытый ввод).
    """
    configure_logging()
    table_names = [part.strip() for part in tables.split(",") if part.strip()]
    if not table_names:
        typer.secho("Ошибка: --tables пуст (пример: --tables public.bookings,app.orders)", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    service = ProfilingService(
        connections_dir=str(connections_dir),
        password_prompt=_make_cli_password_prompt(),
    )
    try:
        profiles = service.profile_tables(connection, table_names)
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except ProfilingError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except ConnectionStoreError as e:
        typer.secho(f"Ошибка загрузки подключения: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    out_dir = (output if output is not None else Path("reports")) / _safe_path_part(connection)
    out_dir.mkdir(parents=True, exist_ok=True)
    for tp in profiles:
        target = out_dir / f"{_safe_path_part(tp.schema_name)}.{_safe_path_part(tp.table_name)}.json"
        target.write_text(json.dumps(tp.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
        size = f"{tp.size_bytes / 1048576:.1f} MB" if tp.size_bytes else "n/a"
        typer.echo(
            f"✓ {tp.schema_name}.{tp.table_name}: строк={tp.row_count}, размер={size}, "
            f"сэмпл={'да' if tp.sampled else 'нет'}, предупреждений={len(tp.warnings)}"
        )
        for warning in tp.warnings:
            typer.echo(f"  ! {warning}")
        typer.secho(f"  → {target}", fg=typer.colors.CYAN)
    typer.secho(f"Готово: {len(profiles)} профил(я) → {out_dir}", fg=typer.colors.GREEN)


# --- reverse-engineer (Phase 1) ---


@app.command("reverse-engineer")
def reverse_engineer(
    connection_file: Annotated[
        Path,
        typer.Option("--connection-file", help="Path to a connection YAML file (created via GUI)."),
    ],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Output directory. Defaults to config paths.default_output_dir."),
    ] = None,
    schemas: Annotated[
        Optional[str],
        typer.Option(
            "--schemas",
            help=(
                "Только эти схемы: имена и маски * / ? через запятую (без учёта регистра). "
                "Поддерживается Snowflake; для остальных СУБД — отказ до подключения."
            ),
        ),
    ] = None,
    config: Annotated[
        Optional[Path],
        typer.Option("--config", help="Path to config.yaml. Defaults to ./config.yaml if present."),
    ] = None,
) -> None:
    """Connect to a database and generate a tree of SQL files from its structure."""
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)

    out_dir = output if output is not None else Path(cfg.paths.default_output_dir)
    conn_cfg = _load_connection(connection_file)

    def progress(message: str, current: int, total: int) -> None:
        typer.echo(f"[{current}/{total}] {message}")

    service = build_default_service()
    try:
        result = service.run(conn_cfg, out_dir, progress=progress, schemas=schemas)
    except ReverseEngineerError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    typer.secho(f"✓ Скрипты сгенерированы в: {result}", fg=typer.colors.GREEN)


@app.command("qualify-refs")
def qualify_refs(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root (output of reverse-engineer).")],
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Only scan and report; do not modify files."),
    ] = False,
) -> None:
    """Qualify bare object references in codebase SQL files (Phase 6).

    Walks the codebase, finds bare references to known objects (functions,
    procedures, tables, views) and prefixes them with their schema so the
    generated DDL is deploy-safe regardless of search_path. Writes a
    ``_qualify_report.md`` to the codebase root with the changes and skips.
    """
    configure_logging()
    from db_project_manager.application.qualify_refs_service import (
        QualifyRefsError,
        QualifyRefsService,
    )

    service = QualifyRefsService()
    try:
        report = service.run(directory, dry_run=dry_run)
    except QualifyRefsError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    mode = "dry-run" if dry_run else "готово"
    typer.secho(
        f"✓ Qualify-refs {mode}: файлов просканировано={report.files_scanned}, "
        f"изменено={len(report.changes)}, ambiguous={len(report.ambiguous)}; "
        f"отчёт: {directory / '_qualify_report.md'}",
        fg=typer.colors.GREEN,
    )


# --- graph subapp ---


@graph_app.command("build")
def graph_build(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root to parse.")],
    param: _PARAM_OPTION = None,
) -> None:
    """Build the dependency graph and write it to <dir>/.dbm_graph/."""
    configure_logging()
    cli_params = _parse_cli_params(param)
    service = BuildGraphService()
    try:
        gdir = service.build_and_store(directory, params=cli_params)
        graph = service.build(directory, params=cli_params)
    except UnresolvedParamError as e:
        typer.secho(f"✗ Параметры подстановки: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    typer.secho(
        f"✓ Граф построен: вершин={len(graph.vertices)}, рёбер={len(graph.edges)}; "
        f"записан в {gdir}",
        fg=typer.colors.GREEN,
    )


@graph_app.command("export")
def graph_export(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root with .dbm_graph/.")],
    fmt: Annotated[str, typer.Option("--format", help="json|graphml|dot")],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Output file. Default: <dir>/.dbm_graph/graph.<fmt>"),
    ] = None,
) -> None:
    """Export the stored graph to a standard format."""
    try:
        graph = graph_store.read_graph(directory)
    except graph_store.GraphStoreError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    out_path = output or (graph_store.graph_dir_for(directory) / f"graph.{fmt.lower()}")
    try:
        export_graph(graph, fmt, out_path)
    except ValueError as e:
        typer.secho(str(e), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    typer.secho(f"✓ Экспорт графа: {out_path}", fg=typer.colors.GREEN)


@graph_app.command("show")
def graph_show(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root with .dbm_graph/.")],
    object_key: Annotated[str, typer.Option("--object", help="object_key to inspect.")],
) -> None:
    """Show dependencies and dependents of an object."""
    try:
        graph = graph_store.read_graph(directory)
    except graph_store.GraphStoreError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if object_key not in graph.vertices:
        typer.secho(f"Объект не найден: {object_key}", fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=2)

    deps = graph.get_dependencies(object_key)
    dependents = graph.get_dependents(object_key)
    typer.echo(f"Объект: {object_key}")
    typer.echo(f"Зависимости ({len(deps)}):")
    for e in sorted(deps, key=lambda x: x.destination_object_key):
        typer.echo(f"  -> {e.destination_object_key}  [{e.relation.value}/{e.action}]")
    typer.echo(f"Зависимые ({len(dependents)}):")
    for e in sorted(dependents, key=lambda x: x.source_object_key):
        typer.echo(f"  <- {e.source_object_key}  [{e.relation.value}/{e.action}]")


@graph_app.command("validate")
def graph_validate(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root with .dbm_graph/.")],
) -> None:
    """Check the stored graph for cycles and dangling references."""
    try:
        graph = graph_store.read_graph(directory)
    except graph_store.GraphStoreError as e:
        typer.secho(f"Ошибка: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    # Cycle check (re-runs toposort which raises on cycles).
    from db_project_manager.infrastructure.graph.topological_sort import topological_sort

    try:
        topological_sort(graph)
    except CycleError as e:
        typer.secho(f"✗ Циклы в графе: {', '.join(sorted(e.unresolved))}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    dangling = graph.dangling_edges()
    if dangling:
        typer.secho(f"✗ Висячие ссылки ({len(dangling)}):", fg=typer.colors.YELLOW)
        for e in dangling[:20]:
            typer.echo(f"  {e.source_object_key} -> {e.destination_object_key}")
        raise typer.Exit(code=1)

    typer.secho("✓ Граф валиден: циклов и висячих ссылок нет.", fg=typer.colors.GREEN)


# --- compare subapp (Phase 9) ---


def _resolve_side(
    label: str,
    dir_opt: Path | None,
    conn_opt: Path | None,
) -> object:
    """Resolve a comparison side into a SideSpec (DIR or DB).

    Exactly one of ``dir_opt`` / ``conn_opt`` must be set; otherwise exit code 2.
    Returns a :class:`SideSpec` (DB side carries a loaded ConnectionConfig).
    """
    from db_project_manager.application.compare_service import SideSpec
    from db_project_manager.domain.diff import SnapshotSourceKind

    if dir_opt is not None and conn_opt is not None:
        typer.secho(
            f"Укажите ровно один из --{label}-dir / --{label}-connection-file (не оба).",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=2)
    if dir_opt is None and conn_opt is None:
        typer.secho(
            f"Укажите один из --{label}-dir или --{label}-connection-file.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=2)

    if dir_opt is not None:
        if not dir_opt.is_dir():
            typer.secho(f"Каталог не существует: {dir_opt}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=2)
        return SideSpec(SnapshotSourceKind.DIR, str(dir_opt))

    # conn_opt is set — load the connection file.
    conn_cfg = _load_connection(conn_opt)
    return SideSpec(SnapshotSourceKind.DB, str(conn_opt), conn_cfg=conn_cfg)


@compare_app.command("run")
def compare_run(
    output_dir: Annotated[Path, typer.Option("--output-dir", help="Каталог для отчётов сравнения.")],
    source_dir: Annotated[Optional[Path], typer.Option("--source-dir", help="Каталог reverse-engineer (source).")] = None,
    source_connection_file: Annotated[
        Optional[Path], typer.Option("--source-connection-file", help="Подключение к БД (source).")
    ] = None,
    target_dir: Annotated[Optional[Path], typer.Option("--target-dir", help="Каталог reverse-engineer (target).")] = None,
    target_connection_file: Annotated[
        Optional[Path], typer.Option("--target-connection-file", help="Подключение к БД (target).")
    ] = None,
    keep_model_dir: Annotated[
        bool, typer.Option("--keep-model-dir", help="(устарело) Сохранить временный каталог RE; снапшот БД всегда копируется в run-каталог.")
    ] = False,
    no_run_subdir: _NO_RUN_SUBDIR_OPTION = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Путь к config.yaml.")] = None,
) -> None:
    """Сравнить два состояния (БД или каталог reverse-engineer) и записать отчёт."""
    from db_project_manager.application.compare_service import CompareError, CompareService

    load_cfg(config if config is not None else None)
    configure_logging()

    src = _resolve_side("source", source_dir, source_connection_file)
    tgt = _resolve_side("target", target_dir, target_connection_file)

    run_dir = create_run_dir(output_dir, enabled=not no_run_subdir)
    service = CompareService()

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        result = service.run(
            src, tgt, run_dir, keep_model_dir=keep_model_dir, progress=progress
        )
    except CompareError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    typer.secho(f"✓ Отчёт сравнения: {result}", fg=typer.colors.GREEN)


@compare_app.command("report")
def compare_report(
    from_path: Annotated[Path, typer.Option("--from", help="Путь к diff_report.json.")],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Куда писать diff_report.md. По умолчанию рядом с --from."),
    ] = None,
) -> None:
    """Сгенерировать markdown-отчёт из готового diff_report.json (офлайн, Phase 14).

    Читает уже существующий ``diff_report.json`` (результат ``db-pm compare run``) и
    пишет читаемый ``diff_report.md`` рядом. Не подключается к БД и не выполняет
    повторное сравнение — работает офлайн.
    """
    from pydantic import ValidationError

    from db_project_manager.infrastructure.diff.markdown_report import write_diff_markdown

    configure_logging()

    if not from_path.is_file():
        typer.secho(f"Файл не найден: {from_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    try:
        result = write_diff_markdown(from_path, output)
    except ValidationError as e:
        typer.secho(f"Не удалось разобрать diff_report.json: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except Exception as e:  # noqa: BLE001 — surface any I/O / parse failure as exit 2
        typer.secho(f"Ошибка генерации отчёта: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    typer.secho(f"✓ Markdown-отчёт: {result}", fg=typer.colors.GREEN)


# --- deploy subapp ---


@deploy_app.command("validate")
def deploy_validate(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root to deploy.")],
    connection_file: Annotated[Path, typer.Option("--connection-file", help="Server connection YAML.")],
    prefix: Annotated[
        Optional[str],
        typer.Option("--prefix", help="Temp-DB name prefix. Default: codebase dir name."),
    ] = None,
    db_name: Annotated[
        Optional[str],
        typer.Option("--db-name", help="Explicit temp DB name. If not set — generated from prefix+timestamp."),
    ] = None,
    keep_db: Annotated[bool, typer.Option("--keep-db", help="Keep the temp DB after deploy.")] = False,
    continue_on_error: Annotated[
        bool, typer.Option("--continue-on-error", help="Continue past late-object failures.")
    ] = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
    param: _PARAM_OPTION = None,
) -> None:
    """Validation deploy: build a temp DB on the server and deploy the codebase into it."""
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(connection_file)
    param_values = _merge_deploy_params(conn_cfg, param)

    service = DeployValidateService()

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        result = service.run(
            conn_cfg,
            directory,
            prefix=prefix,
            db_name=db_name,
            keep_db=keep_db,
            continue_on_error=continue_on_error,
            progress=progress,
            params=param_values,
        )
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except DeployPermissionError as e:
        typer.secho(f"✗ Нет прав: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except UnresolvedParamError as e:
        typer.secho(f"✗ Параметры подстановки: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except CycleError as e:
        typer.secho(f"✗ Граф содержит циклы: {', '.join(sorted(e.unresolved))}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=3) from e
    except ValueError as e:
        typer.secho(f"✗ Некорректное имя БД: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    if result.success:
        typer.secho(
            f"✓ Деплой успешен: база {result.db_name}, объектов {result.objects_done}/{result.objects_total}",
            fg=typer.colors.GREEN,
        )
    else:
        for err in result.errors:
            typer.secho(
                f"✗ [{err.object_type}] {err.object_name} ({err.source_file}): {err.error}",
                fg=typer.colors.RED,
                err=True,
            )
        typer.secho(
            f" Деплой завершился с ошибками: база {result.db_name}, "
            f"объектов {result.objects_done}/{result.objects_total}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)


@deploy_app.command("analyze")
def deploy_analyze(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root to analyze.")],
    target_connection_file: Annotated[
        Path,
        typer.Option(
            "--target-connection-file",
            help="Connection YAML of the EXISTING target DB (must hold data).",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Where to write safety_gate_report.{md,json}."),
    ],
    no_run_subdir: _NO_RUN_SUBDIR_OPTION = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
) -> None:
    """Safety gate (dry-run): analyze codebase vs the EXISTING target DB. Read-only.

    Compares the codebase against the live target database, estimates data
    presence for touched tables and matches them with pre-script coverage
    (project.covers). Nothing is applied to the target.

    Exit codes: 0 — clean; 1 — safety-gate violations; 2 — hard error.
    """
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(target_connection_file)

    run_dir = create_run_dir(output_dir, enabled=not no_run_subdir)
    service = SafetyGateService(service_schema=cfg.deploy.service_schema)

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        verdict = service.analyze(directory, conn_cfg, run_dir, progress=progress)
    except SafetyGateError as e:
        typer.secho(f"✗ Safety gate: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    md_path = run_dir / "safety_gate_report.md"
    ignored_note = (
        f" Игнорировано (build=false): {verdict.ignored_build_false}."
        if verdict.ignored_build_false
        else ""
    )
    if verdict.clean:
        typer.secho(
            f"✓ Safety gate: CLEAN (тронутых таблиц: {len(verdict.touched)})."
            f"{ignored_note} Отчёт: {md_path}",
            fg=typer.colors.GREEN,
        )
        return

    typer.secho(
        f"✗ Safety gate: VIOLATIONS ({len(verdict.violations)}) — пайплайн остановлен "
        f"(CD-9). Тронутых таблиц: {len(verdict.touched)}.{ignored_note} Отчёт: {md_path}",
        fg=typer.colors.RED,
        err=True,
    )
    for violation in verdict.violations:
        typer.secho(
            f"  ! {violation.object_schema}.{violation.name} "
            f"[{violation.touch.value}, {rows_phrase(violation.estimated_rows)}] — "
            f"нет покрывающего pre-скрипта",
            fg=typer.colors.RED,
            err=True,
        )
    raise typer.Exit(code=1)


@deploy_app.command("init-service-schema")
def deploy_init_service_schema(
    target_connection_file: Annotated[
        Path,
        typer.Option(
            "--target-connection-file",
            help="Connection YAML of the EXISTING target DB "
            "(typically empty / freshly CREATE DATABASE'd).",
        ),
    ],
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
) -> None:
    """Bootstrap the ``__deploy`` service schema on the target DB (idempotent).

    Phase 15.5.2 (cis_zup feedback 2026-09-02): on a freshly-created target DB,
    ``deploy apply`` does NOT create ``__deploy`` because the target-side
    ReverseEngineer in ``CompareService`` seeds canonical ``__deploy`` files
    into its temp snapshot — comparator sees them as UNCHANGED and the
    DeltaPlan marks them as ``skip``. This command provides an explicit,
    idempotent opt-in path: ``CREATE SCHEMA IF NOT EXISTS __deploy`` plus the
    three bookkeeping tables (``schema_version``, ``script_history``,
    ``script_audit_log``) from the same canonical DDL templates that RE
    / yaml apply use. Idempotent: re-running on a fully initialized target
    exits with a no-op summary.

    Safe to run before or after a deploy; never touches user schemas or data.
    """
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(target_connection_file)

    initializer = ServiceSchemaInitializer(service_schema=cfg.deploy.service_schema)

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        result = initializer.run(conn_cfg, progress=progress)
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except ServiceSchemaInitializerError as e:
        typer.secho(
            f"✗ Init-service-schema: {e}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2) from e

    if not result.changed:
        typer.secho(
            f"✓ Init-service-schema: {result.service_schema} + "
            f"{len(result.tables_present)} таблиц уже существуют "
            "(идемпотентный no-op).",
            fg=typer.colors.GREEN,
        )
        return

    parts = [f"схема {result.service_schema}"]
    if result.created_schema:
        parts.append("создана")
    if result.created_tables:
        parts.append(
            f"таблицы: {', '.join(result.created_tables)}"
        )
    typer.secho(
        f"✓ Init-service-schema: {', '.join(parts)}. Можно повторно запускать "
        "`db-pm deploy analyze` / `db-pm deploy apply` против этой БД.",
        fg=typer.colors.GREEN,
    )


@deploy_app.command("plan")
def deploy_plan(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root to plan.")],
    target_connection_file: Annotated[
        Path,
        typer.Option(
            "--target-connection-file",
            help="Connection YAML of the EXISTING target DB.",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Where to write delta/ + plan.{json,md}."),
    ],
    include_drops: Annotated[
        bool,
        typer.Option(
            "--include-drops",
            help="Allow DROP artifacts for REMOVED objects (data tables still blocked).",
        ),
    ] = False,
    no_run_subdir: _NO_RUN_SUBDIR_OPTION = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
    param: _PARAM_OPTION = None,
) -> None:
    """Dry-run delta plan: safety gate + ALTER plan + artifacts. Read-only.

    Compares the codebase against the live target database, classifies every
    operation (safe / needs-pre / blocked) and writes the review artifacts:
    delta/NNN_*.sql, plan.json, plan.md. Nothing is applied and no
    pre-scripts are executed.

    Exit codes: 0 — ok; 1 — safety-gate violations; 2 — hard error.
    """
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(target_connection_file)
    param_values = _merge_deploy_params(conn_cfg, param)

    run_dir = create_run_dir(output_dir, enabled=not no_run_subdir)
    service = DeployApplyService(service_schema=cfg.deploy.service_schema)

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        plan = service.plan(
            directory, conn_cfg, run_dir,
            include_drops=include_drops, progress=progress,
            params=param_values,
        )
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except DeployApplyRejected as e:
        typer.secho(f"✗ Plan отклонён: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона (diff/safety-отчёты): {run_dir}", err=True)
        raise typer.Exit(code=1) from e
    except DeployApplyError as e:
        typer.secho(f"✗ Plan: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона: {run_dir}", err=True)
        raise typer.Exit(code=2) from e
    except UnresolvedParamError as e:
        typer.secho(f"✗ Параметры подстановки: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона: {run_dir}", err=True)
        raise typer.Exit(code=2) from e

    md_path = run_dir / "plan.md"
    if plan.violations:
        typer.secho(
            f"! План содержит BLOCKED-операции ({len(plan.violations)}) — деплой "
            "невозможен без pre-скриптов/решений. Отчёт: " + str(md_path),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    typer.secho(
        f"✓ План готов: операций {len(plan.operations)} "
        f"(safe: {len(plan.safe_ops)}, needs-pre: {len(plan.needs_pre_ops)}, "
        f"blocked: {len(plan.violations)}). Отчёт: {md_path}",
        fg=typer.colors.GREEN,
    )


@deploy_app.command("apply")
def deploy_apply(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root to apply.")],
    target_connection_file: Annotated[
        Path,
        typer.Option(
            "--target-connection-file",
            help="Connection YAML of the EXISTING target DB (will be MUTATED).",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Where to write artifacts (delta/, plan.*, rehearsal/)."),
    ],
    include_drops: Annotated[
        bool,
        typer.Option(
            "--include-drops",
            help="Apply DROP artifacts for REMOVED objects (data tables still blocked).",
        ),
    ] = False,
    no_rehearsal: Annotated[
        bool,
        typer.Option(
            "--no-rehearsal",
            help="Skip the rehearsal phase (CI/throwaway targets only!).",
        ),
    ] = False,
    keep_rehearsal_db: Annotated[
        bool,
        typer.Option(
            "--keep-rehearsal-db",
            help="Keep the rehearsal temp DB after the run (for debugging).",
        ),
    ] = False,
    no_run_subdir: _NO_RUN_SUBDIR_OPTION = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
    param: _PARAM_OPTION = None,
) -> None:
    """MUTATES the target DB: rehearse the delta on a temp analog, then apply.

    Full pipeline: safety gate → pre-scripts → re-computed delta (only SAFE
    operations allowed, CD-11) → apply with stop-on-error → post-scripts →
    record schema_version. By default the whole pipeline first runs against a
    rehearsal DB reproducing the target state (seeded from
    __migrations/seed/); a rehearsal failure leaves the target untouched.

    Exit codes: 0 — ok; 1 — safety violations; 2 — hard error.
    """
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(target_connection_file)
    param_values = _merge_deploy_params(conn_cfg, param)

    run_dir = create_run_dir(output_dir, enabled=not no_run_subdir)
    service = DeployApplyService(service_schema=cfg.deploy.service_schema)

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        result = service.apply(
            directory, conn_cfg, run_dir,
            include_drops=include_drops,
            rehearsal=not no_rehearsal,
            keep_rehearsal_db=keep_rehearsal_db,
            progress=progress,
            params=param_values,
        )
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except DeployApplyRejected as e:
        typer.secho(f"✗ Apply отклонён: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона (diff/safety-отчёты): {run_dir}", err=True)
        raise typer.Exit(code=1) from e
    except DeployApplyError as e:
        typer.secho(f"✗ Apply: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона: {run_dir}", err=True)
        raise typer.Exit(code=2) from e
    except UnresolvedParamError as e:
        typer.secho(f"✗ Параметры подстановки: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона: {run_dir}", err=True)
        raise typer.Exit(code=2) from e

    rehearsal_note = (
        f", репетиция: {result.rehearsal_db}" if result.rehearsal_db else " (без репетиции)"
    )
    typer.secho(
        f"✓ Apply завершён: применено операций {result.applied}/{result.planned}, "
        f"версия {result.applied_version}{rehearsal_note}. Артефакты: {result.output_dir}",
        fg=typer.colors.GREEN,
    )


@deploy_app.command("reset")
def deploy_reset(
    directory: Annotated[Path, typer.Option("--dir", help="Codebase root (db_type check + schema classification).")],
    target_connection_file: Annotated[
        Path,
        typer.Option(
            "--target-connection-file",
            help="Connection YAML of the target DB (MUST have allow_drop_schemas: true).",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Where to write reset_report.* and reset_acl_snapshot.sql."),
    ],
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the wipe plan + write artifacts, mutate nothing."),
    ] = False,
    assume_yes: Annotated[
        bool,
        typer.Option("--yes", help="Skip the type-the-database-name confirmation (CI)."),
    ] = False,
    no_run_subdir: _NO_RUN_SUBDIR_OPTION = False,
    config: Annotated[Optional[Path], typer.Option("--config", help="Path to config.yaml.")] = None,
) -> None:
    """DESTRUCTIVE: wipe ALL user schemas of the target DB (dev/reset-to-clean).

    Content-drop for codebase schemas and public (schema shells, their ACLs,
    owners and default privileges survive; the next deploy sees UNCHANGED
    schemas and rebuilds contents); full DROP SCHEMA CASCADE for schemas
    absent from the codebase. The __deploy journal tables are cleared so
    pre/post scripts re-run; schema_version is kept. An ACL insurance snapshot
    (reset_acl_snapshot.sql) is written before any mutation.

    Requires allow_drop_schemas: true on the connection file.

    Exit codes: 0 — ok; 1 — rejected (flag missing / not confirmed); 2 — hard error.
    """
    cfg = load_cfg(config if config is not None else None)
    configure_logging(level=cfg.logging.level, console=True, logs_dir=cfg.paths.logs_dir)
    conn_cfg = _load_connection(target_connection_file)

    run_dir = create_run_dir(output_dir, enabled=not no_run_subdir)
    service = SchemaResetService(service_schema=cfg.deploy.service_schema)

    try:
        plan = service.collect(directory, conn_cfg)
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except SchemaResetRejected as e:
        typer.secho(f"✗ Reset отклонён: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except SchemaResetError as e:
        typer.secho(f"✗ Reset: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    # Plan printout — everything the confirmation asks the human to verify.
    typer.secho(
        f"Цель: {conn_cfg.host}:{conn_cfg.port}/{conn_cfg.database} "
        f"(user: {conn_cfg.username}, тип: {conn_cfg.type})",
        fg=typer.colors.YELLOW,
    )
    typer.echo(f"Служебная схема (не тронута): {cfg.deploy.service_schema}")
    if not plan.schemas:
        typer.secho("Пользовательских схем нет — сброс не требуется.", fg=typer.colors.GREEN)
        raise typer.Exit()
    for schema in plan.schemas:
        mode = "content-drop (права сохраняются)" if plan.is_content_drop(schema) else "DROP SCHEMA CASCADE"
        origin = "в кодовой базе" if schema in plan.in_codebase else "только в БД (мусор)"
        typer.echo(f"  - {schema}: {plan.object_counts.get(schema, '?')} объектов — {mode}; {origin}")
    ext_victims = [e["name"] for e in plan.extensions if e.get("schema") in set(plan.schemas)]
    if ext_victims:
        typer.echo(f"  Extensions (DROP + пересоздание деплоем): {', '.join(sorted(ext_victims))}")
    typer.echo(f"ACL-снапшот будет записан: {run_dir / 'reset_acl_snapshot.sql'}")

    if dry_run:
        typer.secho("Dry-run: мутаций не будет.", fg=typer.colors.YELLOW)
    elif not assume_yes:
        typed = typer.prompt("Введите ТОЧНОЕ имя базы данных для подтверждения сброса")
        if typed != conn_cfg.database:
            typer.secho(
                f"✗ Введено {typed!r} — не совпадает с {conn_cfg.database!r}. Отказ.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)

    def progress(message: str, current: int, total: int) -> None:
        if total:
            typer.echo(f"[{current}/{total}] {message}")
        else:
            typer.echo(message)

    try:
        result = service.execute(plan, run_dir, dry_run=dry_run, progress=progress)
    except CapabilityError as e:
        typer.secho(f"✗ {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e
    except SchemaResetRejected as e:
        typer.secho(f"✗ Reset отклонён: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except SchemaResetError as e:
        typer.secho(f"✗ Reset прерван: {e}", fg=typer.colors.RED, err=True)
        typer.secho(f"Артефакты прогона: {run_dir}", err=True)
        raise typer.Exit(code=2) from e

    mode_note = "Dry-run" if result.dry_run else "Сброс выполнен"
    typer.secho(
        f"✓ {mode_note}: content-drop {len(result.schemas_wiped)} схем, "
        f"полных DROP {len(result.schemas_dropped)}, extensions "
        f"{len(result.extensions_dropped)}, журнал __deploy "
        f"{'очищен' if result.journal_truncated else 'не тронут'}. "
        f"Отчёт: {run_dir / 'reset_report.md'}",
        fg=typer.colors.GREEN,
    )
    if not result.dry_run:
        typer.secho(
            "Следующий шаг: db-pm deploy plan → apply (все объекты будут ADDED, gate CLEAN).",
            fg=typer.colors.GREEN,
        )


# --- yaml subapp (Phase 13) ---


_VALID_DB_TYPES = ("greenplum", "postgres", "clickhouse")


def _resolve_source_db_type(source: Path, db_type: str | None) -> str:
    """Resolve the source db_type for ``yaml generate`` (Phase 16.2).

    Cascade: the RE manifest (``dbpm.manifest.json``) or an explicit
    ``--db-type``. When both are present they must agree — a conflict is a
    usage error instead of a silent preference for either side (a wrong db_type
    picks the wrong SQL parser). Neither source available -> usage error.
    """
    manifest_db_type: str | None = None
    if (source / MANIFEST_FILENAME).is_file():
        try:
            manifest_db_type = read_manifest(source).db_type
        except ManifestError as e:
            typer.secho(
                f"Манифест игнорируется (не читается): {e}",
                fg=typer.colors.YELLOW,
                err=True,
            )

    if db_type is not None and manifest_db_type is not None and db_type != manifest_db_type:
        typer.secho(
            f"--db-type {db_type!r} противоречит манифесту ({manifest_db_type!r} в "
            f"{source / MANIFEST_FILENAME}). Уберите флаг или передайте значение из манифеста.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)

    resolved = db_type or manifest_db_type
    if resolved is None:
        typer.secho(
            f"Не удалось определить тип БД: в '{source}' нет {MANIFEST_FILENAME} "
            f"(выхода reverse-engineer) и не задан --db-type. "
            f"Укажите --db-type: {', '.join(_VALID_DB_TYPES)}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
    if resolved not in _VALID_DB_TYPES:
        typer.secho(
            f"Invalid --db-type: {resolved!r}. Must be one of: {', '.join(_VALID_DB_TYPES)}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
    if manifest_db_type is not None and db_type is None:
        typer.secho(f"Тип БД взят из манифеста: {resolved}")
    return resolved


@yaml_app.command("generate")
def yaml_generate(
    source: Annotated[
        Path,
        typer.Option("--source", help="Directory with SQL files (reverse-engineer output)."),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output YAML file path."),
    ],
    db_type: Annotated[
        Optional[str],
        typer.Option(
            "--db-type",
            help=f"Source database type: {', '.join(_VALID_DB_TYPES)}. "
            "Optional when --source contains a reverse-engineer manifest "
            f"({MANIFEST_FILENAME}); a conflict between the flag and the manifest is an error.",
        ),
    ] = None,
    source_version: Annotated[
        str,
        typer.Option("--source-version", help="Optional calver version string (e.g. 2026.08.27.01)."),
    ] = "",
    require_autodoc: Annotated[
        bool,
        typer.Option(
            "--require-autodoc",
            help="Strict mode: fail (exit 1) when any .sql file lacks an autodoc header. "
            "Without the flag such files are parsed via SQL fallback and reported in a warning.",
        ),
    ] = False,
    fix_broken_autodoc: Annotated[
        bool,
        typer.Option(
            "--fix-broken-autodoc",
            help="Rewrite IN PLACE headers whose YAML does not parse: a fresh autodoc is "
            "regenerated from the identity salvaged out of the broken block. "
            "Extra sections (remarks etc.) are dropped and reported. "
            "Without the flag generation is read-only.",
        ),
    ] = False,
) -> None:
    """Generate a portable YAML project from a directory of SQL files.

    Walks ``--source``, parses all ``*.sql`` files (with or without autodoc
    headers), extracts schema/table/column/function/view definitions, and writes
    a ``.yaml`` file that can later be used to generate a full codebase via
    ``db-pm yaml apply``.

    The source db_type is resolved from the reverse-engineer manifest
    (``dbpm.manifest.json``) when it is present; ``--db-type`` is only needed
    for manifest-less directories (Phase 16.2). A flag contradicting the
    manifest is a usage error.

    Exit codes: 0 — ok; 1 — generation error (including --require-autodoc violations); 2 — usage error.
    """
    db_type = _resolve_source_db_type(source, db_type)

    configure_logging()

    try:
        from db_project_manager.infrastructure.yaml_project import (
            YamlGeneratorError,
            generate_yaml_project,
            serialize_yaml_project,
        )
    except ImportError as e:
        typer.secho(f"Import error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    try:
        project = generate_yaml_project(
            source, db_type,
            source_version=source_version,
            require_autodoc=require_autodoc,
            fix_broken_autodoc=fix_broken_autodoc,
        )
        yaml_text = serialize_yaml_project(project)
        output.write_text(yaml_text, encoding="utf-8")
    except YamlGeneratorError as e:
        typer.secho(f"Generation error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except Exception as e:  # noqa: BLE001
        typer.secho(f"Unexpected error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    typer.secho(f"Generated YAML: {output}", fg=typer.colors.GREEN)


@yaml_app.command("apply")
def yaml_apply(
    yaml_file: Annotated[
        Path,
        typer.Option("--yaml", help="YAML project file to apply."),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output directory for the generated codebase."),
    ],
    target_db_type: Annotated[
        Optional[str],
        typer.Option(
            "--target-db-type",
            help=f"Target database type: {', '.join(_VALID_DB_TYPES)}. "
            "Defaults to the YAML project's own db_type when omitted; pass explicitly "
            "only for cross-type application (e.g. greenplum -> postgres).",
        ),
    ] = None,
    convert_external_to_tables: Annotated[
        bool,
        typer.Option(
            "--convert-external-to-tables",
            help=(
                "Конвертировать внешние таблицы (external_tables) в обычные: "
                "колонки и имя 1:1, LOCATION/FORMAT отбрасываются. Также снимает "
                "запрет greenplum->postgres на external-таблицы."
            ),
        ),
    ] = False,
) -> None:
    """Generate a full codebase (SQL files + manifest + graph) from a YAML project.

    Parses the YAML file, validates compatibility with ``--target-db-type``,
    generates SQL files using the existing Jinja2 templates (table, view, function,
    external_table), writes a ``dbpm.manifest.json``, and runs ``graph build``.

    For ``greenplum -> postgres``: external tables are skipped (Postgres has no
    writable external tables), ``DISTRIBUTED BY`` / ``WITH (...)`` options are
    dropped — unless ``--convert-external-to-tables`` converts them to regular
    tables. For ``postgres -> greenplum``: an error is raised.

    Greenplum targets: a table without ``distributed_by`` gets an explicit
    ``DISTRIBUTED RANDOMLY`` (Phase 15.8).

    ``--target-db-type`` defaults to the project's own ``db_type`` (Phase 16.2);
    the explicit flag is only needed for cross-type application.

    Exit codes: 0 — ok; 1 — validation / generation error; 2 — target type incompatible.
    """
    if target_db_type is not None and target_db_type not in _VALID_DB_TYPES:
        typer.secho(
            f"Invalid --target-db-type: {target_db_type!r}. Must be one of: {', '.join(_VALID_DB_TYPES)}.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=2)

    configure_logging()

    try:
        from db_project_manager.application.yaml_apply_service import (
            YamlApplyError,
            YamlApplyService,
        )
        from db_project_manager.infrastructure.yaml_project import parse_yaml_project
    except ImportError as e:
        typer.secho(f"Import error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    try:
        yaml_text = yaml_file.read_text(encoding="utf-8")
        project = parse_yaml_project(yaml_text)
    except Exception as e:  # noqa: BLE001
        typer.secho(f"Failed to parse YAML: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e

    if target_db_type is None:
        target_db_type = project.db_type
        typer.secho(f"--target-db-type не задан — используется тип проекта: {target_db_type}")

    try:
        cfg = load_cfg(None)
        service = YamlApplyService(service_schema=cfg.deploy.service_schema)
        result = service.run(project, output, target_db_type, convert_external_to_tables)
    except YamlApplyError as e:
        typer.secho(f"Apply error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from e
    except Exception as e:  # noqa: BLE001
        typer.secho(f"Unexpected error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from e

    typer.secho(
        f"Applied: schemas={result.schemas_count}, objects={result.objects_count}, "
        f"converted_external={result.converted_external_tables}, "
        f"output={result.output_dir}",
        fg=typer.colors.GREEN,
    )


# --- crypto: secrets for connection files (Fernet, crypto__ENV__token) ---


@crypto_app.command("keygen")
def crypto_keygen() -> None:
    """Сгенерировать новый Fernet-ключ для переменной окружения (например, ENVOS_CRYPTO_01).

    Ключ генерируется один раз и живёт в переменной окружения машины/CI;
    все пароли подключений шифруются им (GUI делает это автоматически).
    """
    typer.echo(generate_fernet_key())


@crypto_app.command("encrypt")
def crypto_encrypt(
    env_var: Annotated[
        str,
        typer.Argument(help="Имя переменной окружения с Fernet-ключом (например, ENVOS_CRYPTO_01)."),
    ],
) -> None:
    """Зашифровать значение ключом из ENV_VAR и напечатать токен для yaml.

    Значение читается со stdin: в интерактивном терминале — скрытый ввод с
    подтверждением, в пайпе — первая строка stdin (можно использовать в
    скриптах). Вывод — единственная строка crypto__<ENV_VAR>__<ciphertext>:
    вставьте её в connections/*.yaml (поле password или ssh_tunnel.ssh_pass).

    Примеры:
      db-pm crypto encrypt ENVOS_CRYPTO_01
      echo 'my-secret' | db-pm crypto encrypt ENVOS_CRYPTO_01
    """
    # Key check FIRST: asking for a secret and only then failing on a missing
    # key wastes the user's input (Windows gotcha: setx/UI vars appear only
    # in terminals started AFTER the change).
    if env_var not in os.environ:
        typer.secho(
            f"✗ Переменная окружения {env_var} не задана в этой сессии. Если вы добавили "
            "её недавно (setx / интерфейс Windows) — перезапустите терминал. "
            "Сгенерировать новый ключ: db-pm crypto keygen",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
    if sys.stdin.isatty():
        value = typer.prompt("Значение для шифрования", hide_input=True)
        confirmation = typer.prompt("Повторите значение", hide_input=True)
        if value != confirmation:
            typer.secho("✗ Значения не совпадают.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
    else:
        value = sys.stdin.readline().strip()
    if not value:
        typer.secho("✗ Пустое значение — нечего шифровать.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        token = get_encrypted_text(value, env_var)
    except Exception as e:  # noqa: BLE001 — any crypto failure is a hard error
        typer.secho(
            f"✗ Не удалось зашифровать (проверьте ключ в {env_var}): {e}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2) from e
    typer.echo(token)


if __name__ == "__main__":
    app()
