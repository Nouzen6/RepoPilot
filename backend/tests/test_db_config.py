import os
from pathlib import Path

import pytest
from pydantic_settings import SettingsError

from app.core.config import ENV_FILE, Settings, get_settings


@pytest.fixture(autouse=True)
def isolate_db_settings(monkeypatch):
    for name in tuple(os.environ):
        if name.upper().startswith("POSTGRES_"):
            monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


def test_project_dotenv_is_absolute_and_independent_of_working_directory(
    tmp_path, monkeypatch
):
    assert ENV_FILE == Path(__file__).resolve().parents[2] / ".env"
    project = tmp_path / "repopilot"
    project.mkdir()
    env_file = project / ".env"
    env_file.write_text(
        "POSTGRES_DB=audit_db\n"
        "POSTGRES_USER=audit_user\n"
        "POSTGRES_HOST_PORT=15432\n"
        "POSTGRES_PASSWORD=fixture-password\n"
        "UNRELATED_COMPOSE_VARIABLE=ignored\n",
        encoding="utf-8",
    )
    backend = project / "backend"
    backend.mkdir()
    (backend / ".env").write_text("POSTGRES_HOST_PORT=9000\n", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    monkeypatch.chdir(backend)

    settings = get_settings()
    assert (settings.postgres_db, settings.postgres_user) == ("audit_db", "audit_user")
    assert settings.postgres_host == "127.0.0.1"
    assert settings.postgres_host_port == 15432


def test_process_environment_overrides_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_HOST_PORT=15432\nPOSTGRES_PASSWORD=file-fixture\n", encoding="utf-8"
    )
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    monkeypatch.setenv("POSTGRES_HOST_PORT", "15433")
    monkeypatch.setenv("POSTGRES_HOST", "database.test")
    monkeypatch.setenv("POSTGRES_PASSWORD", "process-fixture")

    settings = get_settings()
    assert settings.postgres_host_port == 15433
    assert settings.postgres_host == "database.test"
    assert settings.postgres_password.get_secret_value() == "process-fixture"
    assert "process-fixture" not in repr(settings)


def test_missing_password_is_rejected(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST_PORT", "15432")
    with pytest.raises(SettingsError, match=r"postgres_password \(missing\)"):
        get_settings()


@pytest.mark.parametrize("password", ["", "   "])
def test_empty_or_blank_password_is_rejected(monkeypatch, password):
    monkeypatch.setenv("POSTGRES_HOST_PORT", "15432")
    monkeypatch.setenv("POSTGRES_PASSWORD", password)
    with pytest.raises(SettingsError, match="postgres_password"):
        get_settings()


@pytest.mark.parametrize("port", ["0", "65536", "not-a-port"])
def test_invalid_port_is_rejected(monkeypatch, port):
    monkeypatch.setenv("POSTGRES_HOST_PORT", port)
    monkeypatch.setenv("POSTGRES_PASSWORD", "fixture-password")
    with pytest.raises(SettingsError, match="postgres_host_port"):
        get_settings()


def test_configuration_error_does_not_retain_or_print_input(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST_PORT", "private-input")
    monkeypatch.setenv("POSTGRES_PASSWORD", "private-fixture-password")
    with pytest.raises(SettingsError) as error:
        get_settings()
    assert "postgres_host_port" in str(error.value)
    assert "private-input" not in str(error.value)
    assert "private-fixture-password" not in repr(error.value)
    assert error.value.__context__ is None
