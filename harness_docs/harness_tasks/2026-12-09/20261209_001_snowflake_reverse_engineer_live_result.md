# Phase 21 — live-смоук Snowflake: «Создать проект базы» (reverse-engineer) на реальном аккаунте (result)

> Контекст:
> - `harness_docs/harness_tasks/2026-12-09/20261209_001_snowflake_reverse_engineer_live_plan.md`
>   — план и решения (1–19).
> - `harness_docs/harness_tasks/2026-11-03/20261103_002_snowflake_connect_re_result.md`
>   — Phase 21: S1–S4, чек-лист live-смоука.
> - `harness_docs/harness_tasks/2026-12-08/20261208_001_snowflake_connection_dialog_result.md`
>   — параметры Snowflake в GUI.
> - `LESSONS_LEARNED.md` §82–84 — находки этого смоука.

**Дата:** 2026-12-09
**Статус:** **закрыт 2026-12-09.** Инструментальная часть, живая проверка
таблиц/view/процедур/графа и полный GUI-прогон по пяти схемам выполнены
(1837 файлов, граф валиден). Разовые хвосты (FK на живых данных, батч-чтение,
префикс `object_key` в генераторе, кэш SSO-токена) — в BACKLOG с триггерами.

---

## Что сделано (коммиты)

| Коммит | Содержание |
|---|---|
| `40f9fa8`, `731e804`, `602b34d` | план, дополнения по согласованию, статус |
| `b7318c5` | Адаптер: `SHOW … IN`, pyformat `%(name)s`, `kind = TABLE`, пропуск встроенных рутин, запрос view из полного `CREATE … AS`, сигнатуры рутин, `CURRENT_DATABASE()`, экранирование имён, белые списки запросов, фильтр схем |
| `3cb9686` | Неквотированные имена колонок view fold'ятся в UPPER перед сверкой с `INFORMATION_SCHEMA` (live-находка) |
| `194a65e` | Фильтр схем: `schemas` у сервиса, `--schemas` в CLI, поле «Схемы» в диалоге «Создать проект базы», Copy CLI; заголовок без «PG» |
| `84d043b` | `read_only`: поле подключения и чекбокс; deploy validate/apply/reset, init-service-schema, MCP `run_script` отказывают до подключения |
| `5552618` | «Выбрать…» — список схем подключения в фоновом потоке (`SchemaPickerDialog`, `SchemaListWorker`, `list_schema_names`) |
| `a101fae` | Ограничения через `SHOW PRIMARY / IMPORTED / UNIQUE KEYS` вместо `INFORMATION_SCHEMA.KEY_COLUMN_USAGE` (live-находка 002003); составные ключи; один проход на схему |
| `374e478` | `GET_DDL(..., TRUE)` — процедуры/функции в кодовой базе с полным именем (по умолчанию Snowflake отдаёт имя без схемы) |
| `3b1e42c` | GUI: детальный прогресс чтения структуры — строка «прочитано N объектов» в логе статуса и бегущая (indeterminate) полоса; канал `detail` в сервисе и worker, необязательный `set_structure_progress` у Snowflake-адаптера |

## Live-прогоны

Все прогоны — чтение метаданных; файлы только локально. Подключение
`connections/DEV_CIS.yaml`: `read_only: true`, warehouse/role из файла,
`authenticator: externalbrowser`.

| Прогон | Схемы | Объекты | Операторы (адаптер) |
|---|---|---|---|
| CLI | `CIS_DSP_PER` | 266 view | SELECT 267, SHOW 7, прочих 0 |
| CLI | `CDS_DWH` | 451 таблица | SELECT 452, SHOW 10, прочих 0 |
| CLI | `CIS_DMT_EMI`, `CIS_DMT_IRS`, `CIS_DSP_PER` | 51+20 таблиц, 8+266 view | SELECT 374, SHOW 28, прочих 0 |
| CLI (точечно) | `CIS_DMT_PER` — только процедуры | 30 пользовательских процедур (перегрузка `SP_BUILD_WD_REP_SF` — 2 файла) | 30 GET_DDL через адаптер, 6,6 с; 30 файлов, все `CREATE` со схемой |
| GUI (`db-pm-gui`) | `CIS_DMT_PER` (полный прогон) | 697 таблиц, 277 view, 30 процедур | Завершён за ~20 минут: 1005 файлов, процедуры со схемой, двойных `CREATE` нет |

Итоговое дерево `C:/temp/db-pm-output/2026-12-09/DEV_CIS`: **1837 файлов,
1219 таблиц, 551 view, 30 процедур**, 5 схем + `__deploy`; двойных `CREATE VIEW`
— 0; `graph build` — 1837 вершин, 1716 рёбер; `graph validate` — циклов и
висячих ссылок нет. Таблицы: 451 PK в `CDS_DWH`, 10 852 `DEFAULT`, комментарии
колонок и таблиц на месте; составной PK из 7 колонок — в порядке
`key_sequence`. Процедуры `CIS_DMT_PER`: 30 файлов, в каждом один `CREATE`,
все имена со схемой. Манифест: `db_type=snowflake`, `database=DEV_CIS`,
`generated_at` — 13:31:47 локального времени.

## Находки живого прогона

1. **`SHOW … IN`** — без `IN` Snowflake отвечает syntax error (находка плана 1);
   подтверждено, исправлено.
2. **`%(name)s`** — единственная рабочая привязка драйвера; `:name` и `?` нет.
3. **Встроенные рутины** — `SHOW PROCEDURES` возвращает 34 встроенные
   процедуры на схему; `is_builtin = 'Y'` пропускаются, GET_DDL по ним не
   идёт.
4. **`text` view** — полный `CREATE … AS <query>`; извлекается запрос после
   `AS` верхнего уровня, у CTE-вью результат начинается с `WITH`; один
   `CREATE` на файл.
5. **Регистр идентификаторов** — неквотированные имена Snowflake fold'ит в
   UPPER (`partition_date` → `PARTITION_DATE`); сравнение списка колонок
   ведётся в пространстве идентификаторов (`LESSONS §83`).
6. **`KEY_COLUMN_USAGE` недоступна роли** — `002003 … not authorized` с ролью из
   подключения, при этом `COLUMNS` и `TABLE_CONSTRAINTS` читались. Ограничения
   переведены на `SHOW PRIMARY / IMPORTED / UNIQUE KEYS`: без warehouse, без
   INFORMATION_SCHEMA-прав, один проход на схему, составные ключи сохраняются
   (`LESSONS §82`).
7. **`SHOW TABLES` на этом аккаунте view не возвращает** — view приходят
   только из `SHOW VIEWS`; фильтр `kind = TABLE` оставлен как защита, в логе
   пропусков не было.
8. **Кэш SSO-токена не срабатывает** — записи `ID_TOKEN` в Windows Credential
   Manager нет, драйвер 3.18.1 при каждом `externalbrowser`-connect строит
   SSO-URL и вызывает браузер; вход завершается за ~1 с, пока жива сессия
   Microsoft. `client_store_temporary_credential` оставлен, но «connect без
   браузера» на этом аккаунте не подтверждается (`LESSONS §84`).
9. **Задержка журнала** — `INFORMATION_SCHEMA.QUERY_HISTORY` показывает запросы
   с задержкой (в момент проверки видно только последние ~70 с сессии) и
   смешивает сессии пользователя. Атрибуция — по `SESSION_ID`: у наших сессий
   warehouse из подключения и только SELECT/SHOW; служебные `ALTER SESSION …
   autocommit`, `COMMIT`, `USE WAREHOUSE` отправляет драйвер при открытии
   сессии, не адаптер.
10. **`GET_DDL` по умолчанию не квалифицирует имя** — `CREATE OR REPLACE
    PROCEDURE "SP_FA_BUILD"(…)` без схемы; с третьим аргументом `TRUE` —
    `DEV_CIS.CIS_DMT_PER.SP_FA_BUILD(…)`. Исправлено (`374e478`); проверено на
    всех 30 процедурах `CIS_DMT_PER` (`LESSONS §85`). Процедуры: `SHOW
    PROCEDURES` + `GET_DDL` по сигнатуре из `arguments` (`RETURN …`
    отбрасывается), перегрузки — отдельные файлы с хешем сигнатуры, в каждом
    файле один `CREATE`.

## Гарантия «только чтение» — доказательства

- Драйвер вызывается в адаптере в четырёх местах (`PING`, `_show`, `_exec`,
  `run_query`); на каждом — проверка до отправки. Reverse-engineer может
  отправить только 10 команд SHOW (перечни + ключи) и 4 шаблона SELECT
  (`queries.py`, белые списки `SHOW_COMMANDS` / `RE_STATEMENTS`).
- `run_query` (MCP, профайлинг) пропускает один стейтмент, классифицированный
  read-only; DDL/DML/`CALL`/`COPY`/многостейтментные скрипты отклоняются до
  драйвера (тесты).
- Все пишущие методы адаптера — заглушки `NotSupportedError`.
- `read_only: true` в подключении: deploy validate/apply/reset,
  init-service-schema и MCP `run_script` отказывают до подключения.
- Live-счётчик адаптера по каждому прогону: `прочих: 0`; серверный журнал по
  нашим `SESSION_ID` — только SELECT/SHOW.

## Проверки

- `uv run --no-sync pytest` — **1462 passed, 14 skipped, 45 deselected**
  (строкa итогов; код выхода pytest на машине автора ненадёжен); ruff чисто.
- `db-pm reverse-engineer --help` — ключ `--schemas` виден.
- Живые прогоны — только чтение; `deploy …` не запускались.

## Известные ограничения / NOT done

1. FK на живых данных не встретились ни в одной из пяти схем — рендеринг FK
   и составных FK подтверждён юнит-тестами, не живой базой (BACKLOG P3).
2. Кэш SSO-токена не работает на этом аккаунте (см. находку 8); каждый запуск
   вызывает браузерный flow (BACKLOG P3, key-pair — там же).
3. Комментарии колонок в `CIS_DSP_PER` отсутствуют в самой БД — 0 комментариев
   в файлах отражает источник.
4. Батч-чтение INFORMATION_SCHEMA не делалось: замер — ~0,95–1 с на объект;
   полная база (~900 объектов) — 15+ минут, поэтому задача вынесена в BACKLOG
   (P3). Для борьбы с «тишиной» в UI добавлен детальный прогресс (`3b1e42c`).
5. **`object_key` в autodoc — с префиксом PG.** Все файлы Snowflake-кодовой
   базы содержат `object_key: pg_database/DEV_CIS/...` — префикс зашит в
   `infrastructure/sql/autodoc.py`; для Snowflake ожидается `sf_database/...`
   (аналогично `gp_`/`ch_`/`mssql_`). Записано в BACKLOG (P2). Для уже
   сгенерированного дерева применён разовый скрипт (вне репозитория),
   граф пересобран; правильное исправление — в рамках P2.
6. Прогон `CIS_DMT_PER` через инструмент не влезает в лимит 10 минут; полный
   прогон выполнен пользователем в GUI (~20 минут) — успешно.

---

*Файл: `harness_docs/harness_tasks/2026-12-09/20261209_001_snowflake_reverse_engineer_live_result.md`*
