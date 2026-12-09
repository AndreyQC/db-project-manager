# Snowflake в GUI-диалоге подключения: WAREHOUSE, SCHEMA, ROLE, AUTHENTICATOR (plan)

> Контекст:
> - `harness_docs/harness_tasks/2026-11-03/20261103_002_snowflake_connect_re_result.md`
>   — Phase 21 S4: что сделано в GUI-диалоге, чек-лист live-смоука.
> - `harness_docs/harness_tasks/2026-11-03/20261103_002_snowflake_connect_re_plan.md`
>   — решения Phase 21 (authenticator и прочее живут в `options:` подключения).
> - `harness_docs/harness_checkpoints/20261103_002_checkpoint.md` — статус проекта.
> - `src/db_project_manager/presentation/gui/widgets/connection_dialog.py` — диалог.
> - `src/db_project_manager/infrastructure/database/snowflake/adapter.py` —
>   `build_connect_kwargs()`, единственный читатель `options` для Snowflake.
> - `LESSONS_LEARNED.md` §11 (сетевые действия не в UI-потоке), §41 (offscreen smoke).

**Дата:** 2026-12-08
**Статус:** план согласован (открытые вопросы закрыты диалогом 2026-12-08:
приняты рекомендации ИИ).

---

## Исходное состояние (найдено 2026-12-08 при подготовке окружения)

- Диалог знает тип `snowflake` (дефолт-порт 443, подсказка на поле пароля),
  но полей для `options` не имеет: `_build_config()` создаёт
  `ConnectionConfig` без `options` — файл сохраняется с `options: {}`.
- `build_connect_kwargs()` при отсутствии `options.authenticator` берёт
  `snowflake` (пароль). С пустым паролем connect падает: «authenticator
  'snowflake' требует password … укажите authenticator: externalbrowser».
  Итог: «Тест соединения» и reverse-engineer для подключения, созданного
  только через GUI, не работают, пока в YAML руками не дописан блок `options`.
- `_load_existing()` не восстанавливает `options`, а `_on_accept()`
  сохраняет конфигурацию без них. Любое повторное редактирование в GUI
  затирает `options` — в том числе дописанные вручную и `sslmode` у PG.
- Живой смоук Phase 21 не гонялся, поэтому прореха не вскрылась.

## Цель

При выборе типа `snowflake` в диалоге показывать дополнительные параметры
подключения и сохранять их в `options:` файла подключения:

| Поле | Ключ в `options` | Виджет | Обязательность |
|---|---|---|---|
| Warehouse | `warehouse` | текст | нет |
| Schema | `schema` | текст | нет |
| Role | `role` | текст | нет |
| Authenticator | `authenticator` | список | да, по умолчанию |

Для остальных типов поля скрыты, их поведение не меняется.

## Решения (по умолчанию)

| # | Вопрос | Решение |
|---|---|---|
| 1 | Где хранить | В `options:` подключения. `build_connect_kwargs()` уже читает эти ключи — модель и адаптер не меняются |
| 2 | Authenticator | Список с единственным пунктом `External Browser Authenticator` (`externalbrowser`), выбран по умолчанию. Список, а не надпись: затем добавить парольный и key-pair (BACKLOG P3) без переделки |
| 3 | Пустые значения | Warehouse/schema/role не пишутся, если не заполнены (Snowflake берёт дефолты пользователя). `authenticator` для snowflake пишется всегда |
| 4 | Чужие ключи `options` | При повторном сохранении ключи, которые диалог не редактирует (`account`, `client_store_temporary_credential`, `sslmode` у PG), переносятся из исходного файла как есть — устраняет затирание |
| 5 | Пароль | Для `externalbrowser` не нужен; поле остаётся на случай парольного аутентификатора |
| 6 | Видимость | Блок показывается только при типе `snowflake`; при смене типа скрывается, в файл для других типов ничего из блока не пишется |
| 7 | Подсказка на «Тест соединения» | При `externalbrowser` кнопка открывает браузер и ждёт входа; диалог в это время не отвечает (вызов синхронный, LESSONS §11). Здесь — только подсказка, фоновый поток — в BACKLOG |

## Правки

`src/db_project_manager/presentation/gui/widgets/connection_dialog.py`:

- виджеты блока Snowflake: три `QLineEdit` и `QComboBox` (userData — значение
  для `options`); строка формы размещается после «Пароль»;
- `_on_db_type_changed()`: видимость блока по типу;
- `_load_existing()`: восстановление полей из `cfg.options`, запоминание
  исходного `options` в `self._original_options`;
- `_build_config()`: `options = dict(self._original_options)`; для snowflake —
  наложение значений блока; `ConnectionConfig(..., options=options)`.

## Этапы

- **S1.** Поля, видимость, запись в `options`.
- **S2.** Чтение при редактировании, перенос чужих ключей.
- **S3.** Тесты (offscreen), см. «Проверки».
- **S4.** Подсказка на «Тест соединения» для browser-auth.
- **S5.** Документы: result, README (Snowflake в GUI), LESSONS, BACKLOG.

## Проверки

Точечный прогон и полный прогон — с флагом `--no-sync`: при открытом GUI
`uv sync` блокируется занятыми exe.

- `uv run --no-sync pytest tests/unit/test_connection_dialog.py tests/unit/test_snowflake_adapter.py`
- `uv run --no-sync pytest` — полный прогон, результат читать по строке
  итогов; `uv run --no-sync ruff check .`
- Новые тесты в `tests/unit/test_connection_dialog.py`:
  1. блок виден только при типе `snowflake`;
  2. в списке аутентификаторов один пункт, выбран `externalbrowser`;
  3. заполненные warehouse/schema/role попадают в `options`, пустые не пишутся;
  4. контракт с адаптером: для конфигурации из диалога без пароля
     `build_connect_kwargs()` не падает, отдаёт `authenticator ==
     "externalbrowser"` и пробрасывает warehouse/role/schema (регрессия
     найденной прорехи);
  5. round-trip через `ConnectionStore`: при редактировании поля
     восстанавливаются, чужой ключ (`account`) сохраняется;
  6. для postgres `options` не получает `authenticator`, перенос чужих
     ключей работает.
- Offscreen smoke диалога с типом `snowflake` (LESSONS §41).
- Ручная проверка: создать Snowflake-подключение в GUI → в YAML есть
  `options.authenticator: externalbrowser` → «Тест соединения» открывает
  браузер → повторное редактирование в GUI не теряет `options`.

## Риски

1. «Тест соединения» при browser-auth блокирует UI до входа (или до
   таймаута драйвера). Существующее поведение; смягчение — подсказка.
2. SQL SHOW / INFORMATION_SCHEMA в адаптере написан по документации и не
   проверялся на живом аккаунте: первый запуск может вскрыть ошибки
   адаптера, не связанные с этой задачей.
3. Кэш SSO-токена требует OS-хранилища. На машине автора `keyring`
   резолвится в `WinVaultKeyring` (проверено 2026-12-08).
4. Перенос чужих ключей `options` меняет поведение для всех типов (раньше
   они затирались) — намеренно, фиксируется тестом 6.
5. Старый файл Snowflake с паролем и без `authenticator` при первом
   пересохранении в GUI получит `externalbrowser`.
6. Код выхода pytest ненадёжен на машине автора: после зелёных тестов
   процесс аварийно завершается (причина не исследована, 2026-12-08).

## Открытые вопросы (закрыты 2026-12-08)

1. **AUTHENTICATOR.** Только `externalbrowser` (как поставлено в задаче) или
   сразу добавить пункт «Пароль» (`snowflake`)? Рекомендация ИИ: в этой
   задаче — только `externalbrowser`; парольный пункт добавляется позже.
   **Решение:** только `externalbrowser`; парольный пункт — в BACKLOG.
2. **Перенос чужих ключей `options` (решение 4).** Включать?
   Рекомендация ИИ: да, иначе вручную дописанные `options` по-прежнему
   теряются при редактировании. **Решение:** включён.
3. **«Тест соединения» в фоновом потоке (LESSONS §11).** Здесь или в BACKLOG?
   Рекомендация ИИ: в BACKLOG; в этой задаче — подсказка.
   **Решение:** в BACKLOG.

## OUT of scope

- Парольный аутентификатор в списке и key-pair (BACKLOG P3).
- «Тест соединения» в фоновом потоке.
- CLI-флаги reverse-engineer для warehouse/role/schema — значения берутся
  из файла подключения.
- Деплой-сурфейс Snowflake и MCP-инструменты.

---

*Файл: `harness_docs/harness_tasks/2026-12-08/20261208_001_snowflake_connection_dialog_plan.md`*
