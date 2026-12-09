# Backlog — открытые задачи

> Назначение: единое место для задач, не вошедших в завершённые фазы. Каждая запись —
> кандидат в будущую фазу (Phase 5+). Пополняется при закрытии фаз (checkpoint) и по
> мере обнаружения проблем в реальных прогонах.
>
> Связанные документы:
> - `harness_checkpoints/20260720_001_checkpoint.md` — последний checkpoint (Phase 4 done)
> - `harness_tasks/phase_00/003_roadmap_migration.md` — исходный roadmap (частью устарел:
>   Phase 3 в нём описана как «Миграции», фактически сделана как SSH-туннель)
>
> Дата заведения: 2026-07-20

---

## Приоритеты

- **P1 — блокирует пользовательские сценарии.** Без этого инструмент не решает
  основную задачу для реальной БД.
- **P2 — заметное ухудшение UX/читаемости.** Работает, но раздражает.
- **P3 — качество/будущие возможности.**

---

## P1. Разрешение перегруженных вызовов в edge detection

**Статус: ЗАКРЫТ** — реализовано в Phase 8 (литералы MVP, коммиты `d4b52e2`…`5587418`).
См. `harness_tasks/phase_08/Phase_8_result.md`, `harness_phases/Phase_08.md`. Follow-up: колонки и
рекурсия вызовов как аргументы → новые P2-записи ниже.

**Контекст:** Phase 4 зафиксировала MVP-ограничение — `_build_names_index`
(`pg_sql_parser.py:212-224`) индексирует объекты по голому `object_name` через
`setdefault`. При перегрузках вызовы в SQL создают рёбра к «первой попавшейся» вершине.

**Цель:** по аргументам вызова функции (`sp_x(123)` → `int4`) определять, к какой
именно перегрузке вести ребро.

**Сложность:** полноценный type inference — нужно определять типы выражений-аргументов
(литералы, колонки, результаты других вызовов). Это объёмная задача.

**MVP-вариант:** покрывать только простые случаи — литералы и прямые ссылки на колонки
с известным типом. Для неразрешимых вызовов — ребро к первой перегрузке (как сейчас),
с warning в лог.

**Кандидат на Phase 6+** (после extensions и миграций). Зафиксировано в
`Phase_4_vision_final.md` §6 (Q3).

---

## P2. DEPENDS_ON рёбра от объектов к extension

**Контекст:** Phase 5 поставила extensions с приоритетом −2, что гарантирует
порядок «extensions до всего остального». Точечные рёбра `DEPENDS_ON` нужны, если
появится сценарий, где **часть** объектов зависит от конкретного extension, а часть —
нет, и нужно более точное управление порядком внутри групп.

**Реализация:** детект через `pg_depend` / `pg_type.typtype='e'` /
`atttypid` → `pg_type` → extension (по `typnamespace`).
Запросы сложнее, чем кажутся; пока выигрыша в порядке деплоя нет —
`extension: -2` уже достаточно.

**Кандидат на Phase 6+** (связан с P1 — overload resolution).

---

## P2. Интеграционный тест reverse→graph→deploy на реальной PostgreSQL с перегрузками

**Контекст:** Phase 4 покрыта только синтетическими фикстурами
(`sample_structure.json`, `codebase_sample/app/functions/`). Нет проверки на живой БД.

**Цель:** через testcontainers (harness уже есть из Phase 2) поднять PG, создать
перегруженные функции, прогнать `reverse-engineer → graph build → deploy validate`
на чистой временной БД. Контроль: обе перегрузки деплоятся.

**Статус: ЗАКРЫТ** — реализован в Phase 5 (P5.S08):
`tests/integration/test_phase5_extensions_e2e.py`.

---

## P3. DEPENDS_ON рёбра от объектов к extension

**Контекст:** Phase 5 поставила extensions с приоритетом −2, что гарантирует
порядок «extensions до всего остального». Точечные рёбра `DEPENDS_ON` нужны, если
появится сценарий, где **часть** объектов зависит от конкретного extension, а часть —
нет, и нужно более точное управление порядком внутри групп.

**Реализация:** детект через `pg_depend` / `pg_type.typtype='e'` /
`atttypid` → `pg_type` → extension (по `typnamespace`).
Запросы сложнее, чем кажутся; пока выигрыша в порядке деплоя нет —
`extension: -2` уже достаточно.

**Кандидат на Phase 6+** (связан с P1 — overload resolution).

---

## P3+. AST-based qualify через sqlglot (follow-up к Phase 6)

**Контекст:** Phase 6 `QualifyRefsService` использует regex для поиска bare refs.
Покрывает function-call и FROM/JOIN, но не CTE с тем же именем, dynamic SQL,
идентификаторы в строковых литералах и `$function$` телах.

**Триггер к реализации:** появление false positives/negatives в проде (deploy
падает на функции, где regex квалифицировал что-то лишнее или пропустил нужное).

**Реализация:** парсинг через `sqlglot` (Python, поддерживает PG диалект),
AST-traversal для точного определения Table/Func nodes, квалификация только
реальных идентификаторов объектов.

**Не блокирует текущую работу** — regex-MVP + `_qualify_report.md` достаточно
для большинства схем. Известное ограничение зафиксировано в `LESSONS_LEARNED.md` §36.

---

## P3+. Пин версий extensions

**Контекст:** Phase 5 vision Q3: версия extension **не** пишется в `VERSION '<ver>'`
DDL — только информационно в autodoc. При деплое на кластер с другой версией
пакета молча используется кластерная версия.

**Реализация:** опциональный флаг `--pin-extension-versions` в генераторе;
`VERSION '<ver>'` из `extension_version` autodoc вставляется в рендер.
Требует конфиг-флага на уровне generation, не на уровне deploy.

**Кандидат на Phase 6+**.

---

## P3+. Устаревший roadmap `phase_00/003_roadmap_migration.md`

**Проблема:** §10 «Фазы реализации» описывает Phase 3 как «Миграции и расширение СУБД»,
но фактически Phase 3 сделана как SSH-туннель (`harness_tasks/phase_03/`). Фразы «Фаза 3 —
MSSQL и MySQL адаптеры» и «Фаза 2 — Snowflake» рассинхронизированы с реальностью.

**Действие:** либо переписать §10 под фактические фазы (1=фундамент, 2=граф+deploy,
3=SSH, 4=перегрузки, 5=extensions), либо пометить раздел устаревшим со ссылкой
на этот беклог и каталоги `phase_NN/` как источник правды.

**Кандидат на doc-cleanup коммит** (не блокирует ничего).

---

## P3. Flaky env-тест `test_crypto_util::test_decrypt_nested_dict`
**Симптом:** периодически падает в полном прогоне, в изоляции зелёный.

**Причина:** пересечение `monkeypatch.setenv(TEST_CRYPTO_ENV, ...)` между
`test_crypto_util` и `test_connection_store` (описано в `LESSONS_LEARNED.md` §13, §22).

**Действие:** полностью изолировать env-зависимые тесты (свой ключ, своя переменная,
явная teardown), либо перевести на `monkeypatch.context()` / session-scoped fixture.

**Не критично, но влияет на доверие к CI.**

---

## P3. GEXF-экспорт графа (нативный формат Gephi)

**Контекст:** Phase 7 (действие `graph_prepare`) готовит граф для Gephi через
существующий `graphml`-экспорт (`infrastructure/graph/export.py`) — Gephi его
открывает, атрибуты узлов/рёбер на месте. GEXF — родной формат Gephi,
поддерживает динамику/визуальные атрибуты богаче.

**Действие:** добавить `gexf` в `export_graph` и в combo форматов
`GraphPrepareDialog` (`EXPORT_FORMATS` в `actions/models.py`).

**Триггер:** если graphml-импорта в Gephi перестанет хватать.

---

## P3. Per-row dropdown действий в списке подключений

**Контекст:** Phase 7 vision U2 — dropdown действий размещён на панели справа
от всего списка, а не в каждой строке. Вариант «dropdown в строке выбранного
элемента» (`QListView.setIndexWidget`) отложен: усложняет модель списка без
явного выигрыша в UX (диалоги действий всё равно содержат выбор подключения).

**Триггер:** запрос пользователя на действия «по месту» в списке.

---

## P2. Edge diff (сравнение рёбер графа зависимостей)

**Статус: ЗАКРЫТ** — реализовано в Phase 14 (вкладка «Рёбра» в DV + секция в markdown,
коммит `141e9fc`). См. `harness_phases/Phase_14.md`, `harness_tasks/phase_14/Phase_14_result.md`.

**Контекст (исторический):** Phase 9 (compare) сравнивает *наличие объектов + структуру*
(SQL), но не рёбра графа. Появился/исчез FK, вызов функции, JOIN — не видны в отчёте.
Естественное продолжение compare: после фильтрации общих вершин сравнить рёбра
по `Edge.dedup_key()` (`(source_object_key, destination_object_key, relation, action)`).

**Действие (выполнено):** расширить `DiffReport` секцией `edge_entries` (added/removed
edges); обновить `comparator.py` и `snapshot.py` (снимать не только вершины, но и рёбра).

**Связано:** `harness_tasks/phase_09/002_result_phase_09.md` §4; `domain/graph.py`
(`Edge.dedup_key`).

**Триггер:** запрос на детекцию изменившихся зависимостей (FK, вызовы функций)
между двумя состояниями БД.

---

## P3. GUI action для compare — ВЫПОЛНЕНО (2026-07-29)

**Статус:** выполнено. Реализовано как 4-е действие в реестре Phase 7
(коммит `c26ecd7`). См. `harness_tasks/2026-07-29/20260729_002_compare_gui_action_final.md`.

**Контекст:** Phase 9 реализована как CLI-only (`db-pm compare run`). GUI action
(через реестр Phase 7) не добавлен — по решению пользователя логика обкатается в
CLI, GUI отдельной задачей.

**Действие:** добавить `compare` в `ACTIONS` (`presentation/gui/actions/registry.py`)
+ `CompareSettings` модель + диалог (два source/target combo dir|connection,
output_dir, keep_model_dir) + `build_cli_compare` + worker + контракт-тест
(CliRunner). По образцу `DeployValidateDialog` (два поля подключения) +
`GraphPrepareDialog` (поля каталога).

**Триггер:** после обкатки compare в CLI, запрос на GUI-доступ.

---

## P3. Markdown-отчёт сравнения

**Статус: ЗАКРЫТ** — реализовано в Phase 14 (CLI `db-pm compare report`, коммит
`211a402`; генератор `3649b0c`). См. `harness_phases/Phase_14.md`.

**Контекст (исторический):** Phase 9 пишет отчёт только в JSON (`source.json`,
`target.json`, `diff_report.json`) — machine-readable, для дальнейшей обработки.
Человекочитаемый свод отсутствовал.

**Действие (выполнено):** генерировать `diff_report.md` рядом с JSON — секции
added/removed/changed, сгруппированные по схеме/типу, summary наверху; для changed —
collapsible unified-diff; плюс секция Edges (после Phase 14 S5).

**Триггер:** запрос на ревью-удобный формат отчёта (например, коммитить в репо
как артефакт code review).

---

## P3. Delta Viewer follow-up'ы (после Phase 14)

**Контекст:** Phase 14 реализовала MVP Delta Viewer. Несколько мелочей осознанно
отложены (зафиксированы в `harness_phases/Phase_14.md` §5).

- **Side-by-side diff** (QTableWidget 2 синхронизированные колонки) вместо unified-diff.
  *Триггер:* отзыв пользователя, что unified-diff неудобочитаем для больших DDL.
- **Опция `--markdown` в `compare run`** — сахар поверх `compare report`, чтобы
  получать markdown за один прогон (без отдельной команды).
- **`QAbstractItemModel` вместо `QTreeWidget`** — если производительность на больших
  схемах (тысячи объектов) окажется недостаточной.
- **Ручной тест пользователем** на реальном `diff_report.json` сравнения живой БД —
  offscreen-smoke покрывает контракты, но review-UX нуждается в человеческой оценке.

---

## P3. Настраиваемый фильтр типов объектов в compare

**Контекст:** Phase 9 сравнивает типы, захардкоженные в `DIFFED_TYPES`
(`infrastructure/diff/snapshot.py`): tables/views/materialized_views/functions/
procedures/sequences. Extensions и database_settings исключены (шумят между
средами).

**Действие:** добавить флаг `--include-types` (или `--exclude-types`) в
`db-pm compare run`, пробрасывать в `build_snapshot_from_dir`.

**Триггер:** если пользователю понадобится сравнивать extensions/settings или,
наоборот, сузить сравнение до отдельных типов.

---

## P2. Overload resolution — колонки как аргументы вызова

**Контекст:** Phase 8 (overload resolution, BACKLOG P1 — закрыта) покрывает только
литеральные аргументы (`sp_x(123)`→int4, `sp_x('x')`→text). Вызовы с колонками как
аргументами (`sp_x(t.col)`) неразрешимы — ребро к first-wins + запись в отчёт.

**Цель:** для прямой ссылки на колонку таблицы с известным типом выводить тип аргумента и
разрешать перегрузку.

**Реализация:** индекс колонок — парсинг `CREATE TABLE` (regex по DDL) или вытягивание из
catalog в reverse-engineer (доп. поле в autodoc таблиц). Сложнее литералов; типов колонок
может быть много, ambiguity (`t.col` где `t` — алиас) — отдельная проблема.

**Связано:** `harness_tasks/phase_08/Phase_8_result.md` §5; `infrastructure/parsing/overload_resolution.py`.

**Триггер:** реальные перегрузки в кодовой базе, разрешаемые только по колонкам.

---

## P2. Overload resolution — тип результата вызова функции как аргумент

**Контекст:** Phase 8 не поддерживает рекурсию inference — аргумент вида `sp_x(sp_y(1))`
неразрешим (вложенный вызов → unknown).

**Цель:** по `return_type` вложенной функции выводить тип её результата и использовать как
тип аргумента внешнего вызова.

**Реализация:** требует `return_type` на `Vertex` (сейчас его нет — в structure dict есть,
но в autodoc/graph не пробрасывается). Аналогично пробросу `argument_types` (P8.S1–S3), но
поле одно и для function. Циклические зависимости вывода (A вызывает B вызывает A) —
разрешать итеративно с фиксpointом.

**Связано:** `harness_tasks/phase_08/Phase_8_result.md` §5.

**Триггер:** глубокие цепочки вызовов в кодовой базе.

---

## P3. Регрессионный тест build=False → исключение из деплоя

**Контекст:** при закрытии Phase 8 выявлено, что путь `build:false в autodoc → вершина
исключена из деплоя` не покрыт тестом. Сама фильтрация работает (проверено прямой
проверкой `deploy_order` на реальном каталоге), но если будущие правки сломают
`filter_build_true` / чтение `build` — это никто не заметит.

**Действие:** тест: фикстура с вершиной `build:false` → после `deploy_order(build_only=True)`
её нет в списке; `build:true` — есть. Плюс проверка, что парсер читает `build: false`
как Python `False` (не строку `"false"` → `bool("false")==True`).

**Связано:** `domain/graph.py` (`filter_build_true`), `pg_sql_parser.py:184` (чтение build),
`application/graph_service.py` (`deploy_order`).

**Не блокирует ничего, но повышает доверие к фильтрации деплоя.**

---

## P1. Integration: RE→deploy падает на database_setting без настроек (пустой SQL)

**Контекст (выявлено при закрытии Phase 11):** два интеграционных теста падали ещё
ДО Phase 11 (проверено на коммите `5667eda`): `test_qualify_refs_e2e::
test_bare_function_call_qualified_and_deploys` и `test_phase5_extensions_e2e::
test_extensions_and_overloads_roundtrip`.

**Симптом:** reverse-engineer БД без специфичных настроек уровня БД генерирует
`settings/database settings.sql`, содержащий ТОЛЬКО комментарии (исполнимого SQL нет).
Deploy затем падает: `psycopg2.ProgrammingError: can't execute an empty query`.

**Корневая причина (гипотеза):** Phase 5 генерирует `database_setting`-объект всегда,
даже когда `db_properties` пусты; deploy обязан либо пропускать comment-only скрипты,
либо RE не должен эмитить пустой объект.

**Действие:** (a) в `_deploy_object`/`execute_script` — skip, если после
`strip_autodoc` и удаления `--`-комментариев текст пуст; или (b) RE не генерирует
`database settings.sql` при отсутствии реальных настроек. Покрыть тестом.

**Триггер:** любой integration-прогон RE→deploy на «чистой» PG (10 упавших
интеграционных тестов при закрытии Phase 11 уже починены фикстурой `8ed60ab`;
эти 2 — отдельная корневая причина).

**Статус:** выполнено (2026-08-15). При разборе вскрылись **три** независимые
причины, а не одна гипотеза выше:

1. **Comment-only скрипт (гипотеза подтвердилась).** `_get_database_properties`
   всегда непуст (encoding/lc_collate/lc_ctype), поэтому `database settings.sql`
   эмитится даже при пустых settings — body = только комментарии → empty query.
   Вариант (b) отвергнут: autodoc-заголовок файла несёт `db_properties` для
   `CREATE DATABASE` temp-БД. Реализован вариант (a): новый
   `infrastructure/sql/sql_text.py::has_executable_sql` (учёт `'…'`, `"…"`,
   `$$…$$`, `--`, `/* */` — false «пусто» тихо пропустил бы исполняемый SQL);
   `_deploy_object` пропускает comment-only с логом, вершина остаётся в графе.
   Регрессия: `test_deploy_service.py::test_comment_only_script_is_skipped_not_failed`.
2. **Баг сетапа `test_phase5_extensions_e2e`:** `CREATE EXTENSION IF NOT EXISTS
   uuid-ossp` без кавычек — имя с дефисом парсится как `uuid - ossp` (SyntaxError);
   тест не доходил до деплоя. Плюс два латентных бага того же теста: устаревший
   `build_only=True` (API-дрейф `BuildGraphService.build`) и фильтр ключей
   `"function public.f"` вместо актуального формата `/function/name/f/`.
3. **Межтестовая контаминация:** общая БД `postgres` контейнера накапливала
   объекты от предыдущих тестов → order-dependent падение qualify-теста на
   `_validate_deploy_presence`. Фикстура `pg_conn_cfg` теперь создаёт чистую
   пер-тестовую БД (`dbpm_it_<hex>`) и удаляет её в teardown.

**Проверки:** `uv run pytest -m integration` — 16 passed (было 14 passed /
2 failed); unit — 700 passed; ruff — чисто.

---

## P3. GUI-действия deploy plan/apply + рендер плана деплоя

**Статус: ЗАКРЫТ** — реализован в Phase 15 (`harness_docs/harness_phases/Phase_15.md`):
GUI-обёртки `deploy_plan`/`deploy_apply` с preflight-warning
(`DeployApplyDialog`, чекбокс гейтит OK), `PlanViewerWindow` для просмотра
`plan.json` (дерево, фильтры safe/needs-pre/blocked, DDL-таб), chain
analyze → plan → apply через prefill в Plan Viewer. Все три CLI-флага
(`--include-drops`/`--no-rehearsal`/`--keep-rehearsal-db`) доступны из GUI.
Тесты: 20 новых unit-тестов (8 contract CLI, 4 offscreen-smoke диалогов,
8 plan_viewer). Lessons §59-§60.

---

## P3. Multi-statement normalize + comment-level diff (по итогам Phase 12)

**Контекст:** `infrastructure/diff/normalize_sql.py` использует `parse_one` —
нормализует только ПЕРВЫЙ statement тела. `COMMENT ON`-строки в табличных файлах
не участвуют в `sql_hash`: comment-only правки дают UNCHANGED (поведение Phase 9,
сохранено в Phase 12). ColumnSnapshot.comment в v1 не заполняется по той же
причине (см. `Phase_12_plan.md` S2, «Известное ограничение»).

**Действие:** перевести normalize на `sqlglot.parse` (все statements) с защитным
переходом — смена хэша сделает ВСЕ существующие объекты «изменившимися», нужен
формат-бамп/миграция (напр. версии snapshot или канонический пересчёт обеих
сторон). Затем: `extract_columns` парсит `COMMENT ON COLUMN` → `comment` в
`ColumnSnapshot` → `COMMENT_CHANGED` в column-diff (классифицируется safe).

**Триггер:** первые жалобы «отредактировал комментарий — деплой не увидел».

**Связано:** `infrastructure/diff/{normalize_sql,columns}.py`, `domain/delta.py`.

---

## P3. validate_deploy_ddl не проверяет наличие schema __deploy.sql

**Контекст (Phase 15.5, cis_zup feedback 2026-09-02):** при диагностике
`InvalidSchemaName` для таблиц `__deploy` обнаружено, что
`infrastructure/deploy/canonical_ddl.py::validate_deploy_ddl` (вызывается в
`DeployValidateService.run` и `DeployApplyService._run_pipeline` перед apply)
проверяет только3 таблицы (`schema_version`/`script_history`/`script_audit_log`).
Наличие **`schema __deploy.sql`** НЕ проверяется.

**Действие:** добавить проверку наличия файла
`<codebase>/__deploy/schema __deploy.sql`. Если отсутствует — warning
(как сейчас для таблиц), без блокировки apply (CDF-10 approach b).
Compare с содержимым canonical: пустая схема `CREATE SCHEMA IF NOT
EXISTS "__deploy";` + autodoc. SHA-256 нормализованного тела должен
совпадать с `script_checksum(strip_autodoc("CREATE SCHEMA IF NOT
EXISTS \"__deploy\";\n"))`.

**Триггер:** первое ручное удаление schema __deploy.sql из codebase +
последующий deploy apply.

**Связано:** Phase 15.5 fix `DIFFED_TYPES + schema` (commit `606cd3d`)
восстанавливает CREATE SCHEMA в плане для **пустой** target-БД, но не
предотвращает silent drop schema.sql из codebase. Это второй шаг
гигиены `__deploy`.

**Не блокирует.** Реальный cis_zup имеет schema __deploy.sql на месте.

---

## P3. RE snapshot для target-БД seed'ит phantom `__deploy` в temp_root

**Статус: ЗАКРЫТ через Phase 15.5.2** (commit `160cdd7`).
Альтернативное решение — отдельная утилита `db-pm deploy
init-service-schema` для явного bootstrap на пустой target-БД.

**Оригинальный контекст:** при cis_zup feedback 2026-09-02 (повторный прогон
на пустой target-БД `local-PG-18_DB__cis_zup_dev_U_postgres`) deploy apply
не создавал `__deploy` schema +3 таблицы. Root cause: target-side RE
в `CompareService._build_db_side` вызывает
`ReverseEngineerService.run(...)`, который через `_seed_or_sync_deploy`
**всегда** записывает canonical `__deploy/schema __deploy.sql` +
3 таблицы в temp_root (даже если `__deploy` реально нет в БД).
Compare видит их как UNCHANGED; DeltaPlan action=skip; apply ничего
не выполняет для `__deploy`.

**Закрытие:** вместо глобального рефакторинга RE (флаг `seed_deploy`
в конструкторе / параметр `.run()`, поведение RE-сервиса в compare vs
codebase-write) сделана отдельная команда
`db-pm deploy init-service-schema --target-connection-file ...` —
вызывает `ServiceSchemaInitializer`, который через
`adapter.get_database_structure()` проверяет реальное состояние БД
(НЕ temp_snapshot) и идемпотентно создаёт `__deploy` через
`CREATE SCHEMA IF NOT EXISTS` + `CREATE TABLE IF NOT EXISTS`. На повторное
выполнение — no-op.

**Урок (LESSONS §62):** RE-write-to-codebase и RE-snapshot-for-compare
выглядят одинаково в коде (`ReverseEngineerService.run`),
но имеют разные инварианты. SEEDирование `__deploy` в codebase-write —
правильно (rebuild); SEEDирование в temp_snapshot — **маскирует
отсутствие `__deploy` в реальной БД** при compare с пустым target.
Чистое исправление требует разделения этих путей (доп. параметр в
RE-сервисе или две разные RE-функции). Для MVP — отдельная утилита
достаточна; глобальный рефакторинг RE остаётся техдолгом на случай,
если пользователи предпочтут одну кнопку.

---

## P3. (бывший) Долгая цепочка verify-then-bootstrap при каждом deploy apply

**Контекст:** Phase 15.5.2 ввёл `deploy init-service-schema` как отдельный
шаг. Сейчас пользователь должен явно запускать его перед
`deploy apply` на свежей БД. Можно автоматизировать: в
`DeployApplyService._run_pipeline` перед `manifest = read_manifest(...)`
проверить, существует ли `__deploy` schema в target-БД (через `get_schema_version`
или `adapter.execute_script("SELECT 1 FROM pg_namespace WHERE nspname='__deploy'")`).
Если нет + `manifest.source_version` есть — вызвать `ServiceSchemaInitializer`
и продолжить. Альтернатива: падать с понятным сообщением «run
db-pm deploy init-service-schema first».

**Действие:** держать поведение explicit-init (так безопаснее — пользователь
видит отдельный шаг). Если CI-сценарии потребуют авто-init — добавить
`--init-service-schema` флаг в `deploy apply`.

**Не блокирует.**

---

## P3. YAML-сравнение source vs target вместо hash-сравнения (Phase 16+)

**Контекст (cis_zup feedback 2026-09-03, 2026-09-04):** Phase 12
`DeployApplyService` строит `DeltaPlan` на основе `sql_hash` сравнения
source-side и target-side snapshots. Hash считается через
`sqlglot`-нормализацию всего DDL-тела. Это даёт **false-positive CHANGED**
на форматных различиях, которые PG и наш SQL-парсер считают
семантически эквивалентными:

* `CAST('utc' AS TEXT)` vs `'utc'` (Phase 15.5.3 — закрыто post-AST
  regex нормализацией, см. `LESSONS §63`);
* в перспективе — другие эквивалентные формы DEFAULTs, имена ограничений
  (`group_id_fkey` vs автоматически-сгенерированное), whitespace внутри
  DDL, и т.п.

Каждое такое различие выливается в:

1. safety gate violation (touch=CHANGED + covered=[] + presence=HAS_DATA);
2. column-diff классифицируется как DEFAULT_CHANGED (NEEDS_PRE);
3. deploy apply падает, если нет покрывающего pre-скрипта.

**Альтернативный подход (предложен пользователем):** не опираться на
`sql_hash` при сравнении. Вместо этого:

1. Строить YAML-снимок **codebase-стороны** через `db-pm yaml generate`
   по SQL-файлам в dir (Phase 13 уже умеет; текущая команда —
   `yaml generate --source <dir>`).
2. Строить YAML-снимок **target-стороны** через `db-pm yaml generate` по
   БД-стороне (нужна `yaml generate --source <conn>` — расширение Phase 13).
3. Сравнивать два YAML **по каждому объекту** (структурно, а не по hash):

   - compare columns: name/type/nullable/default → per-column diff
     (Phase 12 ALREADY делает это для changed таблиц).
   - compare функций/proc/views — по тексту тела, нормализованному
     ровно тем же sqlglot pipeline, что у Phase 13.
   - compare constraints/indexes/etc. — пока нет (backlog P3 — multi-statement
     normalize, Phase 12 LESSONS §3).

**Выигрыш:**
- YAML-сравнение устойчиво к форматным репрезентациям PG
  (`CAST` ↔ literal, autogen names, whitespace).
- Можно выявлять «реальные» отличия (тип колонки, default value),
  игнорируя косметические.
- Один формат хранения (`YamlProject`) и для diff, и для source-of-truth
  codebase (yaml apply уже умеет генерировать из YAML).

**Зависимости / сложность:**
- Расширить `YamlGenerateService` (Phase 13) на source=DB.
- Snapshotter нужен — общий с `compare_service`/`reverse_engineer`.
- Comparator (`compare_service` или новый) должен принимать два YAML на
  вход и выдавать структурный diff без hash.
- Один новый контракт тестов + e2e.

**Связано:** Phase 13 (`infrastructure/yaml_project/`),
Phase 12 (`domain/delta.py::DeltaPlan`),
`infrastructure/diff/normalize_sql.py` — сейчас там hash-логика; YAML-сравнение
позволит **deprecate** hash для source-vs-target (но оставить для
codebase-vs-codebase, например при проверке integrity).

**Не блокирует.** Phase 15.5.3 закрывает наиболее частый кейс
(default-format), но архитектурно правильнее уйти от hash целиком.
Записываем как Phase 16+ кандидат (после Phase 16 post-deploy отчётов).

---

## P3. PG-различие ``serialN`` vs ``int + DEFAULT NEXTVAL(...)`` в extract_columns

**Контекст (cis_zup feedback 2026-09-04, partially closed Phase 15.5.4):**
`extract_columns` для codebase-стороны даёт `serial4 NOT NULL` (default=None);
для target-БД-стороны через RE — `int NOT NULL DEFAULT NEXTVAL(...)`
(после pg_attrdef round-trip). Это **семантически эквивалентные колонки**
(`serial4` в PG это syntactic sugar для `int + implicit DEFAULT nextval` +
auto-created sequence), но `diff_columns` показывал ложные
`TYPE_CHANGED` + `DEFAULT_CHANGED`.

**Phase 15.5.4 fix (closed частично):** добавил в `infrastructure/diff/columns.py`:
- `_TYPE_ALIASES` расширен: `serial4/int4 → int`,
  `serial8/int8 → bigint`, `serial2/int2 → smallint`,
  `float4 → real`, `float8 → double precision`.
- В `diff_columns` добавлена компенсация: если один тип — `serial*N`-family
  (default=None), а другой — `int*N` + `DEFAULT nextval(...)`, default-difference
  подавляется как false-positive.

**Известное ограничение (Phase 15.5.4):** когда **обе** стороны default-less
(`serial4 NOT NULL` vs `int NOT NULL`), компенсация НЕ срабатывает —
мы не можем отличить «serial без явного DEFAULT» от «int без DEFAULT».
Регрессия `test_serial_vs_int_without_nextval_produces_no_diff` фиксирует
этот контракт. Round-trip через реальную БД в этом кейсе всё равно даст
`int + DEFAULT NEXTVAL(...)` (RE об этом знает через pg_attrdef), так что
проблема **не возникает на реальных данных**. Но теоретически — это пробел.

**Связано:** Phase 12 LESSONS §3 (RE особенности),
Phase 15.5.3 LESSONS §63 (PG-round-trips с форматами),
Phase 15.5.4 LESSONS §64 (PG serial/int семейство).

**Не блокирует.** Полное исправление потребует различать raw vs canonical
type в `ColumnSnapshot` — добавить поле `raw_type` (до канонизации) и
компенсировать по нему. Это архитектурное расширение схемы snapshot'а —
Phase 16+.

---

## P3. Сохранение target-RESULT в `output_dir/target/` для отладки Phase 15.5.6

> **Статус: реализовано в Phase 15.7** (см. `harness_tasks/phase_15/Phase_15.7_result.md`).
> Вместо `--keep-target-dir` выбрано: каждый прогон пишет в уникальный
> run-подкаталог (`<output_dir>/<timeline-name>/`), а DB-side RE-snapshot
> всегда копируется в `<run>/target/` (или `source/`, `rehearsal_re/`) —
> без отдельного флага. Флаг `--no-run-subdir` возвращает плоскую раскладку.

**Контекст (cis_zup feedback 2026-09-04, пользователь):** при `compare`
или `safety_gate.analyze` (Phase 11) target-БД-сторона snapshot строится
через `ReverseEngineerService.run(...)` в **tempdir** (например
`C:\Users\ANDREY~1.POT\AppData\Local\Temp\dbpm_compare_target_*\`), который
**удаляется** после compare (`if not keep_model_dir: shutil.rmtree(...)`).
Из-за этого невозможно:

1. Сравнить target-side snapshot с source-side вручную.
2. Увидеть, какие именно column_diffs/sql_normalized RE прочитал из БД.
3. Диагностировать ложные CHANGED в safety gate (cis_zup feedback) —
   пришлось подключаться к БД напрямую через самописные diagnostic-скрипты.

**Действие:** добавить опцию `--keep-target-dir` (или reuse
`--keep-model-dir` из Phase 9) для команд `compare run` и
`deploy analyze`, чтобы target-сторона **не** удалялась, а копировалась
в `<output_dir>/target/` (для DIR-стороны — `<output_dir>/source/`,
для DB-стороны — `<output_dir>/target/`). Это не требует рефакторинга
RE-сервиса — только перенос в `compare_service._build_db_side` и
`safety_gate_service` (которые используют RE).

После фикса пользователь сможет:
- Получить `output_dir/target/cis_zup_dev_local/cis_dmt_zup/.../*.sql` —
  реальный SQL, который RE прочитал из БД.
- Сравнить с `output_dir/source/cis_zup_dev_local/cis_dmt_zup/.../*.sql`
  (когда DEPLOY-цепочка применит deploy validate в temp, для отдельной
  верификации).
- Не гадать — сразу видеть формат (CAST/serial4/int4) и поправить
  canonicaliser при необходимости (Phase 15.5.3/15.5.4/15.5.5).

**Триггер:** любой false-positive в safety gate / compare, который
требует анализа target-side snapshot. В cis_zup мы потратили 1 час на
диагностику потому что temp-каталог был удалён.

**Связано:** Phase 9 (`compare run --keep-model-dir` уже есть, но
относится к source-стороне, не DB-target), Phase 11 (`deploy analyze`).

**Не блокирует.** Помогает при диагностике следующего false-positive
класса (после Phase 15.5.5).

---

---

## P3. (бывший) Phase 15.5.4 type-aliases canonicalization

**Статус: ЗАКРЫТ (commit планируется вместе с этим шагом).**
В рамках Phase 15.5.4 (`infrastructure/diff/columns.py`) добавлен полный
словарь PG-синонимов типов в `_TYPE_ALIASES`. Это закрывает шум от:
- serial4/int4 ↔ int
- serial8/int8 ↔ bigint
- serial2/int2 ↔ smallint
- float4 ↔ real, float8 ↔ double precision

Regression: `test_type_synonyms_collapse` (5 старых пар) +
8 новых параметризованных кейсов в `tests/unit/test_extract_columns.py`.
Всего 935 unit passed.

Если вскроются ещё синонимы — добавлять в `_TYPE_ALIASES` (Phase 16+).

---

## P3. Авто-генератор seed «одной записи на таблицу» (ALT-8b)

**Контекст (Phase 12, ALT-8):** seed репетиции — пользовательские скрипты
`__migrations/seed/*.sql` (детерминированно, FK-порядок на авторе). Ручной seed
скучен для больших схем.

**Действие:** генератор черновика seed по структуре: INSERT одной строки на
таблицу из DEFAULT-значений (NOT NULL-колонки без DEFAULT → таблица в протокол
пропусков), порядок вставок по топосорту FK. Черновик предлагается
`db-pm deploy rehearsal-seed --dir ... > __migrations/seed/...` — коммитится и
дальше живёт как обычный seed-скрипт (не регенерируется).

**Триггер:** регулярная работа с apply на схемах >30 таблиц.

**Связано:** `application/deploy_apply_service.py` (`_run_seed`), BACKLOG-запись
P3 GUI plan/apply.

---

## P3. deploy analyze: даунгрейд safe-alter нарушений по ALT-3

**Контекст (Phase 12):** `deploy plan`/`apply` даунгрейдят gate-нарушения через
колоночную классификацию (`_gate_residual_violations`): тронутая таблица с
данными, дельта по которой safe (ADD COLUMN nullable), пропускается. Standalone
`deploy analyze` (Phase 11) остался table-level строгим — та же ситуация даёт
VIOLATIONS, хотя `apply` прошёл бы.

**Действие:** синхронизировать `SafetyGateService.analyze` с residual-логикой
(или задокументировать расхождение как осознанное: analyze = «худший случай»,
apply = точная классификация).

**Триггер:** путаница пользователей «analyze красный, apply зелёный».

**Связано:** `application/{safety_gate_service,deploy_apply_service}.py`;
`harness_tasks/phase_12/Phase_12_result.md` (отклонения).

---

## P2. Именованные пресеты конфигураций действий GUI (save/load YAML)

**Контекст (фидбек пользователя, 2026-08-31):** частые повторяющиеся операции
между двумя базами (например, compare dev↔prod, deploy plan на один и тот же
таргет). GUI хранит только «последние использованные» значения каждого действия —
`gui_settings.json`, ровно один набор на действие (`GuiSettingsStore`,
`presentation/gui/main_window.py:48`). Переключение между несколькими рабочими
наборами (dev↔prod, staging↔prod) требует перенастройки диалога вручную каждый
раз; хочется сохранять настроенные конфигурации в файл и выбирать из файлов.

**Решение по USER_INPUT (2026-08-31):**
- охват — **все** действия GUI (единый механизм, не только «двухбазовые»);
- хранение — **папка пресетов**, один YAML-файл на пресет, выбор из выпадающего
  списка в GUI;
- **только GUI** (CLI уже покрыт флагами + copy-CLI из GUI);
- подключения — **по имени из `connections/`** (секреты остаются зашифрованными
  там, пресеты секретов не содержат).

**Действие:**
- Папка пресетов по умолчанию `presets/` рядом с `connections/` (вне git, как и
  `connections/`); путь настраивается в `config.yaml` → `paths.presets_dir`.
- Формат файла: обёртка `preset_version` / `action` (action_id) / `name` +
  тело по pydantic-моделям `presentation/gui/actions/models.py`
  (`extra="ignore"` — forward-compat по образцу `gui_settings.json`).
- UX: dropdown пресетов текущего действия (место — action panel или шапка
  диалога, решить в плане) + «Сохранить как…» / «Обновить»; выбранный пресет
  подставляется в диалог через существующий `set_settings()`. Назначение
  `gui_settings.json` не меняется — «последние использованные» значения.
- Валидация при загрузке: подключение с указанным именем существует в
  `connections/`, каталоги существуют; ошибка — видимым статусом, не молча.

**Триггер:** зафиксирован — фидбек пользователя от 2026-08-31.

**Связано:** `presentation/gui/actions/{models,registry,dialogs}.py`,
`presentation/gui/widgets/action_panel.py`,
`infrastructure/config/gui_settings.py`, `config.example.yaml`.

**Кандидат:** Phase 15 (полировка GUI в её составе) или отдельная GUI-задача до
неё — не зависит от CD-17..19.

---

## P3. Ротация run-каталогов (после Phase 15.7)

**Контекст (пользователь, 2026-09-04):** Phase 15.7 переводит отчётные команды
(`compare run`, `deploy analyze`, `deploy plan`, `deploy apply`) на уникальные
run-подкаталоги `<output_dir>/<timeline-name>/`, внутри которых сохраняется и
DB-side RE-snapshot (`target/`, `source/`, `rehearsal_re/`). Решено: ничего не
чистить автоматически (прозрачность важнее диска; каталоги — текстовые SQL +
JSON). Но накапливаться они будут неограниченно.

**Действие:** опция ротации, например `--keep-runs N` (хранить последние N
прогонов) и/или чистка старше X дней. Ключевая возможность: имена run-каталогов
генерируются `infrastructure/files/run_naming.py` (TimelineNameGenerator) и
**декодируются в дату/время прогона** — возраст каталога определяется по имени,
без опоры на mtime (который меняется при копировании/синхронизации).

**Триггер:** когда run-каталогов станет достаточно, чтобы объём или шум начали
мешать.

**Связано:** Phase 15.7 (`run_naming.py`, `latest_run_dir`), `harness_tasks/phase_15/Phase_15.7_draft.md`.

**Не блокирует.**

---

## P2. `codebase doctor` — прогон по autodoc-заголовкам: проверка + дозаполнение сигнатур/хешей

**Контекст (пользователь, 2026-09-14, находка шага 16.9-prep):** кодовые базы,
сгенерированные старыми версиями инструмента (или через `yaml apply`), несут
неполные autodoc-заголовки — в частности, у функций нет `object_signature` /
`argument_types`, а `object_key` без `/signature/<hash>`. Свежий RE их пишет —
в результате identity двух сторон не совпадает и компаратор «расщепляет» объекты
на added+removed пары (67 функций на cis_zup, 2026-09-14). Аналогично могут
отставать и другие поля autodoc.

**Действие:** команда вида `db-pm codebase doctor --dir <codebase>`:
1. обходит все `*.sql` с autodoc, проверяет целостность заголовка:
   `object_key` соответствует фактическим schema/type/name файла, сигнатура
   функции вычислима из тела, `object_signature`/`argument_types` согласованы;
2. пересчитывает сигнатуры из SQL-тела (`signature_hash(argument_types)`) и
   дозаполняет недостающие поля autodoc (`object_signature`, `/signature/<hash>`
   в `object_key`, переименование файла при коллизиях перегрузок);
3. dry-run по умолчанию + `--fix` для записи; отчёт что изменено.

**Предварительное условие:** сначала закрыть 16.9 (вычисление сигнатуры из тела
при отсутствии в autodoc на стороне снапшота) — doctor переиспользует тот же
экстрактор аргументов.

**Альтернатива без инструмента:** перегенерация кодовой базы свежим RE — но это
массовая перезапись пользовательских файлов (потеря ручных правок formatting/
комментариев вне autodoc) и требует живой БД.

**Связано:** `infrastructure/sql/autodoc.py` (`update_header`),
`infrastructure/parsing/pg_sql_parser.py` (vertex key из autodoc),
`infrastructure/diff/comparator.py::identity_key`, Phase 16 журнал §4 (16.9).

**Не блокирует деплой, но снижает шум diff'а для старых кодовых баз.**

---

## P3. Канонизация рендера выражений каталогом GP6 (9 view cis_zup)

**Контекст (Phase 16, 2026-09-13):** остаточные CHANGED по view —
`pg_get_viewdef` GP 6 (ядро PG 9.4) рендерит арифметику дат развёрнутыми
CAST-формами: `CAST(CAST('3000-01-01' AS DATE) AS TIMESTAMP) - CAST('1 day' AS
INTERVAL)` vs рукописное `CAST('3000-01-01' AS DATE) - INTERVAL '1 day'`.
Пары конечны и перечислимы — канонизировать по образцу правил Phase 16.7
(normalize_sql, построчная верификация живых пар).

**Триггер:** замечание из прогона, когда шум view начнёт мешать.

**Связано:** `infrastructure/diff/normalize_sql.py`, Phase 16 журнал §4 (16.6–16.7).

---

## P3. qualify-refs не должен трогать комментарии/строки в телах функций

**Контекст (Phase 16, 2026-09-13):** 4 функции cis_zup реально «CHANGED» из-за
того, что qualify-refs при деплое квалифицировал имена таблиц ВНУТРИ
комментариев plpgsql-тел (`-- Очистка таблицы stg_x` → `... cis_stg_zup.stg_x`).
RE-снапшот законно отражает БД, кодовая база — исходный текст: вечный дрейф.

**Действие:** в qualify-refs (regex-проход) исключить `--`-комментарии и
строковые литералы из переписывания.

**Связано:** `application/qualify_refs_service.py`.

---

## P3. Safety-отчёт: подсказка «presence: unknown → выполните ANALYZE»

**Контекст (Phase 16.11, 2026-09-15):** свежесозданные таблицы на GP без
статистики (до ANALYZE) fail-safe-блокируют свои будущие дропы — «таблицы с
данными» при count(*)=0. Пользователь разбирается вручную.

**Действие:** в safety-gate отчёт/лог добавлять рекомендацию ANALYZE для
таблиц с `presence: unknown`/`stale`; кандидат на включение в Phase 17
(post-deploy шаг с ANALYZE).

**Связано:** `application/safety_gate_service.py`, LESSONS §73-контекст,
Phase 16 журнал §4 (16.11).

---

## P2. Исключение схемы `public` из compare — полное игнорирование

**Контекст (пользователь, 2026-09-17):** схема `public` — «общая»: в ней живут
объекты extension'ов (uuid-ossp, pg_trgm и т.п.), утилитные/административные
функции и прочее окружение, которое кодовая база не управляет и не должна
управлять. Текущее обращение с ней в проекте противоречиво:

- **RE включает public целиком**: `GET_SCHEMAS`
  (`infrastructure/database/postgres/queries.py`) фильтрует только `pg_%` и
  `information_schema`; на GP дополнительно `GP_ADMIN_SCHEMAS`. Объекты public
  читаются в кодовую базу как обычные пользовательские.
- **Генератор делает половинчатую уступку**: `sql_generator.py::
  _generate_schema` пропускает только `schema public.sql` («exists by
  default»), но все таблицы/вью/функции внутри public рендерятся.
- **Compare не имеет схемного фильтра для public**: исключаются только
  сервис-схема `__deploy` (`_exclude_service_schema`, Phase 16.8),
  `build=false` (Phase 15.7), имплицитные serial-последовательности
  (Phase 16.10); `snapshot.py` фильтрует по типам (`DIFFED_TYPES`), не по
  схемам. Итог: объекты public диффятся наравне с пользовательскими.
- **Парсинг считает public дефолтом** для неквалифицированных имён
  (`normalize.py`, `pg_sql_parser.py`) — т.е. схема «знаома» инструменту,
  но не выведена из-под управления.

Последствие: постоянный шум added/removed/changed по public между средами
(в БД объекты есть, в кодовой базе их не ведут) и на дев-БД — false REMOVED
с данными → safety-gate violations → заблокированные `deploy plan`/`apply`.

**Решение (пользователь, 2026-09-17):** исключить `public` из сравнения
**полностью** — инструмент не диффует эту схему, как уже не диффует
собственное runtime-состояние (`__deploy`) и админ-схемы GP (LESSONS §71).

**Действие:**

1. В `CompareService` добавить шаг `_exclude_public_schema` по образцу
   `_exclude_service_schema`: удаление объектов public из ОБЕИХ сторон
   in-place + чистка рёбер, задействующих удалённые вершины; summary-ключ
   `ignored_public_schema` (паритет с `ignored_service_schema`).
2. Семантика распространяется на `deploy plan`/`apply`/`analyze` (все
   переиспользуют CompareService): объекты public не попадают в дельту и
   safety-gate — конструкторское намерение «инструмент не управляет public».
3. Согласовать RE: сравнение игнорирует public в любом случае; вопрос,
  читать ли public в кодовую базу при reverse-engineer (оставить как есть
  — информационно — или исключить на уровне `GET_SCHEMAS`) — решить в плане
   фазы. Исключение на уровне RE меняет структуру существующих кодовых баз
   (каталог `public/` перестанет появляться) — учесть в миграции.
4. Рассмотреть обобщение: единый ignore-list схем в CompareService
   (`service_schema` + `public` [+ `GP_ADMIN_SCHEMAS` на GP]) вместо
   точечных методов.

**Открытый вопрос:** кейс «пользователь сознательно моделирует свои объекты
в public» — полное игнорирование лишает такие объекты coverage в diff/deploy.
Базовое решение безусловное (по фидбеку 2026-09-17); escape-hatch
(например `compare.ignore_schemas` в config.yaml со значением по умолчанию
`["public"]`) — опционально, если кейс проявится.

**Триггер:** зафиксирован — фидбек пользователя от 2026-09-17 (дев-БД GP,
шум/блокировки по public).

**Связано:** `application/compare_service.py` (`_exclude_service_schema` —
образец, Phase 16.8), `infrastructure/database/postgres/queries.py::
GET_SCHEMAS`, `infrastructure/sql/sql_generator.py::_generate_schema`,
`harness_docs/harness_tasks/2026-09-17/20260917_001_deploy_reset_draft.md` §7 (риск
спец-обработки public при сбросе — решается совместно), LESSONS §71.

**Не блокирует** деплой на схемах, управляемых кодовой базой; до закрытия
даёт ложные блокировки на БД, где public содержит объекты/данные.

---

## P3. Захват ACL (прав/владельцев) в RE и кодовую базу — pg_dump-подход

**Контекст (пользователь, 2026-09-17, из задачи deploy reset):** инструмент не
знает о правах доступа вообще:

- RE читает только структуру: `GET_SCHEMAS` возвращает `nspname` + комментарий;
  объектные каталог-запросы тоже не читают `relacl`/`proacl`/`nspowner`;
- рендер кодовой базы (`sql_generator.py` + `*.sql.j2`) — только структурный
  DDL (`CREATE SCHEMA "<name>";`, `COMMENT ON SCHEMA`), без
  `GRANT`/`REVOKE`/`ALTER … OWNER TO`/`ALTER DEFAULT PRIVILEGES`;
- слот `"grant": 6` в `TYPE_PRIORITIES` (`infrastructure/graph/
  topological_sort.py`) зарезервирован, но объекта с таким типом не существует.

Последствие: любой деплой в «чистую» БД (validation temp-БД, rehearsal-БД,
reset + повторный деплой, новый кластер) создаёт объекты «голыми» — владелец =
deploy-пользователь, права прикладным ролям не выдаются. `deploy reset`
(draft 2026-09-17) закрывает проблему частично (content-drop сохраняет
schema-level ACL + артефакт `reset_acl_snapshot.sql`), но объектные GRANT'ы
и исходные владельцы объектов всё равно теряются (D10 draft'а).

**Цель:** как pg_dump — вычитывать привилегии из каталога и фиксировать их в
кодовой базе как управляемые объекты, чтобы деплой воспроизводил ролевую
модель в любой целевой БД.

**Действие (эскиз, уточнить в плане фазы):**

1. RE: читать `pg_namespace.nspowner`/`nspacl`, `pg_class.relacl`,
   `pg_proc.proacl`, `pg_default_acl` (через `aclexplode`) и рендерить
   per-schema файл вида `<schema>/grants.sql` (или `schema <name>.grants.sql`)
   с `GRANT … ON SCHEMA`, объектными `GRANT …`, `ALTER … OWNER TO`,
   `ALTER DEFAULT PRIVILEGES`. Per-schema файл проще и достаточен для MVP;
   per-object — если понадобится точечный diff.
2. Новый тип вершины `grant` (приоритет 6 уже зарезервирован — применяется
   последним, когда все объекты созданы). По природе идемпотентен: повторный
   GRANT/ALTER OWNER — no-op.
3. Autodoc-заголовок как у остальных объектов (включая `project.build`).
4. compare/diff: решить в плане — включать `grant` в `DIFFED_TYPES` или
   исключить из сравнения на MVP (как extensions/database_settings); учесть
   пересечение с ignore-списком схем (public, сервисная схема — см. запись
   P2 «Исключение public из compare»).
5. Роли: GRANT'ы ссылаются на кластерные роли (`pg_roles`), которые не
   являются объектами БД и инструментом не управляются. Применение —
   fail-soft: отсутствующая роль → WARN и пропуск statement'а, иначе деплой
   на кластер без роли упадёт. Строгий режим — опцией позже.
6. REVOKE-дрейф (право отозвали в БД, в кодовой базе осталось): MVP — не
   обрабатывать; полный цикл требует diff'а grant-объектов и генерации REVOKE.

**Триггер:** переход от дев-цикла к деплою в среды с ролевой моделью
(app-роль с ограниченными правами, staging/prod), где «голые» объекты
нарушают безопасность; либо перенос кодовой базы на новый кластер.

**Связано:** `harness_docs/harness_tasks/2026-09-17/20260917_001_deploy_reset_draft.md`
(D9/D10 — обходной путь reset'а), `infrastructure/graph/topological_sort.py`
(`TYPE_PRIORITIES["grant"]`), `infrastructure/database/postgres/queries.py`
(`GET_SCHEMAS`), `infrastructure/sql/sql_generator.py`,
`infrastructure/diff/snapshot.py` (`DIFFED_TYPES`).

**Не блокирует** деплой; до закрытия права восстанавливаются вручную
(`reset_acl_snapshot.sql` при reset) либо внешними скриптами.

---

## P3. Приоритетная очередь Кана в `sort_by_type_and_topology` (явная зависимость бьёт type-priority)

**Контекст (находка 2026-10-27, этап 3 задачи 20261023_588 qr-проекта):**
`sort_by_type_and_topology` (`infrastructure/graph/topological_sort.py:93`)
сортирует вершины по ключу `(type_priority, topo_index, object_key)` —
приоритет типа доминирует над топологией даже при наличии явного
ребра-зависимости. Реальный кейс: `trigger` (3) деплоился бы раньше `function`
(5), хотя ребро trigger → function строится парсером (вызов
`EXECUTE FUNCTION …` в теле триггера). Обходной путь (до 2026-11-03):
`build: false` на 17 триггерах qr-проекта. Другой латентный кейс того же
класса: выраженный индекс с функцией (`index=3` раньше `function=5`).

**Быстрый фикс — ВЫПОЛНЕН (2026-11-03, задача 20261028_001):**
`TYPE_PRIORITIES["trigger"]` 3 → 6 (коммит `80e54bc`); `build: false` снят
с 17 триггеров, `deploy validate` qr 584/584. См.
`harness_tasks/2026-10-28/20261028_001_trigger_deploy_order_result.md`.
Очередь Кана ниже остаётся актуальной для остальных конфликтов класса
(например, `index=3` < `function=5`).

**Действие:** заменить двухпроходную сортировку (topological_sort + sorted по
type_priority) на алгоритм Кана с приоритетной кучей: среди «готовых» вершин
(все рёбра-зависимости закрыты) выбирать минимальную по
`(type_priority, object_key)`.

- Явная зависимость доминирует: вершина не готова, пока не закрыты её рёбра —
  trigger→function, index→function разрешаются естественно, без правки
  приоритетов типов.
- Несвязанные вершины (disconnected) сидят в куче с типовым приоритетом —
  поведение «sequence раньше table при неявной nextval-зависимости без ребра»
  сохраняется (комментарий в `sort_by_type_and_topology`).
- Детерминизм: ключ кучи `(type_priority, object_key)`; проверить, что отказ
  от topo_index как вторичного ключа не делает порядок внутри типа
  недетерминированным.
- **Осторожно:** алгоритм меняет деплой-порядок там, где есть рёбра между
  типами с разным приоритетом (например, view(4), зависящая от function(5):
  сейчас view раньше функции, с кучей — функция раньше). Обязателен полный
  регресс (unit 1320+) и `deploy validate` на PG/GP/CH-проектах.

**Триггер:** первый реальный конфликт порядка, который нельзя починить
точечной правкой TYPE_PRIORITIES (или появление второго типа-исключения
в духе trigger).

**Связано:** `infrastructure/graph/topological_sort.py` (`TYPE_PRIORITIES`,
`sort_by_type_and_topology`), qr-план `harness_tasks/2026-10-26/
20261023_588_dbpm_constraint_index_support_plan.md` (этап 3, вариант 2),
checkpoint `harness_checkpoints/20261024_001_checkpoint.md`.

---

## P3. Compare между средами при параметризации деплоя (renamed-картина object_key)

**Контекст (диалог 2026-10-27, задача 20261027_001):** планируется механизм
подстановки параметров `{{param}}` при деплое (`dbpm.params.yaml`, подстановка
до парсинга — до построения графа). Если разные среды разрешают параметры
по-разному (реальный кейс пользователя: деплой из dev уходит в разные схемы —
по схеме на каждый воркспейс), то `object_key` одних и тех же объектов в этих
средах различаются, и compare покажет added+removed-пары («renamed»), а не
CHANGED.

**Решение (пользователь, 2026-10-27):** на MVP осознанно принять эту картину;
механизм сопоставления объектов через границы сред (нормализация имён,
маппинг схем/воркспейсов, сравнение с учётом параметризации) — придумать
потом, когда шум станет реальной помехой.

**Триггер:** регулярный compare dev↔workspace-сред, где renamed-шум мешает
интерпретации отчёта.

**Связано:** `harness_tasks/2026-10-27/20261027_001_deploy_param_substitution_plan.md`
(согласованные решения, п.8).

---

## P2. Этап 1 плана 588: constraint-объекты и взаимные FK в дельте

**Контекст (пункт 3 плана 20261028_001, решение не принято):** этап 1 плана
задачи-потребителя 20261023_588 (qr-db-miroslav-asisay) — поддержка
constraint-объектов: взаимные FK `qr_identity.users ↔
qr_marketplace.companies` и `qr_marketplace.service_tasks ↔
qr_marketplace.service_task_bids` не выражаются inline REFERENCES (цикл) —
нужен ALTER-путь в дельте (сейчас constraint-объекты, как extensions, вне
дельты — см. gaps 20261024_001).

**Триггер:** следующий этап работ по плану 588 / первый деплой qr-проекта,
где взаимные FK нужны на чистой БД.

**Связано:** план 588 (этап 1) в qr-репо —
`harness_tasks/2026-10-26/20261023_588_dbpm_constraint_index_support_plan.md`.

## P3. RE не выгружает триггеры

**Контекст (попутная находка 2026-10-27, план 20261028_001):** reverse-engineer
рендерит таблицы, функции, последовательности и (с 2026-10-24) индексы, но не
триггеры — в кодовую базу они попадают только вручную (в qr-проекте 17 файлов
триггеров добавлены руками). Новый RE-проект потеряет триггеры молча.

**Триггер:** первый RE-прогон по БД с триггерами.

## P3. GP-регресс после правки приоритета trigger

**Контекст (result 20261028_001):** `TYPE_PRIORITIES["trigger"]` 3 → 6 — общая
правка деплой-порядка; PG-регресс пройден (qr 584/584), GP/CH не гонялись.
Ожидаемо нулевое влияние на GP: row-триггеры Greenplum не поддерживает,
приоритеты остальных типов не менялись.

**Действие:** прогнать GP-деплой при следующем плановом GP-прогоне — вопрос
снять.

## P3. Snowflake: key-pair аутентификация (сервисные аккаунты)

**Контекст (решение по draft 20261103_002, Phase 21):** MVP аутентификации
Snowflake — externalbrowser (браузерная SSO) + пароль-fallback. Key-pair
(файл приватного ключа, обычно зашифрованный) нужен для сервисных/CI
аккаунтов без интерактивного входа: генерация/парсинг ключа, пароль ключа
через крипту `crypto__…`, проброс в `snowflake.connector.connect`.

**Триггер:** первый CI/сервисный сценарий подключения к Snowflake.

## P3. Snowflake: парольный аутентификатор в списке GUI-диалога

**Контекст (задача 20261208_001):** в диалоге подключения список Authenticator
содержит только `externalbrowser` (решение пользователя: «пока один»).
Адаптер уже поддерживает `authenticator: snowflake` + пароль
(`build_connect_kwargs`), но такой файл из GUI не создать. Побочное
следствие: файл с паролем и без `authenticator` при первом пересохранении в
GUI получит `externalbrowser`.

**Действие:** добавить пункт «Пароль» (`snowflake`) в
`ConnectionDialog.SNOWFLAKE_AUTHENTICATORS`, показывать поле пароля по
выбранному аутентификатору.

**Триггер:** первый аккаунт Snowflake без браузерного SSO.

## P3. GUI: «Тест соединения» в фоновом потоке

**Контекст (LESSONS §11, задача 20261208_001):** кнопка «Тест соединения»
вызывает `adapter.connect()` синхронно в UI-потоке. Для Snowflake с
`externalbrowser` диалог не отвечает, пока пользователь не завершит вход в
браузере (или не истечёт таймаут драйвера); сейчас смягчено подсказкой.

**Действие:** вынести проверку в `QRunnable` (образец — action panel,
LESSONS §42: сильные ссылки на worker, bound-метод в `connect`), статус
«жду входа в браузере».

**Триггер:** первое замечание о «зависшем» диалоге.

## P3. GUI: подпись «SSH туннель:» остаётся на экране при Direct-подключении

**Контекст (находка 20261208_001, LESSONS §81):** `QFormLayout` не прячет
подпись строки, когда скрыто её поле, — при Direct-подключении под
чекбоксом drop-схем висит «SSH туннель:» с пустой строкой. Существует с тех
пор, как в диалоге появилась SSH-группа; в 20261208_001 исправлено только для
новой строки Snowflake.

**Действие:** хранить подпись как атрибут и скрывать вместе с `ssh_group`
(по образцу `sf_group_label`).

**Триггер:** ближайшее изменение диалога подключения.

## P3. Snowflake: батч-чтение INFORMATION_SCHEMA (замер 2026-12-09)

**Контекст (задача 20261209_001):** сейчас на каждый объект — один SELECT
`INFORMATION_SCHEMA.COLUMNS`; замер на живой базе — ~0,95–1 с на объект.
266 view — 4,5 минуты, 451 таблица — 9,5 минуты, 974 объекта (`CIS_DMT_PER`) —
~16 минут, полная база (~900 объектов в 5 схемах / 71 схема) — десятки минут.

**Действие:** читать колонки одной выборкой на схему (или базу) — группировка
по `TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION`, вместо запроса на объект;
ограничения уже переведены на три `SHOW … KEYS` на схему. Замерить время и
число запросов до/после.

**Триггер:** полный прогон базы (несколько крупных схем) или жалоба на
длительность.

## P3. Snowflake: живая проверка FK (в DEV_CIS FK не встречались)

**Контекст (2026-12-09):** в пяти схемах DEV_CIS (`CDS_DWH`, `CIS_DMT_EMI`,
`CIS_DMT_IRS`, `CIS_DMT_PER`, `CIS_DSP_PER`) `SHOW IMPORTED KEYS` вернул 0
строк. Рендеринг FK и составных FK подтверждён только юнит-тестами
(`SHOW IMPORTED KEYS` → `FOREIGN KEY (a, b) REFERENCES s.t (x, y)`).

**Действие:** прогнать RE на схеме с FK (или создать тестовую пару таблиц с
составным FK в тестовой БД) и проверить `ALTER TABLE … ADD CONSTRAINT` в
сгенерированных файлах.

**Триггер:** первая схема с FK на живом аккаунте.

## P3. Snowflake: кэш SSO-токена не срабатывает (externalbrowser)

**Контекст (LESSONS §84, 2026-12-09):** записи `ID_TOKEN` в Credential Manager
нет, драйвер открывает браузер при каждом connect; вход быстрый за счёт живой
сессии IdP, но неинтерактивные прогоны (CI, MCP) требуют браузера.

**Действие:** key-pair аутентификация (уже P3 выше) как основной путь для
сервисных аккаунтов; либо исследовать, возвращает ли сервер `idToken` при
SAML-входе на этом аккаунте (настройки IdP/`client_store_temporary_credential`).

**Триггер:** первый неинтерактивный сценарий (CI/MCP) с Snowflake.

## P2. object_key: префикс каталога должен зависеть от СУБД (pg_/gp_/sf_/ch_/mssql_)

**Контекст (2026-12-09, live-смоук Snowflake):** все autodoc-заголовки
Snowflake-кодовой базы содержат `object_key: pg_database/DEV_CIS/...` —
жёстко зашитый префикс PG. Ключ должен отражать СУБД: `pg_database`
(PostgreSQL), `gp_database` (Greenplum), `sf_database` (Snowflake),
`ch_database` (ClickHouse), `mssql_database` (MSSQL).

**Где зашито / что затронуть:**
- `infrastructure/sql/autodoc.py:113` — `_build_object_key`, литерал
  `pg_database/`; префикс нужно передавать параметром через `build_autodoc`.
- `infrastructure/sql/sql_generator.py` — `generate_scripts(...,
  object_catalog=...)`: добавить `db_type`/`catalog_prefix`; вызовы в
  `application/reverse_engineer.py` (у сервиса есть `conn_cfg.type`) и в
  тестах.
- `application/yaml_apply_service.py` (строки ~350, 380, 475, 520, 552) —
  тот же литерал; префикс по `target_db_type`.
- `infrastructure/diff/comparator.py:41` — разбор `pg_database/<catalog>/`
  заменить на общий (`^[a-z]+_database/`), иначе compare/дельта перестанут
  видеть каталог нового типа.
- `domain/graph.py:47`, `infrastructure/sql/autodoc.py` (docstring) — примеры
  в описаниях.

**Совместимость:** `object_key` — часть идентичности в графе и дельте; старые
кодовые базы с `pg_database/...` должны читаться без изменений (обратный
разбор — по общему шаблону), новые не-PG базы получают свой префикс. Смена
префикса меняет ключи — для затронутых кодовых баз нужна перегенерация
(`reverse-engineer`), иначе compare увидит «всё добавлено/удалено».

**Проверки:** юнит на каждый тип (`pg_database`, `gp_database`,
`sf_database`, `ch_database`, `mssql_database`); compare PG↔PG без
изменений; Snowflake RE → `sf_database/DEV_CIS/...`; yaml apply GP →
`gp_database/...`.

**Триггер:** ближайшая работа с не-PG кодовой базой (деплой или compare
Snowflake), либо первый деплой Snowflake.
