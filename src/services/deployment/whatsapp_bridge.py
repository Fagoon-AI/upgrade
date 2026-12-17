"""The app's own WhatsApp gateway (whatsapp-bridge/), run as a child process.

Deploying an agent to WhatsApp by QR code needs a program that holds the
WhatsApp Web connection. On a server that is Evolution API, a separate
container. The desktop app has no containers, so it ships a small gateway of
its own that runs on the Node.js it already bundles. This module finds it,
starts it the first time it is needed and stops it with the app.

The gateway listens on 127.0.0.1 only, on a port it picks, and takes requests
that carry the key made here for this run.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from loguru import logger

START_TIMEOUT = 30.0  # seconds for the gateway to report its port
NODE_MINIMUM = 20


class GatewayUnavailable(RuntimeError):
    """WhatsApp cannot be linked here; the message says why, for the user."""


def _roots() -> list[Path]:
    """Folders that may hold whatsapp-bridge/ and node/: the repository in
    development, the install folder (above app/) in the desktop app."""
    here = Path(__file__).resolve()
    return [here.parents[3], here.parents[4]]


def bridge_dir() -> Path | None:
    candidates = [Path(p) for p in [os.environ.get("WHATSAPP_BRIDGE_DIR")] if p]
    candidates += [root / "whatsapp-bridge" for root in _roots()]
    for folder in candidates:
        if (folder / "bridge.mjs").is_file():
            return folder
    return None


def node_path() -> str | None:
    override = os.environ.get("UPGRADE_NODE")
    if override and Path(override).is_file():
        return override
    for root in _roots():
        for bundled in (root / "node" / "node.exe", root / "node" / "bin" / "node"):
            if bundled.is_file():
                return str(bundled)
    return shutil.which("node")


def data_dir() -> Path:
    base = os.environ.get("DATA_DIR")
    return (Path(base) if base else Path.home() / ".upgrade") / "whatsapp"


def available() -> bool:
    """Whether the built-in gateway can run here (not whether it is running)."""
    folder = bridge_dir()
    return bool(folder and (folder / "node_modules" / "baileys").is_dir() and node_path())


class Bridge:
    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._url = ""
        self._key = ""
        self._readers: list[asyncio.Task] = []

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def ensure_running(self) -> tuple[str, str]:
        """(base URL, API key) of the gateway, starting it if it is not up."""
        async with self._lock:
            if self.running:
                return self._url, self._key
            folder, node = bridge_dir(), node_path()
            if not folder or not node:
                raise GatewayUnavailable(
                    "This installation has no WhatsApp gateway. Reinstall Upgrade, or set EVOLUTION_API_URL "
                    "to an Evolution API server."
                )
            if not (folder / "node_modules" / "baileys").is_dir():
                raise GatewayUnavailable(f"The WhatsApp gateway is not installed yet: run `npm install` in {folder}.")
            key = secrets.token_urlsafe(32)
            env = dict(os.environ)
            env.update({
                "BRIDGE_API_KEY": key,
                "BRIDGE_DATA_DIR": str(data_dir()),
                "BRIDGE_PORT": "0",
                "BRIDGE_PARENT_PID": str(os.getpid()),  # it stops itself if this process dies
            })
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # no console window
            try:
                self._process = await asyncio.create_subprocess_exec(
                    node, str(folder / "bridge.mjs"),
                    cwd=str(folder), env=env, stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=flags,
                )
            except OSError as e:
                raise GatewayUnavailable(f"The WhatsApp gateway could not be started: {e}") from e
            self._readers = [asyncio.create_task(self._log(self._process.stderr))]
            try:
                port = await asyncio.wait_for(self._port(self._process.stdout), START_TIMEOUT)
            except (asyncio.TimeoutError, GatewayUnavailable) as e:
                await self._stop()
                detail = str(e) or f"it did not start within {int(START_TIMEOUT)} seconds"
                raise GatewayUnavailable(f"The WhatsApp gateway did not start: {detail}") from e
            self._readers.append(asyncio.create_task(self._log(self._process.stdout)))
            self._url, self._key = f"http://127.0.0.1:{port}", key
            logger.info(f"WhatsApp gateway running on port {port} (pid {self._process.pid})")
            return self._url, self._key

    @staticmethod
    async def _port(stdout: asyncio.StreamReader) -> int:
        """The port from the gateway's first line: {"listening": 12345}."""
        while True:
            line = await stdout.readline()
            if not line:
                raise GatewayUnavailable("it stopped right away (Node.js 20 or newer is needed)")
            try:
                return int(json.loads(line)["listening"])
            except (ValueError, KeyError, TypeError):
                logger.info(f"WhatsApp gateway: {line.decode(errors='replace').rstrip()}")

    @staticmethod
    async def _log(stream: asyncio.StreamReader) -> None:
        # The pipes must be read to the end, or the gateway blocks once they fill.
        while line := await stream.readline():
            text = line.decode(errors="replace").rstrip()
            if text:
                logger.info(f"WhatsApp gateway: {text[:500]}")

    async def _stop(self) -> None:
        process, self._process = self._process, None
        for reader in self._readers:
            reader.cancel()
        self._readers = []
        if process is None or process.returncode is not None:
            return
        try:
            process.terminate()
            await asyncio.wait_for(process.wait(), 5)
        except (asyncio.TimeoutError, ProcessLookupError):
            try:
                process.kill()
            except ProcessLookupError:
                pass

    async def stop(self) -> None:
        async with self._lock:
            await self._stop()


bridge = Bridge()
