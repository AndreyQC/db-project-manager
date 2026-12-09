# Предупреждение «функция не реализована для этого типа подключения» (plan)

> Контекст:
> - `harness_docs/harness_tasks/2026-12-09/20261209_001_snowflake_reverse_engineer_live_result.md`
>   — текущее поведение нереализованных методов Snowflake.
> - `harness_docs/harness_tasks/BACKLOG.md` — P2 `object_key`, P3 батч-чтение,
>   FK, кэш токена.
> - `infrastructure/database/base.py`, `registry.py` — контракт адаптера.
> - `application/{deploy_service,deploy_apply_service,schema_reset_service,service_schema_initializer,profiling_service,mcp_service}.py`
>   — пишущие сервисы.
> - `presentation/gui/main_window.py`, `presentation/gui/actions/*` — панель действий.
> - `LESSONS_LEARNED.md` §11 (блокировка UI), §59 (preflight-gate для мутирующих действий).

**Дата:** 2026-12-09
**Статус:** выполнен 2026-12-09; result —
`20261209_002_capability_warnings_result.md`. 1487 passed, ruff чисто.

---

## Проблема

Единого pre-flight «умеет ли это подключение» нет: GUI показывает все
подключения для всех действий, отказ происходит на разных слоях.

| Действие | Snowflake сегодня | Слой отказа |
|---|---|---|
| `deploy validate/apply` | connect (браузер) → `NotSupportedError`; GUI «Непредвиденная ошибка: …», CLI — traceback | после connect |
| `deploy plan` | работает (read-only), но применить нельзя | нет отказа |
| `deploy reset` | сообщение `SchemaResetError` | после connect |
| `init-service-schema` | сообщение `ServiceSchemaInitializerError` | после connect |
| `profile` | `enabled=false` — отказ до запросов; с `enabled: true` — «нет профайлера» | до/после connect |
| MCP `deploy_apply/reset` | `NotSupportedError` уходит из инструмента | после connect |
| MCP `explain` | `NotSupportedError` как ошибка инструмента | после connect |
| YAML `type: mssql` (вне GUI) | `DatabaseError` из реестра → traceback в CLI | до connect |

Цель — **предупреждение до запуска** в GUI и **чистое сообщение** в CLI/MCP:
«Функция «deploy validate» не реализована для типа подключения «snowflake»
(подключение «DEV_CIS»). Деплой в Snowflake — следующая фаза.»

## Решения

| # | Вопрос | Решение |
|---|---|---|
| 1 | Где хранить матрицу | `DatabaseAdapter.capabilities: ClassVar[frozenset[str]]` в `base.py`; ключи: `reverse_engineer`, `deploy`, `reset`, `init_service_schema`, `profile`, `explain`, `schema_filter`, `write_script` |
| 2 | Значения | PG/GP: всё, кроме `schema_filter`; CH: `deploy`, `reset`, `init_service_schema`, `profile`, `explain`, `reverse_engineer`; Snowflake: только `reverse_engineer`, `schema_filter`; база — `reverse_engineer` |
| 3 | Проверка без создания адаптера | `registry.capabilities_for(db_type)` — читает `capabilities` класса из реестра; неизвестный тип → `DatabaseError` «Неподдерживаемый тип БД» (как сейчас) |
| 4 | Исключение | `CapabilityError(Exception)` в `application/capabilities.py` (или `domain`): поля `action`, `db_type`, `connection`, готовый `message` |
| 5 | Pre-flight | В начале каждого пишущего сервиса, **до** `adapter_factory`/`connect`: deploy validate, deploy apply (и plan — см. вопрос 1), reset, init-service-schema, profile; MCP `explain`/`deploy_*`/`run_script` |
| 6 | RE | Создание адаптера перенести в `try` сервиса: `DatabaseError` из реестра → `ReverseEngineerError` (без traceback в CLI) |
| 7 | GUI | При «Выполнить»: pre-flight по сохранённым настройкам → `QMessageBox.warning` с текстом, worker **не** запускается. В диалоге настроек — жёлтая подпись под «Подключение», обновляется при смене подключения |
| 8 | CLI | `CapabilityError` → `✗ Функция не поддерживается: <message>`, exit code 2 (deploy-команды, `profile`, `reverse-engineer` для неизвестного типа) |
| 9 | MCP | `CapabilityError` и `NotSupportedError` → `{"status": "rejected", "error": "<message>"}`; `query`/`run_query` не блокируются |
| 10 | Порядок проверок | capability → `read_only` → остальные (сначала «не умеет вообще», потом «запрещено флагом») |
| 11 | Текст | Единый шаблон: `Функция «{action}» не реализована для типа подключения «{type}» (подключение «{name}»).` + хвост по фазе, если известен |

## Открытые вопросы

1. **`deploy plan` для Snowflake.** Технически работает (сравнение + дельта),
   но применить план нельзя. Рекомендация: предупреждать и не запускать все
   deploy-действия, включая plan, — иначе пользователь получает план, который
   нельзя применить. Альтернатива: plan разрешить (read-only).
2. **Где показывать предупреждение.** Рекомендация: и подпись в диалоге
   настроек (сразу при выборе подключения), и модальное окно при «Выполнить».
   Альтернатива: только при «Выполнить».
3. **`write_script` (MCP `run_script`).** У Snowflake метода нет (заглушка);
   для остальных есть. Рекомендация: считать его отдельной capability, а не
   производной от `deploy`.

## Этапы

- **S1.** `capabilities` в `base.py` + 4 адаптера; `registry.capabilities_for`;
  `CapabilityError`; юнит-матрица по типам.
- **S2.** Pre-flight в сервисах (deploy validate/apply/plan, reset, init,
  profile) + RE `try` для `DatabaseError`; CLI: маппинг в сообщение + exit 2;
  тесты: adapter factory не вызывается, CLI без traceback.
- **S3.** GUI: подпись в диалогах + `QMessageBox.warning` в `_on_run` без
  старта worker; offscreen-тесты с monkeypatch `QMessageBox`.
- **S4.** MCP: `{"status": "rejected"}` для `deploy_apply/deploy_reset/explain/
  run_script`; тесты. Документы: result, README (строка в Phase 21), LESSONS.

## Проверки

- `uv run --no-sync pytest` — строкой итогов; `ruff check .`.
- Регресс: PG/GP/CH — все прежние действия запускаются (capability-проверка
  проходит, adapter_factory вызывается); Snowflake — отказ до connect
  (фейковый factory бросает AssertionError).
- GUI offscreen: warning-бокс вызывается, `_active_workers` пуст.
- CLI: `deploy validate --connection-file <snowflake>` → сообщение, exit 2,
  без traceback; `reverse-engineer` с `type: mssql` → `ReverseEngineerError`.

## Риски

1. Неверный флаг заблокирует рабочее действие — матрица закреплена тестами по
   каждому адаптеру.
2. CH `reset`/`init` — проверить, что реально реализованы (drop_schema есть),
   прежде чем ставить `True`.
3. GUI pre-flight читает файл подключения на «Выполнить» — дешёвая операция;
   ошибка чтения показывается тем же warning-боксом.
4. Сообщение показывается и для подключений, которые пользователь в GUI создать
   не может (`mssql`) — только для YAML; некритично.

## OUT of scope

- Реализация деплоя/профилирования/explain для Snowflake — следующая фаза.
- Батч-чтение и `object_key` — свои задачи BACKLOG.
- Отключение/скрытие действий в меню по типу подключения (только
  предупреждение и блокировка запуска).

---

*Файл: `harness_docs/harness_tasks/2026-12-09/20261209_002_capability_warnings_plan.md`*
