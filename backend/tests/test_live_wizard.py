import json
from stat import S_IMODE
from types import SimpleNamespace

import pytest

from infrastructure import live


def mock_docker(monkeypatch, wizard, *, volume=False, api=None, owner="configured"):
    calls = []

    def docker(*args, env=None, capture=True):
        calls.append((args, env, capture))
        if args[0] == "volume":
            return "existing-volume" if volume else ""
        if args[0] == "ps":
            return "existing-api" if api else ""
        if args[0] == "inspect":
            return json.dumps([api])
        if args[0] == "image":
            return "linux/amd64"
        if args[-1] == "owner-status":
            return owner
        return ""

    monkeypatch.setattr(wizard, "docker", docker)
    monkeypatch.setattr(live, "port_available", lambda port: True)
    return calls


def terminal(monkeypatch, answers):
    choices = iter(answers)
    monkeypatch.setattr(live.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt: next(choices))


def test_first_time_setup_creates_private_files_and_bootstraps_owner(tmp_path, monkeypatch, capsys):
    wizard = live.LiveWizard(tmp_path)
    calls = mock_docker(monkeypatch, wizard, owner="missing")
    monkeypatch.delenv("FARE_SECRETS_DIR", raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    terminal(monkeypatch, ["1", "8181", "owner@example.test"])
    monkeypatch.setattr(live.getpass, "getpass", lambda prompt: "fixture-secret")
    wizard.run(unattended=False)

    saved = json.loads(wizard.state.read_text())
    assert saved["port"] == 8181
    assert saved["base_url"] == "http://localhost:8181"
    for name in (*live.PASSWORD_FILES, "serpapi_key"):
        path = tmp_path / ".secrets" / name
        assert path.read_text().strip()
        assert S_IMODE(path.stat().st_mode) == 0o600
    assert "fixture-secret" not in wizard.state.read_text()
    assert "fixture-secret" not in capsys.readouterr().out
    assert any(
        args[-3:] == ("bootstrap", "--", "owner@example.test") and not capture
        for args, env, capture in calls
    )
    update_env = next(env for args, env, _ in calls if "up" in args)
    assert update_env["FARERADAR_MODE"] == "real"
    assert update_env["SERPAPI_FIXTURE"] == "0"
    assert update_env["FARE_PORT"] == "8181"


def test_existing_manual_stack_update_reuses_published_port_credentials_and_owner(
    tmp_path, monkeypatch
):
    wizard = live.LiveWizard(tmp_path)
    directory = tmp_path / "manual-secrets"
    directory.mkdir()
    for name in (*live.PASSWORD_FILES, "serpapi_key"):
        (directory / name).write_text(f"existing {name}\n")
    monkeypatch.delenv("FARE_PLATFORM", raising=False)
    api = {
        "Image": "sha256:test-image",
        "HostConfig": {"PortBindings": {"8080/tcp": [{"HostPort": "8092"}]}},
        "Config": {"Env": ["APP_BASE_URL=http://localhost:8092"]},
        "State": {"Running": True},
        "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": "8092"}]}},
        "Mounts": [
            {
                "Destination": "/run/secrets/database_password",
                "Source": str(directory / "database_password"),
            }
        ],
    }
    calls = mock_docker(monkeypatch, wizard, volume=True, api=api)
    monkeypatch.setattr(live, "port_available", lambda port: False)
    monkeypatch.setattr(
        "builtins.input", lambda prompt: pytest.fail("An update prompted for input")
    )

    wizard.run(unattended=True)

    update_env = next(env for args, env, _ in calls if "up" in args)
    assert update_env["FARE_PORT"] == "8092"
    assert update_env["FARE_PLATFORM"] == "linux/amd64"
    assert update_env["FARE_SECRETS_DIR"] == str(directory)
    assert not any("bootstrap" in args or "down" in args for args, _, _ in calls)
    for name in (*live.PASSWORD_FILES, "serpapi_key"):
        assert (directory / name).read_text() == f"existing {name}\n"


def test_existing_volume_without_original_passwords_is_left_alone(tmp_path, monkeypatch):
    wizard = live.LiveWizard(tmp_path)
    calls = mock_docker(monkeypatch, wizard, volume=True)
    monkeypatch.delenv("FARE_SECRETS_DIR", raising=False)
    with pytest.raises(live.WizardError, match="Restore postgres_password"):
        wizard.run(unattended=True)
    assert not (tmp_path / ".secrets" / "postgres_password").exists()
    assert not any("up" in args for args, _, _ in calls)


def test_unattended_update_cannot_create_new_database(tmp_path, monkeypatch):
    wizard = live.LiveWizard(tmp_path)
    calls = mock_docker(monkeypatch, wizard)
    with pytest.raises(live.WizardError, match="No live database was found"):
        wizard.run(unattended=True)
    assert not any("up" in args for args, _, _ in calls)
    assert not wizard.state.exists()


def test_rotating_key_changes_worker_recreation_label(tmp_path, monkeypatch):
    wizard = live.LiveWizard(tmp_path)
    directory = tmp_path / ".secrets"
    directory.mkdir()
    for name in (*live.PASSWORD_FILES, "serpapi_key"):
        (directory / name).write_text(f"existing {name}")
    calls = mock_docker(monkeypatch, wizard, volume=True)
    monkeypatch.delenv("FARE_SECRETS_DIR", raising=False)
    key = directory / "serpapi_key"
    old_revision = str(key.stat().st_mtime_ns)
    terminal(monkeypatch, ["2", ""])
    monkeypatch.setattr(live.getpass, "getpass", lambda prompt: "new-fixture-key")

    wizard.run(unattended=False)

    update_env = next(env for args, env, _ in calls if "up" in args)
    assert update_env["SERPAPI_KEY_REVISION"] == str(key.stat().st_mtime_ns)
    assert update_env["SERPAPI_KEY_REVISION"] != old_revision
    assert key.read_text().strip() == "new-fixture-key"


def test_wizard_refuses_to_overlap_another_update(tmp_path, monkeypatch):
    wizard = live.LiveWizard(tmp_path)
    calls = mock_docker(monkeypatch, wizard)
    wizard.state.parent.mkdir()
    with wizard.state.with_suffix(".lock").open("a") as lock:
        live.fcntl.flock(lock, live.fcntl.LOCK_EX | live.fcntl.LOCK_NB)
        with pytest.raises(live.WizardError, match="Another FareRadar live setup"):
            wizard.run(unattended=True)
    assert not calls


def test_live_update_mounts_resend_key_when_configured(tmp_path, monkeypatch):
    wizard = live.LiveWizard(tmp_path)
    directory = tmp_path / ".secrets"
    directory.mkdir()
    monkeypatch.delenv("FARE_SECRETS_DIR", raising=False)
    for name in (*live.PASSWORD_FILES, "serpapi_key", "resend_api_key"):
        (directory / name).write_text(f"fixture {name}")
    calls = mock_docker(monkeypatch, wizard, volume=True)

    wizard.run(unattended=True)

    args, env, _ = next(call for call in calls if "up" in call[0])
    assert "compose.resend.yml" in args
    assert "compose.email-settings.yml" in args
    assert S_IMODE((directory / "email-settings").stat().st_mode) == 0o700
    assert env["RESEND_KEY_REVISION"] == str((directory / "resend_api_key").stat().st_mtime_ns)
    assert "fixture resend_api_key" not in env.values()
    assert S_IMODE((directory / "resend_api_key").stat().st_mode) == 0o600
