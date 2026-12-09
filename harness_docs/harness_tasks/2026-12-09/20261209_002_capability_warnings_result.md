# Предупреждение «функция не реализована для типа подключения» (result)

> Контекст:
> - `harness_docs/harness_tasks/2026-12-09/20261209_002_capability_warnings_plan.md`
>   — план и решения 1–11.
> - `harness_docs/harness_tasks/2026-12-09/20261209_001_snowflake_reverse_engineer_live_result.md`
>   — исходное поведение нереализованных методов Snowflake.
> - `LESSONS_LEARNED.md` §86 — урок этой задачи.

**Дата:** 2026-12-09
**Статус:** выполнено, тесты зелёные.

---

## Что сделано

| Слой | Изменение |
|---|---|
| Контракт адаптера | `DatabaseAdapter.capabilities` (`frozenset` ключей `CAP_*`, base.py); матрица: PG/GP — всё кроме фильтра схем, CH — всё кроме фильтра, Snowflake — только RE и фильтр схем |
| Реестр | `registry.capabilities_for(db_type)` — без создания адаптера и без I/O; неизвестный тип → `DatabaseError` |
| Проверка | `application/capabilities.py`: `CapabilityError` + `require_capability(cfg, capability, action)`; неизвестный тип тоже даёт `CapabilityError` |
| Сервисы (до connect) | deploy validate; deploy plan и apply; reset (collect + execute); init-service-schema; profile; MCP `explain`/`run_script` |
| Reverse-engineer | создание адаптера в `try` → `DatabaseError` из реестра становится `ReverseEngineerError` (CLI без traceback) |
| CLI | `CapabilityError` → `✗ <message>`, exit 2 (validate/plan/apply/reset/init/profile) |
| GUI, диалоги | подпись под «Подключение» у deploy-действий обновляется при смене подключения |
| GUI, запуск | `_on_execute`: проверка до создания worker — `QMessageBox.warning`, worker не стартует, строка в лог статуса |
| MCP | `deploy_apply`/`deploy_reset` → `{"status": "rejected", "error": ...}`; `explain`/`run_script` — сообщение `CapabilityError` |

Порядок проверок: capability → `read_only` → сервисные гейты.

## Поведение

| Действие | Snowflake |
|---|---|
| reverse-engineer, compare, deploy analyze | работают (read-only) |
| deploy validate / plan / apply | отказ **до** connect: «Функция «deploy validate» не реализована для типа подключения «snowflake» (подключение «DEV_CIS»)» |
| deploy reset / init-service-schema | то же, до connect |
| profile | то же (`CapabilityError` вместо «нет профайлера» для неизвестного типа) |
| MCP `explain`, `run_script`, `deploy_apply`, `deploy_reset` | отказ; deploy-инструменты — `{"status": "rejected"}` |
| YAML `type: mssql` в RE | `ReverseEngineerError` «Неподдерживаемый тип БД…», CLI exit 1 без traceback |

## Проверки

- `uv run --no-sync pytest` — **1487 passed, 14 skipped, 45 deselected**;
  ruff чисто.
- Новые тесты: `test_capabilities.py` (матрица, реестр, сообщение),
  `test_capability_gates.py` (сервисы не создают адаптер, CLI exit 2 и clean
  error), GUI offscreen (подпись в диалоге, warning при запуске без worker),
  MCP (`rejected` для deploy-инструментов), профилирование (обновлён ожидаемый
  тип ошибки).

## Известные ограничения

1. MCP `explain`/`run_script` отдают сообщение через ошибку инструмента, а не
   `{"status": "rejected"}` — их возвращаемые типы не словари; сообщение
   содержит тот же текст.
2. GUI предупреждает и блокирует запуск, но не скрывает действие из списка —
   по плану (OUT of scope).
3. Матрица — ручные `ClassVar`; новый адаптер или новая возможность требует
   правки матрицы и теста (это осознанно: флаги закреплены тестами по типам).

---

*Файл: `harness_docs/harness_tasks/2026-12-09/20261209_002_capability_warnings_result.md`*
