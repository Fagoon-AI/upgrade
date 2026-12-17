"""Pairing a phone with this computer (see protocol.py, Pairing).

A phone has no login. It joins with a device token that it gets once, for a
six-digit code the web app shows for five minutes. In the desktop app the
phone talks to a second port, open to the local network and served over TLS
with a certificate this install made for itself. The QR code carries the
certificate's fingerprint, so the phone talks to this computer and to nothing
else that answers at its address.

That port answers two things only: the claim of a code, and the Live session
for a device token. It opens when the user first asks for a pairing code, and
at startup if a phone is already paired. LIVE_PHONE_PORT is the port (the
desktop app sets it); without it there is no pairing.

Kept in DATA_DIR: live_devices.json (the paired phones, with only a hash of
each token), live_phone_cert.pem and live_phone_key.pem. Without DATA_DIR it
lasts as long as the process.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import hashlib
import ipaddress
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from loguru import logger

CODE_TTL = 300.0     # seconds a pairing code is good for
CODE_DIGITS = 6
MAX_WRONG = 5        # wrong codes before every pending code is cancelled
MAX_DEVICES = 10     # phones one user can have paired
NAME_MAX = 60
SEEN_EVERY = 600.0   # seconds between writes of "last seen"
PORTS_TO_TRY = 5     # LIVE_PHONE_PORT and the next few, if it is taken
SCOPE_KEY = "upgrade.phone"  # set on what arrives through the phone's port

_lock = threading.Lock()
_memory: dict[str, dict[str, Any]] = {}
_codes: dict[str, tuple[str, float]] = {}  # code -> (user id, when it runs out)
_wrong = 0
_temp_dir: str | None = None


class PairingError(Exception):
    """Pairing cannot go on; the message is for the user."""

    def __init__(self, message: str, status: int = 403) -> None:
        super().__init__(message)
        self.status = status


# --- the paired phones --------------------------------------------------------

def _data_dir() -> Path | None:
    data = os.environ.get("DATA_DIR")
    return Path(data) if data else None


def _read() -> dict[str, dict[str, Any]]:
    folder = _data_dir()
    if folder is None:
        return _memory
    path = folder / "live_devices.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _write(devices: dict[str, dict[str, Any]]) -> None:
    folder = _data_dir()
    if folder is None:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / "live_devices.json.new"
        temporary.write_text(json.dumps(devices, indent=1), encoding="utf-8")
        os.replace(temporary, folder / "live_devices.json")
    except OSError as e:
        logger.warning(f"Live: could not save the paired phones: {e}")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _name(value: Any) -> str:
    text = value if isinstance(value, str) else ""
    text = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return " ".join(text.split())[:NAME_MAX] or "Phone"


def _public(device_id: str, device: dict[str, Any]) -> dict[str, Any]:
    return {"id": device_id, "name": device.get("name") or "Phone",
            "created": device.get("created"), "seen": device.get("seen")}


def devices(user_id: str) -> list[dict[str, Any]]:
    """The phones this user has paired, oldest first."""
    with _lock:
        found = [_public(i, d) for i, d in _read().items() if d.get("user") == user_id]
    return sorted(found, key=lambda d: str(d["created"]))


def any_paired() -> bool:
    with _lock:
        return bool(_read())


def find(token: Any) -> dict[str, Any] | None:
    """Whose phone this device token is: {"id", "user", "name"}, or None."""
    if not isinstance(token, str) or not 20 <= len(token) <= 200:
        return None
    wanted = _hash(token)
    with _lock:
        saved = _read()
        for device_id, device in saved.items():
            if secrets.compare_digest(str(device.get("hash") or ""), wanted):
                if time.time() - float(device.get("seen_at") or 0) > SEEN_EVERY:
                    device["seen"], device["seen_at"] = _now(), time.time()
                    _write(saved)
                return {"id": device_id, "user": str(device.get("user") or ""), "name": device.get("name") or "Phone"}
    return None


def forget(user_id: str, device_id: str) -> bool:
    """Unpairs a phone. False when this user has no such phone."""
    with _lock:
        saved = _read()
        if saved.get(device_id, {}).get("user") != user_id:
            return False
        del saved[device_id]
        _write(saved)
    return True


# --- pairing codes ------------------------------------------------------------

def new_code(user_id: str) -> str:
    """A code for this user's next phone. It replaces the one they had."""
    global _wrong
    now = time.monotonic()
    with _lock:
        for code in [c for c, (user, expires) in _codes.items() if user == user_id or expires <= now]:
            del _codes[code]
        while True:
            code = "".join(secrets.choice("0123456789") for _ in range(CODE_DIGITS))
            if code not in _codes:
                break
        _codes[code] = (user_id, now + CODE_TTL)
        _wrong = 0
    return code


def claim(code: Any, name: Any) -> tuple[str, dict[str, Any]]:
    """Trades a pairing code for a device token: (token, {"id", "user", "name"}).

    A code works once. After MAX_WRONG wrong codes every pending code is
    cancelled, so guessing gets a handful of tries in a million.
    """
    global _wrong
    digits = "".join(c for c in str(code or "") if c.isdigit())
    now = time.monotonic()
    with _lock:
        entry = _codes.pop(digits, None) if len(digits) == CODE_DIGITS else None
        if entry is None or entry[1] <= now:
            _wrong += 1
            if _wrong >= MAX_WRONG:
                _codes.clear()
                _wrong = 0
                raise PairingError("Too many wrong codes. Show a new code on your computer and try again.")
            raise PairingError("That code is not right, or it has run out. Show a new one on your computer.")
        user_id = entry[0]
        saved = _read()
        if sum(1 for d in saved.values() if d.get("user") == user_id) >= MAX_DEVICES:
            raise PairingError(f"{MAX_DEVICES} phones are already paired. Remove one on your computer first.", 409)
        token, device_id = secrets.token_urlsafe(32), uuid.uuid4().hex[:12]
        saved[device_id] = {"user": user_id, "name": _name(name), "hash": _hash(token),
                            "created": _now(), "seen": _now(), "seen_at": time.time()}
        _write(saved)
    logger.info(f"Live: paired a phone ({saved[device_id]['name']})")
    return token, {"id": device_id, "user": user_id, "name": saved[device_id]["name"]}


# --- the certificate ----------------------------------------------------------

def _certificate_dir() -> Path:
    global _temp_dir
    folder = _data_dir()
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    if _temp_dir is None:
        _temp_dir = tempfile.mkdtemp(prefix="upgrade-phone-")
    return Path(_temp_dir)


def certificate() -> tuple[Path, Path, str]:
    """This install's own certificate: (certificate file, key file, SHA-256
    fingerprint of the certificate in hex). Made the first time it is asked for."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    folder = _certificate_dir()
    cert_file, key_file = folder / "live_phone_cert.pem", folder / "live_phone_key.pem"
    with _lock:
        if cert_file.exists() and key_file.exists():
            try:
                existing = x509.load_pem_x509_certificate(cert_file.read_bytes())
                if existing.not_valid_after_utc > datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30):
                    return cert_file, key_file, existing.fingerprint(hashes.SHA256()).hex()
            except ValueError:
                pass  # unreadable: make a new one (paired phones then pair again)
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Upgrade on {socket.gethostname()}"[:64])])
        now = datetime.datetime.now(datetime.UTC)
        made = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("upgrade.local")]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256())
        )
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        with contextlib.suppress(OSError):
            os.chmod(key_file, 0o600)
        cert_file.write_bytes(made.public_bytes(serialization.Encoding.PEM))
        return cert_file, key_file, made.fingerprint(hashes.SHA256()).hex()


# --- where the phone finds this computer ---------------------------------------

def configured_port() -> int | None:
    """LIVE_PHONE_PORT, or None: no pairing on this Upgrade."""
    try:
        port = int(os.environ.get("LIVE_PHONE_PORT") or 0)
    except ValueError:
        return None
    return port if 0 < port < 65536 else None


def _usable(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and not (ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified)


def lan_addresses() -> list[str]:
    """This computer's addresses on its networks, the one the internet goes out of first."""
    explicit = [a.strip() for a in os.environ.get("LIVE_PHONE_ADDRESSES", "").split(",") if a.strip()]
    if explicit:
        return explicit[:4]
    found: list[str] = []
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # no packet is sent: this only asks which address would be used
        found.append(probe.getsockname()[0])
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    unique = [a for i, a in enumerate(found) if _usable(a) and a not in found[:i]]
    return unique[:4]


def link(addresses: list[str], code: str, fingerprint: str) -> str:
    """What the QR code holds."""
    return "upgrade://pair?" + urlencode([*[("a", a) for a in addresses], ("c", code), ("f", fingerprint)])


# --- the phone's port ----------------------------------------------------------

class PhoneGate:
    """What the local network may reach: the claim of a pairing code and the
    Live session. Everything else of the app answers 404 here."""

    def __init__(self, app: Any, prefix: str) -> None:
        self.app = app
        self.claim_path, self.session_path = f"{prefix}/live/pair/claim", f"{prefix}/live/session"

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        kind, path = scope["type"], str(scope.get("path") or "").rstrip("/")
        allowed = ((kind == "http" and path == self.claim_path and scope.get("method") == "POST")
                   or (kind == "websocket" and path == self.session_path))
        if allowed:
            await self.app({**scope, SCOPE_KEY: True}, receive, send)
        elif kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        elif kind == "http":
            await send({"type": "http.response.start", "status": 404,
                        "headers": [(b"content-type", b"application/json"), (b"connection", b"close")]})
            await send({"type": "http.response.body", "body": b'{"detail":"Not found."}'})


class _Door:
    """The running listener."""

    def __init__(self, server: Any, task: asyncio.Task, port: int) -> None:
        self.server, self.task, self.port = server, task, port


_door: _Door | None = None
_door_lock: asyncio.Lock | None = None


def door_port() -> int | None:
    """The port phones connect to, when it is open."""
    return _door.port if _door is not None and not _door.task.done() else None


def _listen(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            # On Windows SO_REUSEADDR lets another program take the port over.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((os.environ.get("LIVE_PHONE_HOST", "0.0.0.0"), port))  # every network: the phone is on one
        listener.set_inheritable(False)
    except OSError:
        listener.close()
        raise
    return listener


async def open_door(app: Any, prefix: str) -> int:
    """Opens the phone's port if it is not open yet, and says which it is."""
    global _door, _door_lock
    import uvicorn

    first = configured_port()
    if first is None:
        raise PairingError("Pairing a phone is part of the Upgrade desktop app. "
                           "On a hosted Upgrade, sign in on the phone with its address instead.", 404)
    if _door_lock is None:
        _door_lock = asyncio.Lock()
    async with _door_lock:
        open_port = door_port()
        if open_port is not None:
            return open_port
        cert_file, key_file, _ = await asyncio.to_thread(certificate)
        listener, port = None, first
        for candidate in range(first, min(first + PORTS_TO_TRY, 65536)):
            try:
                listener, port = _listen(candidate), candidate
                break
            except OSError as e:
                logger.info(f"Live: the phone's port {candidate} is not free ({e})")
        if listener is None:
            raise PairingError("This computer could not open a port for the phone. "
                               "Close what is using it, or set LIVE_PHONE_PORT to another.", 503)

        class Server(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self) -> Iterator[None]:
                yield  # the process's signals belong to the main server

        config = uvicorn.Config(PhoneGate(app, prefix), ssl_certfile=str(cert_file), ssl_keyfile=str(key_file),
                                lifespan="off", log_config=None, access_log=False, server_header=False,
                                timeout_keep_alive=5, timeout_graceful_shutdown=3)
        server = Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]), name="live-phone-door")
        for _ in range(100):
            if server.started or task.done():
                break
            await asyncio.sleep(0.05)
        if task.done() or not server.started:
            server.should_exit = True
            listener.close()
            raise PairingError("This computer could not open a port for the phone.", 503)
        _door = _Door(server, task, port)
        logger.info(f"Live: phones can connect on port {port} (TLS, this install's own certificate)")
        return port


async def open_door_if_paired(app: Any, prefix: str) -> None:
    """At startup: a phone that is already paired should find the computer."""
    if configured_port() is None or not any_paired():
        return
    try:
        await open_door(app, prefix)
    except PairingError as e:
        logger.warning(f"Live: paired phones cannot connect: {e}")


async def close_door() -> None:
    global _door
    door, _door = _door, None
    if door is None:
        return
    door.server.should_exit = True
    with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
        await asyncio.wait_for(door.task, 6)
