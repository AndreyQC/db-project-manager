# Snowflake: трёхчастные lineage-ссылки и `from"..."` в SQL-парсере графа (result)

> Контекст:
> - карточка Data Graph Tauri `20261224_482_bkg` (`DEV_CIS`) — 44 изолированные
>   view, 851 изолированная таблица;
> - `harness_docs/harness_checkpoints/20261209_002_checkpoint.md` — состояние
>   Phase 21 перед правкой.

**Дата:** 2026-12-26
**Статус:** выполнено, тесты зелёные; граф `DEV_CIS` пересобран.

---

## Что сделано

| Файл | Изменение |
|---|---|
| `infrastructure/parsing/pg_sql_parser.py` | `_qualified_name_variants`: ключи bare / `schema.name` / `catalog.schema.name` (lowercase, пустые части пропускаются); используется в `_build_names_index` и `_build_overload_index`; first-wins (`setdefault`) сохранён; qualified-ключи overload-index тоже lowercase |
| `infrastructure/parsing/normalize.py` | кавычка между словесными символами → пробел (`from"CIS"` → `from cis`, `JOIN"CIS"` → `join cis`); остальные `"` удаляются, `"schema"."object"` остаётся одним токеном; пробелы вокруг точки между quoted-идентификаторами схлопываются |
| `tests/unit/test_pg_sql_parser.py` | 5 новых тестов: трёхчастный `FROM`, 6 ссылок в одном view, `from"..."`, `JOIN"..."`, границы токенов в `get_normalized_file_content` |

Коммит кода: `a4b91f5` (`fix(parser): трёхчастные ссылки Snowflake и граница
токена from"..."`).

---

## Проверки

- `uv run --no-sync pytest -q` — **1494 passed, 14 skipped, 45 deselected**
  (код выхода 1 — известный артефакт Windows-процесса, не падение тестов).
- `uv run --no-sync ruff check .` — All checks passed.
- `db-pm graph build --dir ...\DEV_CIS` — граф пересобран из существующей
  кодовой базы (повторный `reverse-engineer` не требовался).

---

## `DEV_CIS`: до / после пересборки

| Метрика | До | После |
|---|---:|---:|
| Вершин | 1837 | 1837 |
| Рёбер | 1716 | 1734 (+19, −1) |
| Изолированных view | 44 | 35 (−9) |
| Изолированных таблиц | 851 | 846 (−5) |

- 8 изолированных view получили рёбра (6 в `CIS_DMT_EMI`, `LU_CUS_PROXI_CATEGORY_2`,
  `V_OPSBI_DM_IRS_SPEEDOFPRODUCTION`); `V_OPSBI_DM_MA_DATE` — ребро после фикса
  `from"..."`; 3 уже связанные view получили по недостающему ребру.
- Перестали быть изолированными 5 таблиц: `LU_EMI_API_EXPORT`,
  `LU_EMI_API_REPORT_TYPE`, `LU_CUS_PROXI_CATEGORY_2_PRD20261208`,
  `LU_SAD_DISCOUNT_TYPE_PRD20261208`, `IN_IRS_MD_SPEEDOFPRODUCTION`.
  `LU_TIM_SAD_MAT_AVAILABILITY` — view (в исходном графе уже с ребром), не
  таблица; отсюда 5, а не 6.
- Удалено 1 ложное ребро: `DEPENDS_ON/call` между перегрузками
  `SP_BUILD_WD_REP_SF` (`f293ec76` → `ede6d463`). Оно возникало из-за
  uppercase qualified-ключа overload-index: имя из `CREATE`/`COMMENT ON`
  матчилось как вызов через first-wins.

---

## Известные ограничения / вне рамок

1. 34 view ссылаются на схемы/объекты, отсутствующие в выгруженном коде
   (`CIS_STG_T1D`, `CIS_DWH`, `CIS_DMT_ECM`, `CIS_STG_EMI`, `PRD_CDS.CDS_DSP` и т.п.).
2. 846 таблиц по-прежнему изолированы (листовые/входные, не упоминаются в
   `FROM`/`JOIN` кодовой базы).
3. `V_LOAD_CAF_EXCLUDED_SHIP_TO` — литеральный `union all`, табличных ссылок нет.
4. `reverse-engineer` не перезапускался: исходники уже содержали трёхчастные
   ссылки; правка только в парсере графа.

---

*Файл: `harness_docs/harness_tasks/2026-12-26/20261226_001_snowflake_three_part_refs_result.md`*
