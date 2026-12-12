"""Local Resend settings shared by the web API and the delivery worker."""

import fcntl
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ResendSettings:
    sender: str
    key: str = field(repr=False)


class InvalidResendKey(ValueError):
    pass


def read_settings(filename: str) -> ResendSettings | None:
    if not filename:
        return None
    try:
        data = Path(filename).read_text()
    except FileNotFoundError:
        return None
    return ResendSettings(**json.loads(data))


def save_settings(filename: str, sender: str, key: str = "") -> ResendSettings:
    path = Path(filename)
    # Serialise sender-only updates with key rotations and disabling delivery.
    fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if sender and not key:
            previous = read_settings(filename)
            key = previous.key if previous else ""
        if sender and not re.fullmatch(r"re_[A-Za-z0-9_-]{9,253}", key):
            raise InvalidResendKey("Enter a Resend sending API key")
        setting = ResendSettings(sender, key if sender else "")
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump({"sender": setting.sender, "key": setting.key}, output)
                output.flush()
                os.fsync(output.fileno())
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return setting


def settings_status(settings, saved: ResendSettings | None):
    can_configure = settings.mode == "real" and bool(settings.resend_settings_file)
    if settings.mode != "real":
        return {"editable": False, "source": "demo", "sender": None}
    if saved is not None:
        source = "web" if saved.key else "disabled"
        return {"editable": can_configure, "source": source, "sender": saved.sender or None}
    source = "server" if settings.email_provider == "resend" else "unconfigured"
    return {"editable": can_configure, "source": source, "sender": settings.resend_from or None}
