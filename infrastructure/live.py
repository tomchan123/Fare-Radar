"""Interactive setup and in-place updates for the live FareRadar stack."""

import argparse
import fcntl
import getpass
import json
import os
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

PROJECT = "fareradar-real"
ROOT = Path(__file__).resolve().parents[1]
PASSWORD_FILES = ("postgres_password", "database_password")


class WizardError(Exception):
    pass


@dataclass(frozen=True)
class LiveSettings:
    port: int
    base_url: str
    platform: str
    secrets_dir: str


def port_number(value) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise WizardError("Enter a port number between 1 and 65535.") from None
    if not 1 <= port <= 65535:
        raise WizardError("Enter a port number between 1 and 65535.")
    return port


def native_platform() -> str:
    architecture = platform.machine().lower()
    if architecture in {"arm64", "aarch64"}:
        return "linux/arm64"
    if architecture in {"x86_64", "amd64"}:
        return "linux/amd64"
    raise WizardError("Set FARE_PLATFORM to the Docker platform for this host.")


def write_private(path: Path, value: str):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(value)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def port_available(port: int) -> bool:
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def published_port(bindings: dict) -> str | None:
    for binding in bindings.get("8080/tcp") or ():
        return binding["HostPort"]
    return None


def ensure_passwords(directory: Path, existing_volume: bool):
    missing = [name for name in PASSWORD_FILES if not (directory / name).is_file()]
    if existing_volume and missing:
        raise WizardError(
            f"Live database already exists. Restore {', '.join(missing)} in {directory} "
            "or set FARE_SECRETS_DIR to the original secrets directory."
        )
    for name in missing:
        write_private(directory / name, secrets.token_hex(32) + "\n")
    if any(not (directory / name).read_text().strip() for name in PASSWORD_FILES):
        raise WizardError(f"A database password file in {directory} is empty.")


def save_api_key(directory: Path, change: bool, interactive: bool) -> Path:
    path = directory / "serpapi_key"
    has_key = path.is_file() and bool(path.read_text().strip())
    if not has_key and not interactive:
        raise WizardError("No saved SerpApi key. Run make live for setup.")
    if change or not has_key:
        prompt = (
            "New SerpApi key (Enter to keep the saved key): "
            if has_key
            else "SerpApi Free API key: "
        )
        key = getpass.getpass(prompt).strip()
        if key:
            write_private(path, key + "\n")
        elif not has_key:
            raise WizardError("A SerpApi key is required. Run make live to try again.")
    path.chmod(0o600)
    return path


class LiveWizard:
    def __init__(self, root: Path = ROOT, project: str = PROJECT):
        self.root = root
        self.project = project
        self.state = root / ".secrets" / "live-config.json"

    def docker(self, *args: str, capture: bool = True, env: dict | None = None) -> str:
        try:
            result = subprocess.run(
                ["docker", *args],
                cwd=self.root,
                env=env,
                check=True,
                stdout=subprocess.PIPE if capture else None,
                text=True,
            )
        except FileNotFoundError:
            raise WizardError("Install Docker with Compose v2 and start Docker.") from None
        except subprocess.CalledProcessError as exc:
            raise WizardError(
                f"Docker command failed (exit {exc.returncode}). See the output above."
            ) from None
        return result.stdout.strip() if capture else ""

    def existing_api(self) -> dict:
        container = self.docker(
            "ps",
            "--all",
            "--quiet",
            "--filter",
            f"label=com.docker.compose.project={self.project}",
            "--filter",
            "label=com.docker.compose.service=api",
        ).splitlines()
        return json.loads(self.docker("inspect", container[0]))[0] if container else {}

    def settings(self, api: dict) -> LiveSettings:
        bindings = api.get("HostConfig", {}).get("PortBindings", {}) or {}
        running_port = published_port(bindings)
        sources = {mount["Destination"]: mount["Source"] for mount in api.get("Mounts", [])}
        if self.state.is_file():
            try:
                saved = LiveSettings(**json.loads(self.state.read_text()))
                return LiveSettings(
                    port_number(saved.port),
                    saved.base_url,
                    saved.platform,
                    os.getenv("FARE_SECRETS_DIR", saved.secrets_dir),
                )
            except (TypeError, ValueError, WizardError):
                raise WizardError(f"Invalid live settings in {self.state}.") from None
        port = port_number(running_port or os.getenv("FARE_PORT", "8081"))
        url = next(
            (
                item.partition("=")[2]
                for item in api.get("Config", {}).get("Env", [])
                if item.startswith("APP_BASE_URL=")
            ),
            os.getenv("APP_BASE_URL") or f"http://localhost:{port}",
        )
        mount = sources.get("/run/secrets/database_password")
        prior_directory = Path(mount).parent if mount else None
        inferred_directory = (
            str(prior_directory) if prior_directory and prior_directory.is_dir() else ".secrets"
        )
        directory = os.getenv("FARE_SECRETS_DIR", inferred_directory)
        target_platform = os.getenv("FARE_PLATFORM")
        if not target_platform and api.get("Image"):
            target_platform = self.docker(
                "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", api["Image"]
            )
        return LiveSettings(port, url, target_platform or native_platform(), directory)

    def existing_volume(self) -> bool:
        return bool(
            self.docker(
                "volume",
                "ls",
                "--quiet",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--filter",
                "label=com.docker.compose.volume=pgdata",
            )
        )

    def prompt_port(self, settings: LiveSettings) -> LiveSettings:
        while True:
            choice = input(f"Portal port [{settings.port}]: ").strip()
            try:
                port = port_number(choice or settings.port)
                break
            except WizardError as exc:
                print(exc)
        if port == settings.port or urlsplit(settings.base_url).scheme == "https":
            base_url = settings.base_url
        else:
            base_url = f"http://localhost:{port}"
        return LiveSettings(port, base_url, settings.platform, settings.secrets_dir)

    def run(self, *, unattended: bool):
        self.state.parent.mkdir(mode=0o700, exist_ok=True)
        with self.state.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WizardError("Another FareRadar live setup or update is running.") from None
            self.deploy(unattended=unattended)

    def deploy(self, *, unattended: bool):
        self.docker("compose", "version")
        api = self.existing_api()
        settings = self.settings(api)
        has_volume = self.existing_volume()
        if unattended and not has_volume:
            raise WizardError("No live database was found. Run make live for first-time setup.")
        editing = False
        if not unattended:
            if not sys.stdin.isatty():
                raise WizardError(
                    "Run make live in a terminal, or use make live-update after setup."
                )
            print(f"\nFareRadar live · {settings.base_url}")
            print(f"  1. {'Update or start' if has_volume else 'Set up'} live FareRadar")
            print("  2. Change port or SerpApi key")
            print("  3. Exit")
            choice = input("Choose [1]: ").strip() or "1"
            if choice == "3":
                return
            if choice not in {"1", "2"}:
                raise WizardError("Choose 1, 2 or 3.")
            editing = choice == "2"
            if editing or not has_volume:
                settings = self.prompt_port(settings)
        bindings = api.get("NetworkSettings", {}).get("Ports", {}) or {}
        running_port = published_port(bindings)
        if not (api.get("State", {}).get("Running") and running_port == str(settings.port)):
            if not port_available(settings.port):
                raise WizardError(
                    f"Port {settings.port} is in use. Run make live and choose a different port."
                )

        directory = (self.root / settings.secrets_dir).resolve()
        directory.mkdir(mode=0o700, exist_ok=True, parents=True)
        ensure_passwords(directory, has_volume)
        email_directory = directory / "email-settings"
        email_directory.mkdir(mode=0o700, exist_ok=True)
        email_directory.chmod(0o700)
        key_file = save_api_key(directory, editing, not unattended)
        write_private(self.state, json.dumps(asdict(settings), indent=2) + "\n")

        env = os.environ | {
            "FARERADAR_MODE": "real",
            "SERPAPI_ENABLED": "1",
            "SERPAPI_FIXTURE": "0",
            "FARERADAR_IMAGE": "fareradar:live",
            "APP_BASE_URL": settings.base_url,
            "FARE_PORT": str(settings.port),
            "FARE_PLATFORM": settings.platform,
            "FARE_SECRETS_DIR": str(directory),
            "FARE_UID": str(os.getuid()),
            "FARE_GID": str(os.getgid()),
            "SERPAPI_KEY_REVISION": str(key_file.stat().st_mtime_ns),
            "BUILDKIT_PROGRESS": "plain",
        }
        compose: tuple[str, ...] = (
            "compose",
            "--ansi",
            "never",
            "-p",
            self.project,
            "-f",
            "compose.yml",
            "-f",
            "compose.serpapi.yml",
            "-f",
            "compose.email-settings.yml",
        )
        resend_key = directory / "resend_api_key"
        if resend_key.is_file():
            if not resend_key.read_text().strip():
                raise WizardError("The saved Resend API key is empty.")
            resend_key.chmod(0o600)
            env["RESEND_KEY_REVISION"] = str(resend_key.stat().st_mtime_ns)
            compose += ("-f", "compose.resend.yml")
        self.docker(
            *compose,
            "up",
            "-d",
            "--build",
            "--wait",
            "--wait-timeout",
            "180",
            env=env,
            capture=False,
        )
        owner = self.docker(
            *compose, "exec", "-T", "api", "python", "-m", "app.cli", "owner-status", env=env
        )
        if owner == "missing":
            if unattended:
                raise WizardError("Run make live to create the initial owner account.")
            email = input("Owner email: ").strip()
            if not email:
                raise WizardError("An owner email is required. Run make live to finish setup.")
            self.docker(
                *compose,
                "exec",
                "api",
                "python",
                "-m",
                "app.cli",
                "bootstrap",
                "--",
                email,
                env=env,
                capture=False,
            )
        elif owner != "configured":
            raise WizardError("Could not determine whether the live owner account is configured.")
        print(f"\nFareRadar live is ready at {settings.base_url}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update", action="store_true", help="Rebuild and start using the saved key"
    )
    args = parser.parse_args()
    try:
        LiveWizard().run(unattended=args.update)
    except (WizardError, OSError) as exc:
        print(f"FareRadar: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nFareRadar setup cancelled.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
