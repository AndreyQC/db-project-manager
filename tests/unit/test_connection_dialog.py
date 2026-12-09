"""Offscreen tests for the connection dialog crypto-key selector (QT_QPA_PLATFORM=offscreen).

The dialog lets the user pick which env variable (holding a Fernet key) the
connection's secrets are encrypted with. Covered:
- auto-detection of env vars whose value is a valid Fernet key;
- the default var (crypto_env ctor arg) is preselected;
- accept is blocked when the chosen var is missing / not a key / empty;
- saving encrypts with the SELECTED var, not the default;
- editing prefills the var the stored file was encrypted with.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from db_project_manager.domain.connection import ConnectionConfig, SSH_TunnelConfig  # noqa: E402
from db_project_manager.infrastructure.config.connection_store import (  # noqa: E402
    ConnectionStore,
)
from db_project_manager.infrastructure.crypto.crypto_util import get_encrypted_text  # noqa: E402
from db_project_manager.presentation.gui.widgets.connection_dialog import (  # noqa: E402
    ConnectionDialog,
)

ENV_PRIMARY = "ENVOS_CRYPTO_01"
ENV_SECONDARY = "ENVOS_CRYPTO_02"
KEY_PRIMARY = Fernet.generate_key().decode("ascii")
KEY_SECONDARY = Fernet.generate_key().decode("ascii")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def two_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_PRIMARY, KEY_PRIMARY)
    monkeypatch.setenv(ENV_SECONDARY, KEY_SECONDARY)


def _make_cfg(password: str = "plain-secret") -> ConnectionConfig:
    return ConnectionConfig(
        name="prod",
        host="localhost",
        port=5432,
        database="mydb",
        username="myuser",
        password=password,
        type="postgres",
    )


def _fill_required(dlg: ConnectionDialog) -> None:
    dlg.name_edit.setText("prod")
    dlg.host_edit.setText("localhost")
    dlg.database_edit.setText("mydb")
    dlg.username_edit.setText("myuser")
    dlg.password_edit.setText("plain-secret")


@pytest.fixture
def critical_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect QMessageBox.critical texts so the dialog never blocks on a modal."""
    calls: list[str] = []

    def _record(*args, **kwargs):
        calls.append(args[-1] if args else "")
        return None

    monkeypatch.setattr(QMessageBox, "critical", _record)
    return calls


def test_detect_lists_only_valid_fernet_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_PRIMARY, KEY_PRIMARY)
    monkeypatch.setenv("MY_CUSTOM_CRYPTO_VAR", KEY_SECONDARY)
    # Contains CRYPTO but its value is a var NAME, not a key — must be excluded.
    monkeypatch.setenv("NOT_A_KEY_CRYPTO", ENV_PRIMARY)

    detected = ConnectionDialog._detect_crypto_envs()

    assert ENV_PRIMARY in detected
    assert "MY_CUSTOM_CRYPTO_VAR" in detected
    assert "NOT_A_KEY_CRYPTO" not in detected


def test_combo_defaults_to_ctor_env_and_lists_detected(qapp, two_keys) -> None:
    dlg = ConnectionDialog(ConnectionStore(), crypto_env=ENV_PRIMARY)
    items = [dlg.crypto_env_combo.itemText(i) for i in range(dlg.crypto_env_combo.count())]
    assert dlg.selected_crypto_env() == ENV_PRIMARY
    assert ENV_SECONDARY in items


def test_accept_blocked_when_env_var_missing(qapp, tmp_path, two_keys, critical_calls) -> None:
    dlg = ConnectionDialog(ConnectionStore(tmp_path), crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.crypto_env_combo.setCurrentText("NO_SUCH_CRYPTO_VAR")

    dlg._on_accept()

    assert dlg.result() != QDialog.DialogCode.Accepted
    assert len(critical_calls) == 1


def test_accept_blocked_when_env_value_not_a_fernet_key(
    qapp, tmp_path, monkeypatch: pytest.MonkeyPatch, critical_calls
) -> None:
    monkeypatch.setenv("BROKEN_CRYPTO_KEY", "not-a-fernet-key")
    dlg = ConnectionDialog(ConnectionStore(tmp_path), crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.crypto_env_combo.setCurrentText("BROKEN_CRYPTO_KEY")

    dlg._on_accept()

    assert dlg.result() != QDialog.DialogCode.Accepted
    assert len(critical_calls) == 1


def test_accept_blocked_when_env_empty(qapp, tmp_path, two_keys, critical_calls) -> None:
    dlg = ConnectionDialog(ConnectionStore(tmp_path), crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.crypto_env_combo.setCurrentText("   ")

    dlg._on_accept()

    assert dlg.result() != QDialog.DialogCode.Accepted
    assert len(critical_calls) == 1


def test_save_encrypts_with_selected_env(qapp, tmp_path, two_keys) -> None:
    store = ConnectionStore(tmp_path)
    dlg = ConnectionDialog(store, crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg._set_crypto_env(ENV_SECONDARY)

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    text = (tmp_path / "prod.yaml").read_text(encoding="utf-8")
    assert f"crypto__{ENV_SECONDARY}__" in text
    assert f"crypto__{ENV_PRIMARY}__" not in text
    # Round-trip with the secondary key set by the fixture.
    assert store.load_by_name("prod").password == "plain-secret"


def test_edit_prefills_stored_env(qapp, tmp_path, two_keys) -> None:
    store = ConnectionStore(tmp_path)
    store.save(_make_cfg(), name="prod", crypto_env=ENV_SECONDARY)

    # Ctor default is the primary var, but the file says secondary — the
    # dialog must keep the stored key instead of silently switching it.
    dlg = ConnectionDialog(store, name="prod", crypto_env=ENV_PRIMARY)

    assert dlg.selected_crypto_env() == ENV_SECONDARY


# --- conditional key validation: unset env var is OK when nothing to encrypt ---


def test_needs_encryption_variants(two_keys) -> None:
    token = get_encrypted_text("pw", ENV_SECONDARY)

    assert ConnectionDialog._needs_encryption(_make_cfg()) is True  # plaintext password
    assert ConnectionDialog._needs_encryption(_make_cfg(password="")) is False
    assert ConnectionDialog._needs_encryption(_make_cfg(password=token)) is False
    # Token DB password but a plaintext SSH secret still needs the key.
    with_ssh = _make_cfg(password=token)
    with_ssh.ssh_tunnel = SSH_TunnelConfig(
        ssh_host="bastion", ssh_port=22, ssh_user="u", ssh_pass="plain-ssh"
    )
    assert ConnectionDialog._needs_encryption(with_ssh) is True


def test_accept_allows_unset_env_when_secrets_already_tokens(
    qapp, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENVOS_CRYPTO_KUBER_01 set only in the target env (e.g. Kubernetes):
    a token password round-trips locally without the key — the var name is
    just recorded, and the token is kept as-is on save."""
    monkeypatch.setenv("ENVOS_CRYPTO_KUBER_01", KEY_SECONDARY)
    token = get_encrypted_text("plain-secret", "ENVOS_CRYPTO_KUBER_01")
    monkeypatch.delenv("ENVOS_CRYPTO_KUBER_01", raising=False)

    store = ConnectionStore(tmp_path)
    dlg = ConnectionDialog(store, crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.password_edit.setText(token)
    dlg.crypto_env_combo.setCurrentText("ENVOS_CRYPTO_KUBER_01")

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    text = (tmp_path / "prod.yaml").read_text(encoding="utf-8")
    assert token in text  # kept byte-for-byte, not re-encrypted


def test_accept_still_blocks_plaintext_when_env_unset(
    qapp, tmp_path, monkeypatch: pytest.MonkeyPatch, critical_calls
) -> None:
    """A plaintext password MUST be encrypted on save — an unset var is a hard
    error no matter the name (encryption needs the key material locally)."""
    monkeypatch.delenv("ENVOS_CRYPTO_KUBER_01", raising=False)
    monkeypatch.setenv(ENV_PRIMARY, KEY_PRIMARY)

    dlg = ConnectionDialog(ConnectionStore(tmp_path), crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.crypto_env_combo.setCurrentText("ENVOS_CRYPTO_KUBER_01")

    dlg._on_accept()

    assert dlg.result() != QDialog.DialogCode.Accepted
    assert len(critical_calls) == 1


# --- Phase 21 (20261103_002): snowflake type in the dialog ------------------


def test_db_types_include_snowflake(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    items = [dlg.db_type_combo.itemText(i) for i in range(dlg.db_type_combo.count())]
    assert "snowflake" in items


def test_snowflake_default_port_applied_when_port_is_stock(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    assert dlg.port_spin.value() == 5432  # postgres default on open
    dlg.db_type_combo.setCurrentText("clickhouse")
    assert dlg.port_spin.value() == 8123
    dlg.db_type_combo.setCurrentText("snowflake")
    assert dlg.port_spin.value() == 443


def test_custom_port_survives_type_switch(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    dlg.port_spin.setValue(5433)
    dlg.db_type_combo.setCurrentText("snowflake")
    assert dlg.port_spin.value() == 5433


def test_snowflake_password_hint_set(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    dlg.db_type_combo.setCurrentText("snowflake")
    assert "externalbrowser" in dlg.password_edit.toolTip()
    dlg.db_type_combo.setCurrentText("postgres")
    assert dlg.password_edit.toolTip() == ""


def test_save_snowflake_without_password(qapp, tmp_path, two_keys) -> None:
    """Browser-auth connection: empty password saves fine (no crypto needed)."""
    store = ConnectionStore(tmp_path)
    dlg = ConnectionDialog(store, crypto_env=ENV_PRIMARY)
    dlg.name_edit.setText("sf")
    dlg.db_type_combo.setCurrentText("snowflake")
    dlg.host_edit.setText("xy12345.eu-central-1.snowflakecomputing.com")
    dlg.database_edit.setText("ANALYTICS")
    dlg.username_edit.setText("user@example.com")
    dlg.password_edit.setText("")

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    cfg = store.load_by_name("sf")
    assert cfg.type == "snowflake"
    assert cfg.port == 443
    assert cfg.password == ""


# --- 20261208_001: Snowflake parameters (warehouse / schema / role / authenticator) ---


def _new_snowflake_dialog(store: ConnectionStore) -> ConnectionDialog:
    """Dialog with the required fields filled for a browser-auth Snowflake connection."""
    dlg = ConnectionDialog(store, crypto_env=ENV_PRIMARY)
    dlg.name_edit.setText("sf")
    dlg.db_type_combo.setCurrentText("snowflake")
    dlg.host_edit.setText("xy12345.eu-central-1.snowflakecomputing.com")
    dlg.database_edit.setText("ANALYTICS")
    dlg.username_edit.setText("user@example.com")
    dlg.password_edit.setText("")
    return dlg


def test_snowflake_block_visible_only_for_snowflake(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    # The row label too: QFormLayout keeps a label visible when its field is hidden.
    assert not dlg.sf_group.isVisibleTo(dlg)
    assert not dlg.sf_group_label.isVisibleTo(dlg)
    dlg.db_type_combo.setCurrentText("snowflake")
    assert dlg.sf_group.isVisibleTo(dlg)
    assert dlg.sf_group_label.isVisibleTo(dlg)
    dlg.db_type_combo.setCurrentText("postgres")
    assert not dlg.sf_group.isVisibleTo(dlg)
    assert not dlg.sf_group_label.isVisibleTo(dlg)


def test_snowflake_authenticator_is_externalbrowser_by_default(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    combo = dlg.sf_authenticator
    assert [combo.itemData(i) for i in range(combo.count())] == ["externalbrowser"]
    assert combo.currentData() == "externalbrowser"


def test_snowflake_test_button_hint(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    dlg.db_type_combo.setCurrentText("snowflake")
    assert "браузер" in dlg.test_btn.toolTip().lower()
    dlg.db_type_combo.setCurrentText("postgres")
    assert dlg.test_btn.toolTip() == ""


def test_snowflake_fields_saved_to_options(qapp, tmp_path, two_keys) -> None:
    """Filled warehouse/role go to ``options``; an empty field is not written."""
    store = ConnectionStore(tmp_path)
    dlg = _new_snowflake_dialog(store)
    dlg.sf_warehouse_edit.setText(" COMPUTE_WH ")
    dlg.sf_schema_edit.setText("")
    dlg.sf_role_edit.setText("ANALYST")

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    cfg = store.load_by_name("sf")
    assert cfg.options == {
        "authenticator": "externalbrowser",
        "warehouse": "COMPUTE_WH",
        "role": "ANALYST",
    }


def test_snowflake_saved_connection_needs_no_password(qapp, tmp_path, two_keys) -> None:
    """Contract with the adapter: a connection saved by the dialog yields connect
    kwargs for the browser flow (regression: ``options: {}`` used to make the
    adapter demand a password)."""
    from db_project_manager.infrastructure.database.snowflake.adapter import build_connect_kwargs

    store = ConnectionStore(tmp_path)
    dlg = _new_snowflake_dialog(store)
    dlg.sf_warehouse_edit.setText("COMPUTE_WH")
    dlg._on_accept()

    kwargs = build_connect_kwargs(store.load_by_name("sf"))
    assert kwargs["authenticator"] == "externalbrowser"
    assert "password" not in kwargs
    assert kwargs["warehouse"] == "COMPUTE_WH"
    assert kwargs["account"] == "xy12345.eu-central-1"


def test_edit_restores_snowflake_fields_and_keeps_foreign_options(qapp, tmp_path, two_keys) -> None:
    store = ConnectionStore(tmp_path)
    store.save(
        ConnectionConfig(
            name="sf",
            type="snowflake",
            host="xy12345",
            port=443,
            database="ANALYTICS",
            username="u",
            options={
                "authenticator": "externalbrowser",
                "warehouse": "COMPUTE_WH",
                "schema": "CORE",
                "role": "ANALYST",
                "account": "xy12345",
                "client_store_temporary_credential": False,
            },
        ),
        crypto_env=ENV_PRIMARY,
    )
    dlg = ConnectionDialog(store, name="sf", crypto_env=ENV_PRIMARY)
    assert dlg.sf_group.isVisibleTo(dlg)
    assert dlg.sf_warehouse_edit.text() == "COMPUTE_WH"
    assert dlg.sf_schema_edit.text() == "CORE"
    assert dlg.sf_role_edit.text() == "ANALYST"
    assert dlg.sf_authenticator.currentData() == "externalbrowser"

    dlg.sf_role_edit.setText("")  # cleared -> removed from options
    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    options = store.load_by_name("sf").options
    assert options["authenticator"] == "externalbrowser"
    assert options["warehouse"] == "COMPUTE_WH"
    assert options["schema"] == "CORE"
    assert "role" not in options
    # Keys the dialog does not edit survive the re-save (used to be dropped).
    assert options["account"] == "xy12345"
    assert options["client_store_temporary_credential"] is False


def test_edit_keeps_foreign_options_for_other_db_types(qapp, tmp_path, two_keys) -> None:
    store = ConnectionStore(tmp_path)
    store.save(_make_cfg().model_copy(update={"options": {"sslmode": "require"}}), crypto_env=ENV_PRIMARY)
    dlg = ConnectionDialog(store, name="prod", crypto_env=ENV_PRIMARY)
    assert not dlg.sf_group.isVisibleTo(dlg)

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    assert store.load_by_name("prod").options == {"sslmode": "require"}


def test_switching_type_away_from_snowflake_drops_its_options(qapp, tmp_path, two_keys) -> None:
    """Snowflake-only keys must not leak into another driver's connect args."""
    store = ConnectionStore(tmp_path)
    store.save(
        ConnectionConfig(
            name="sf",
            type="snowflake",
            host="xy12345",
            port=443,
            database="ANALYTICS",
            username="u",
            options={"authenticator": "externalbrowser", "warehouse": "COMPUTE_WH"},
        ),
        crypto_env=ENV_PRIMARY,
    )
    dlg = ConnectionDialog(store, name="sf", crypto_env=ENV_PRIMARY)
    dlg.db_type_combo.setCurrentText("postgres")

    dlg._on_accept()

    assert dlg.result() == QDialog.DialogCode.Accepted
    assert store.load_by_name("sf").options == {}


# --- 20261209_001: read-only connection flag ---


def test_read_only_flag_saved_and_reloaded(qapp, tmp_path, two_keys) -> None:
    store = ConnectionStore(tmp_path)
    dlg = ConnectionDialog(store, crypto_env=ENV_PRIMARY)
    _fill_required(dlg)
    dlg.read_only_check.setChecked(True)
    dlg._on_accept()

    assert store.load_by_name("prod").read_only is True
    edit = ConnectionDialog(store, name="prod", crypto_env=ENV_PRIMARY)
    assert edit.read_only_check.isChecked()


def test_read_only_defaults_off(qapp) -> None:
    dlg = ConnectionDialog(ConnectionStore())
    assert dlg.read_only_check.isChecked() is False
