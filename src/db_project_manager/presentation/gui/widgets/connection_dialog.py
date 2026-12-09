"""Dialog for creating/editing a database connection.

On accept, the password is encrypted via ConnectionStore.save() before being
written to disk. A "Test" button performs a trial connect through the adapter
without persisting anything.
"""

from __future__ import annotations

import os
from typing import Any

from cryptography.fernet import Fernet
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from db_project_manager.domain.connection import ConnectionConfig, ConnectionType, SSH_TunnelConfig
from db_project_manager.infrastructure.config.connection_store import ConnectionStore
from db_project_manager.infrastructure.crypto.crypto_util import get_cipher_env


class ConnectionDialog(QDialog):
    """Add or edit a connection (UI is the only place connections are created)."""

    DB_TYPES = ("postgres", "greenplum", "clickhouse", "snowflake")
    #: Port a type switch applies when the user has not customized it yet
    #: (Phase 21: snowflake 443; the rest keep the historical defaults).
    _DEFAULT_PORTS = {"postgres": 5432, "greenplum": 5432, "clickhouse": 8123, "snowflake": 443}
    CONNECTION_TYPES = (
        ("direct", "Direct PG"),
        ("ssh_tunnel", "SSH Tunnel PG"),
    )
    #: Snowflake authenticators offered by the dialog: (label, value for
    #: ``options.authenticator``). MVP is browser SSO only (20261208_001); it is
    #: a combo so password / key-pair can be added later without a redesign.
    SNOWFLAKE_AUTHENTICATORS = (("External Browser Authenticator", "externalbrowser"),)
    #: Snowflake text fields carried in ``options:`` — (widget attr, options key).
    SNOWFLAKE_TEXT_FIELDS = (
        ("sf_warehouse_edit", "warehouse"),
        ("sf_schema_edit", "schema"),
        ("sf_role_edit", "role"),
    )
    #: ``options`` keys meaningful for Snowflake only; dropped when a connection
    #: is re-saved with another db type (other adapters pass ``options`` to the
    #: driver as connect args).
    SNOWFLAKE_OPTION_KEYS = (
        "authenticator",
        "warehouse",
        "schema",
        "role",
        "account",
        "client_store_temporary_credential",
    )

    def __init__(
        self,
        store: ConnectionStore,
        *,
        name: str | None = None,
        parent=None,
        crypto_env: str = "ENVOS_CRYPTO_01",
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.crypto_env = crypto_env
        self.original_name = name  # when editing, used to overwrite the same file
        self._original_ssh_pass: str | None = None  # for preserving SSH pass on re-save
        self._original_options: dict[str, Any] = {}  # for preserving options on re-save

        is_edit = name is not None
        self.setWindowTitle("Редактировать подключение" if is_edit else "Добавить подключение")
        self.setMinimumWidth(480)

        self._init_ui()
        if is_edit:
            self._load_existing(name)

    def _init_ui(self) -> None:
        form = QFormLayout(self)

        self.name_edit = QLineEdit()
        self.db_type_combo = QComboBox()
        self.db_type_combo.addItems(self.DB_TYPES)
        self.db_type_combo.currentIndexChanged.connect(self._on_db_type_changed)

        # Connection type dropdown (Direct PG / SSH Tunnel PG)
        self.connection_type_combo = QComboBox()
        for value, label in self.CONNECTION_TYPES:
            self.connection_type_combo.addItem(label, value)
        self.connection_type_combo.currentIndexChanged.connect(self._on_connection_type_changed)

        # Standard DB fields
        self.host_edit = QLineEdit()
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(5432)
        self.database_edit = QLineEdit()
        self.username_edit = QLineEdit()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)

        # Eye toggle to reveal/hide the password value.
        self.password_toggle = QPushButton()
        self.password_toggle.setCheckable(True)
        self.password_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.password_toggle.setFlat(True)
        self.password_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.password_toggle.setFixedWidth(28)
        self._set_password_visible(False)
        self.password_toggle.toggled.connect(self._set_password_visible)

        password_row = QWidget()
        password_layout = QHBoxLayout(password_row)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.addWidget(self.password_edit)
        password_layout.addWidget(self.password_toggle)

        # Snowflake parameters (20261208_001): stored under ``options:`` and read
        # by the Snowflake adapter (build_connect_kwargs). Visible only when the
        # db type is snowflake.
        self.sf_warehouse_edit = QLineEdit()
        self.sf_schema_edit = QLineEdit()
        self.sf_role_edit = QLineEdit()
        self.sf_authenticator = QComboBox()
        for label, value in self.SNOWFLAKE_AUTHENTICATORS:
            self.sf_authenticator.addItem(label, userData=value)
        self.sf_hint = QLabel(
            "Пароль не нужен: при подключении откроется браузер для входа в Snowflake, "
            "а окно диалога будет ждать завершения входа."
        )
        self.sf_hint.setWordWrap(True)

        self.sf_group = QWidget()
        sf_form = QFormLayout(self.sf_group)
        sf_form.setContentsMargins(0, 0, 0, 0)
        sf_form.addRow("Warehouse:", self.sf_warehouse_edit)
        sf_form.addRow("Schema:", self.sf_schema_edit)
        sf_form.addRow("Role:", self.sf_role_edit)
        sf_form.addRow("Authenticator:", self.sf_authenticator)
        sf_form.addRow(self.sf_hint)

        # Fernet key selector: which env variable the (re)save encrypts with.
        # Editable — the name can be any env var, not only the auto-detected ones.
        self.crypto_env_combo = QComboBox()
        self.crypto_env_combo.setEditable(True)
        for env in self._detect_crypto_envs():
            self.crypto_env_combo.addItem(env)
        self.crypto_env_combo.setCurrentText(self.crypto_env)
        self.crypto_env_combo.setToolTip(
            "Имя переменной окружения, в которой лежит Fernet-ключ для шифрования "
            "пароля (и SSH-полей) этого подключения. Может быть любым — например, "
            "ENVOS_CRYPTO_KUBER_01.\n"
            "Имя переменной записывается в сам токен — при использовании подключения "
            "достаточно, чтобы эта переменная была задана в окружении.\n"
            "Список автозаполнен переменными с именем *CRYPTO*, значение которых — "
            "валидный Fernet-ключ; можно ввести любое имя вручную "
            "(ключ: db-pm crypto keygen).\n"
            "Если все секреты уже зашифрованы (в полях токены crypto__...), ключ "
            "локально не нужен: токены сохраняются как есть, а переменная должна "
            "быть задана только там, где подключение используется."
        )

        # SSH Tunnel fields (visible only when SSH Tunnel is selected)
        self.ssh_group = QWidget()
        ssh_layout = QVBoxLayout(self.ssh_group)
        ssh_layout.setContentsMargins(0, 0, 0, 0)

        ssh_form = QFormLayout()
        ssh_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.ssh_host_edit = QLineEdit()
        self.ssh_port_spin = QSpinBox()
        self.ssh_port_spin.setRange(1, 65535)
        self.ssh_port_spin.setValue(22)
        self.ssh_user_edit = QLineEdit()
        self.ssh_pass_edit = QLineEdit()
        self.ssh_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)

        self.ssh_pass_toggle = QPushButton()
        self.ssh_pass_toggle.setCheckable(True)
        self.ssh_pass_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ssh_pass_toggle.setFlat(True)
        self.ssh_pass_toggle.setFixedWidth(28)
        self._set_ssh_pass_visible(False)
        self.ssh_pass_toggle.toggled.connect(self._set_ssh_pass_visible)

        ssh_pass_row = QWidget()
        ssh_pass_layout = QHBoxLayout(ssh_pass_row)
        ssh_pass_layout.setContentsMargins(0, 0, 0, 0)
        ssh_pass_layout.addWidget(self.ssh_pass_edit)
        ssh_pass_layout.addWidget(self.ssh_pass_toggle)

        ssh_form.addRow("SSH хост:", self.ssh_host_edit)
        ssh_form.addRow("SSH порт:", self.ssh_port_spin)
        ssh_form.addRow("SSH пользователь:", self.ssh_user_edit)
        ssh_form.addRow("SSH пароль:", ssh_pass_row)

        ssh_layout.addLayout(ssh_form)

        # Phase 18 (deploy reset): destructive-schema-reset permission flag.
        # Top-level ConnectionConfig field — NOT in options (options go to
        # psycopg connect_args and cannot carry tool flags).
        self.allow_drop_schemas_check = QCheckBox(
            "Разрешить drop-схем (команда сброса deploy reset)"
        )
        self.allow_drop_schemas_check.setToolTip(
            "Разрешает деструктивную команду db-pm deploy reset для этого "
            "подключения: удаляет всё содержимое пользовательских схем БД "
            "(права схем сохраняются, данные и объекты — нет).\n"
            "Включайте ТОЛЬКО для дев/тест-подключений!"
        )

        # Task 20261209_001: read-only connection. Top-level field (like
        # allow_drop_schemas): tool policy, not a driver option.
        self.read_only_check = QCheckBox("Только чтение (запретить пишущие действия)")
        self.read_only_check.setToolTip(
            "Подключение только для чтения: deploy validate/apply/reset, "
            "init-service-schema и MCP run_script отказывают до подключения.\n"
            "Reverse-engineer, graph и deploy plan работают как обычно."
        )

        # Add rows to form
        form.addRow("Название:", self.name_edit)
        form.addRow("Тип подключения:", self.connection_type_combo)
        form.addRow("Тип БД:", self.db_type_combo)
        form.addRow("Хост:", self.host_edit)
        form.addRow("Порт:", self.port_spin)
        form.addRow("База данных:", self.database_edit)
        form.addRow("Пользователь:", self.username_edit)
        form.addRow("Пароль:", password_row)
        # The row label is kept as an attribute: QFormLayout keeps laying out the
        # label of a hidden field, so it has to be hidden together with the block.
        self.sf_group_label = QLabel("Snowflake:")
        form.addRow(self.sf_group_label, self.sf_group)
        form.addRow("Ключ шифрования (env):", self.crypto_env_combo)
        form.addRow(self.allow_drop_schemas_check)
        form.addRow(self.read_only_check)

        form.addRow(QLabel())  # Spacer
        form.addRow("SSH туннель:", self.ssh_group)

        # Initially hide SSH group and the Snowflake block
        self.ssh_group.setVisible(False)
        self.sf_group.setVisible(False)
        self.sf_group_label.setVisible(False)

        # Test button next to the buttons row.
        self.test_btn = QPushButton("Тест соединения")
        self.test_btn.clicked.connect(self._on_test)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            Qt.Orientation.Horizontal,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.test_btn)
        btn_row.addStretch()
        btn_row.addWidget(buttons)
        form.addRow(btn_row)

    def _on_db_type_changed(self) -> None:
        """Apply the type's default port when the port is still a stock value.

        A user-customized port (e.g. 5433) survives the switch; clicking
        through the stock defaults (5432 → 8123 → 443) follows the type.
        Snowflake also shows its parameter block (warehouse / schema / role /
        authenticator) and gets browser-auth hints on the password field and
        the Test button (Phase 21, 20261208_001).
        """
        db_type = self.db_type_combo.currentText()
        if self.port_spin.value() in set(self._DEFAULT_PORTS.values()):
            self.port_spin.setValue(self._DEFAULT_PORTS.get(db_type, 5432))
        is_snowflake = db_type == "snowflake"
        self.sf_group.setVisible(is_snowflake)
        self.sf_group_label.setVisible(is_snowflake)
        if is_snowflake:
            self.password_edit.setToolTip(
                "Snowflake: при authenticator: externalbrowser пароль не нужен —\n"
                "вход через браузер (токен кэшируется в OS-хранилище).\n"
                "Пароль — только для authenticator: snowflake."
            )
            self.test_btn.setToolTip(
                "Snowflake (External Browser Authenticator): откроется браузер для входа.\n"
                "Диалог ждёт завершения входа."
            )
        else:
            self.password_edit.setToolTip("")
            self.test_btn.setToolTip("")

    def _on_connection_type_changed(self) -> None:
        """Show/hide SSH tunnel fields based on connection type."""
        conn_type = self.connection_type_combo.currentData()
        self.ssh_group.setVisible(conn_type == "ssh_tunnel")

    @staticmethod
    def _detect_crypto_envs() -> list[str]:
        """Env vars with *CRYPTO* in the name whose value is a valid Fernet key.

        DBPM_CRYPTO_ENV (holds a var NAME, not a key) is filtered out
        automatically: its value fails the Fernet constructor.
        """
        found: list[str] = []
        for name, value in os.environ.items():
            if "CRYPTO" not in name.upper() or not isinstance(value, str):
                continue
            try:
                Fernet(value.strip())
            except Exception:  # noqa: BLE001 — not a key, skip silently
                continue
            found.append(name)
        return sorted(set(found))

    def selected_crypto_env(self) -> str:
        """Env variable name currently chosen in the key selector."""
        return self.crypto_env_combo.currentText().strip()

    def _set_crypto_env(self, env_name: str) -> None:
        """Select an env var in the combo, adding it to the list if missing."""
        if self.crypto_env_combo.findText(env_name) < 0:
            self.crypto_env_combo.addItem(env_name)
        self.crypto_env_combo.setCurrentText(env_name)

    @staticmethod
    def _needs_encryption(cfg: ConnectionConfig) -> bool:
        """Whether saving this config must encrypt something.

        True while any secret is plaintext (not a crypto__ token yet) — the
        save then needs the key locally. When every secret is already a
        token (or empty) the key var is only recorded, never used, so it
        may be a variable that exists solely in the target environment
        (e.g. ENVOS_CRYPTO_KUBER_01 inside a Kubernetes deployment).
        """
        secrets: list[str | None] = [cfg.password]
        if cfg.ssh_tunnel is not None:
            secrets += [cfg.ssh_tunnel.ssh_host, cfg.ssh_tunnel.ssh_user, cfg.ssh_tunnel.ssh_pass]
        return any(value and get_cipher_env(value) is None for value in secrets)

    def _validate_crypto_env(self, env_name: str, needs_key: bool) -> str | None:
        """Return an error message for the chosen key var, or None if valid.

        The var must exist locally with a valid Fernet key only when there
        is a secret to encrypt (``needs_key``). Otherwise any name passes:
        the token carries its own var name, and the key itself is required
        only where the connection is actually decrypted.
        """
        if not env_name:
            return "Укажите имя переменной окружения с Fernet-ключом шифрования."
        if not needs_key:
            return None
        raw_key = os.environ.get(env_name)
        if raw_key is None:
            return (
                f"Переменная окружения {env_name} не задана.\n"
                "Сгенерируйте ключ (uv run db-pm crypto keygen) и задайте её, "
                "например: setx " + env_name + " \"<ключ>\" (затем перезапустите GUI)."
            )
        try:
            Fernet(raw_key.strip())
        except Exception:  # noqa: BLE001 — any constructor failure means "not a key"
            return f"Переменная окружения {env_name} не содержит корректный Fernet-ключ."
        return None

    def _set_password_visible(self, visible: bool) -> None:
        """Toggle password echo mode and the eye button appearance."""
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._set_toggle_icon(self.password_toggle, visible)

    def _set_ssh_pass_visible(self, visible: bool) -> None:
        """Toggle SSH password echo mode and the eye button appearance."""
        self.ssh_pass_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._set_toggle_icon(self.ssh_pass_toggle, visible)

    def _set_toggle_icon(self, button: QPushButton, visible: bool) -> None:
        """Set eye icon/text on a toggle button."""
        name = "view-visible" if visible else "view-hidden"
        icon = QIcon.fromTheme(name)
        if icon.isNull():
            button.setText("🙈" if visible else "👁")
        else:
            button.setIcon(icon)
            button.setText("")
        button.setToolTip("Скрыть пароль" if visible else "Показать пароль")

    def _load_existing(self, name: str) -> None:
        try:
            cfg = self.store.load_by_name(name)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Ошибка", f"Не удалось загрузить подключение: {e}")
            return
        self.name_edit.setText(name)
        self.db_type_combo.setCurrentText(cfg.type)
        self.host_edit.setText(cfg.host)
        self.port_spin.setValue(cfg.port)
        self.database_edit.setText(cfg.database)
        self.username_edit.setText(cfg.username)
        self.password_edit.setText(cfg.password)
        self.allow_drop_schemas_check.setChecked(cfg.allow_drop_schemas)
        self.read_only_check.setChecked(cfg.read_only)

        # Options the dialog does not edit are carried over on re-save instead
        # of being dropped (20261208_001).
        self._original_options = dict(cfg.options)
        self._load_snowflake_fields(self._original_options)

        # Prefill the key var the file was actually encrypted with — so a
        # re-save does not silently switch the connection to another key.
        stored_env = self.store.crypto_env_for(name)
        if stored_env:
            self._set_crypto_env(stored_env)

        # Load connection type and SSH tunnel settings
        self.connection_type_combo.setCurrentIndex(
            self.connection_type_combo.findData(cfg.connection_type.value)
        )
        if cfg.ssh_tunnel is not None:
            self.ssh_host_edit.setText(cfg.ssh_tunnel.ssh_host)
            self.ssh_port_spin.setValue(cfg.ssh_tunnel.ssh_port)
            self.ssh_user_edit.setText(cfg.ssh_tunnel.ssh_user)
            # Mask SSH password — store original and show ***
            self._original_ssh_pass = cfg.ssh_tunnel.ssh_pass
            self.ssh_pass_edit.setText("***")

    def _build_config(self) -> ConnectionConfig | None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Введите название подключения.")
            return None
        if not self.host_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Введите хост.")
            return None
        if not self.database_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Введите имя базы данных.")
            return None
        if not self.username_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Введите имя пользователя.")
            return None

        conn_type = ConnectionType(self.connection_type_combo.currentData())

        # Validate SSH tunnel fields if needed
        ssh_tunnel = None
        if conn_type == ConnectionType.SSH_TUNNEL:
            if not self.ssh_host_edit.text().strip():
                QMessageBox.warning(self, "Проверка", "Введите SSH хост.")
                return None
            if not self.ssh_user_edit.text().strip():
                QMessageBox.warning(self, "Проверка", "Введите SSH пользователя.")
                return None
            # If SSH pass shows ***, keep the original (masked on load)
            ssh_pass = self.ssh_pass_edit.text()
            if ssh_pass == "***":
                ssh_pass = self._original_ssh_pass or ""
            ssh_tunnel = SSH_TunnelConfig(
                ssh_host=self.ssh_host_edit.text().strip(),
                ssh_port=self.ssh_port_spin.value(),
                ssh_user=self.ssh_user_edit.text().strip(),
                ssh_pass=ssh_pass,
            )

        return ConnectionConfig(
            name=self.name_edit.text().strip(),
            type=self.db_type_combo.currentText(),
            host=self.host_edit.text().strip(),
            port=self.port_spin.value(),
            database=self.database_edit.text().strip(),
            username=self.username_edit.text().strip(),
            password=self.password_edit.text(),
            options=self._build_options(),
            connection_type=conn_type,
            ssh_tunnel=ssh_tunnel,
            allow_drop_schemas=self.allow_drop_schemas_check.isChecked(),
            read_only=self.read_only_check.isChecked(),
        )

    def _load_snowflake_fields(self, options: dict[str, Any]) -> None:
        """Prefill the Snowflake block from the ``options`` of a stored connection."""
        for attr, key in self.SNOWFLAKE_TEXT_FIELDS:
            getattr(self, attr).setText(str(options.get(key) or ""))
        authenticator = str(options.get("authenticator") or "").lower()
        idx = self.sf_authenticator.findData(authenticator)
        # An authenticator the dialog does not offer falls back to the default.
        self.sf_authenticator.setCurrentIndex(idx if idx >= 0 else 0)

    def _build_options(self) -> dict[str, Any]:
        """Build the ``options`` of the config being saved.

        Starts from the options of the loaded connection, so keys the dialog
        does not edit (``account``, ``sslmode``, ...) survive a re-save. For
        snowflake the block's fields are laid over them (empty fields are
        removed, the authenticator is always written); for any other db type
        the Snowflake-only keys are dropped.
        """
        options = dict(self._original_options)
        if self.db_type_combo.currentText() == "snowflake":
            for attr, key in self.SNOWFLAKE_TEXT_FIELDS:
                value = getattr(self, attr).text().strip()
                if value:
                    options[key] = value
                else:
                    options.pop(key, None)
            authenticator = self.sf_authenticator.currentData()
            if authenticator:
                options["authenticator"] = authenticator
            return options
        for key in self.SNOWFLAKE_OPTION_KEYS:
            options.pop(key, None)
        return options

    def _on_test(self) -> None:
        cfg = self._build_config()
        if cfg is None:
            return
        ok, message = ConnectionDialog.test_connection(cfg)
        if ok:
            QMessageBox.information(self, "Тест соединения", f"✓ Успешно:\n{message}")
        else:
            QMessageBox.warning(self, "Тест соединения", f"✗ Не удалось:\n{message}")

    def _on_accept(self) -> None:
        cfg = self._build_config()
        if cfg is None:
            return
        crypto_env = self.selected_crypto_env()
        key_error = self._validate_crypto_env(crypto_env, self._needs_encryption(cfg))
        if key_error:
            QMessageBox.critical(self, "Ключ шифрования", key_error)
            return
        try:
            # When editing and the name changed, remove the old file.
            if self.original_name and self.original_name != cfg.name:
                self.store.delete(self.original_name)
            self.store.save(cfg, name=cfg.name, crypto_env=crypto_env)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить подключение: {e}")
            return
        self.accept()

    @staticmethod
    def test_connection(cfg: ConnectionConfig) -> tuple[bool, str]:
        """Trial-connect through the adapter registry. Returns (ok, message)."""
        from db_project_manager.infrastructure.database.base import DatabaseError
        from db_project_manager.infrastructure.database.registry import get_adapter

        adapter = get_adapter(cfg)
        try:
            adapter.connect(cfg)
            host_desc = f"{cfg.host}:{cfg.port}/{cfg.database}"
            if cfg.connection_type == ConnectionType.SSH_TUNNEL:
                host_desc = f"127.0.0.1:<tunnel>/{cfg.database} (via {cfg.ssh_tunnel.ssh_host})"
            return True, f"Подключено к {host_desc}"
        except DatabaseError as e:
            return False, str(e)
        finally:
            adapter.disconnect()
