"""Upgrade desktop launcher.

Starts everything Upgrade needs on this computer, with no Docker:

  1. Postgres 16 + pgvector (bundled by the ``pgserver`` wheel), on 127.0.0.1:54329
  2. Database migrations and the default admin user
  3. The FastAPI backend on 127.0.0.1:8000, which runs the bundled AI models
     itself with llama.cpp (no Ollama or other model server)
  4. The Next.js frontend on 127.0.0.1:3000

then opens http://localhost:3000 in the browser and sits in the system tray
until the user chooses Quit, which stops everything again.

Install layout (UPGRADE_ROOT, the folder above this file):

  python/    Python 3.12 with every backend dependency (Windows: embeddable build)
  app/       backend source (src/, alembic/, alembic.ini, scripts/)
  frontend/  Next.js standalone build (server.js, .next/, public/)
  node/      Node.js runtime
  models/    bundled GGUF models and their models.json manifest
  launcher/  this file

User data lives outside the install folder so updates and uninstalls keep it:
%LOCALAPPDATA%\\Upgrade on Windows, ~/.local/share/upgrade-desktop elsewhere.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""

ROOT = Path(os.environ.get("UPGRADE_ROOT") or Path(__file__).resolve().parent.parent)
if IS_WINDOWS:
    DATA = Path(os.environ.get("UPGRADE_DATA") or Path(os.environ["LOCALAPPDATA"]) / "Upgrade")
else:
    DATA = Path(os.environ.get("UPGRADE_DATA") or Path.home() / ".local/share/upgrade-desktop")
LOGS = DATA / "logs"

PG_PORT = 54329
BACKEND_PORT = 8000
FRONTEND_PORT = 3000
APP_URL = f"http://localhost:{FRONTEND_PORT}"
BUNDLED_MODEL = os.environ.get("UPGRADE_MODEL", "qwen2.5:1.5b")
# Small local embedding model, so the Knowledge Base works without an API key.
EMBEDDING_MODEL = os.environ.get("UPGRADE_EMBEDDING_MODEL", "nomic-embed-text")
DB_USER = "fagoon"
DB_NAME = "fagoon"

# Child processes never get a console window on Windows.
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


class StartupError(Exception):
    """Something the user has to fix; the message is shown to them as is."""


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    try:
        with open(LOGS / "launcher.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line, flush=True)
        except Exception:
            pass


def companion_command(folder: Path, choice: str = "") -> list[str] | None:
    """How to start the Live companion found in `folder`, or None when there is none.

    The native program (desktop/native, built as upgrade.exe) is used when it
    is there; the Python one (desktop/companion) is the fallback. Setting
    UPGRADE_COMPANION to "python" or "native" picks one, "off" starts neither.
    """
    choice = choice.strip().lower()
    native = folder / "upgrade.exe"
    python = (folder / "upgrade_companion").is_dir()
    if choice == "off":
        return None
    if native.is_file() and choice != "python":
        return [str(native), "companion"]
    if python and choice != "native":
        return [python_exe(), "-m", "upgrade_companion"]
    return None


def python_exe() -> str:
    # Children use the console interpreter (hidden by CREATE_NO_WINDOW), so
    # their output can be captured in the log files.
    p = ROOT / "python" / (("python" + EXE) if IS_WINDOWS else "bin/python3")
    return str(p) if p.exists() else sys.executable


def pg_bin(name: str) -> str:
    import pgserver  # bundled wheel: Postgres 16 + pgvector

    return str(Path(pgserver.__file__).parent / "pginstall" / "bin" / (name + EXE))


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def port_owner(port: int) -> str:
    """Name of the program listening on a port, for error messages."""
    try:
        import psutil

        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
                return f"{psutil.Process(c.pid).name()} (process {c.pid})"
    except Exception:
        pass
    return "another program"


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        with _direct.open(url, timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:
        return False


def wait_for(check, what: str, seconds: int, proc: subprocess.Popen | None = None, logfile: Path | None = None) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            log(f"{what} is ready")
            return
        if proc is not None and proc.poll() is not None:
            break
        time.sleep(0.25)
    hint = f" See {logfile}." if logfile else ""
    raise StartupError(f"{what} did not start.{hint}")


def message_box(title: str, text: str) -> None:
    log(f"{title}: {text}")
    if IS_WINDOWS:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR


# --------------------------------------------------------------------------- #
# Windows job object: if the launcher dies, Windows kills its children too.
# --------------------------------------------------------------------------- #
_job = None


def _make_job():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    job = k32.CreateJobObjectW(None, None)

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class EXTENDED(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    return job


def _add_to_job(proc: subprocess.Popen) -> None:
    global _job
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        if _job is None:
            _job = _make_job()
        ctypes.windll.kernel32.AssignProcessToJobObject(_job, int(proc._handle))
    except Exception as e:  # best effort only
        log(f"job object: {e}")


# --------------------------------------------------------------------------- #
# The services
# --------------------------------------------------------------------------- #
class Launcher:
    def __init__(self) -> None:
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.pgdata = DATA / "pgdata"
        self.status = "Starting…"
        self.ready = threading.Event()
        self.failed: str | None = None
        self._stopping = False
        # The Live companion (voice and computer control) signs in to the
        # backend with this; it changes on every start.
        self.live_secret = secrets.token_urlsafe(32)

    # -- process plumbing ---------------------------------------------------
    def env(self) -> dict:
        cfg = self.config()
        env = os.environ.copy()
        env.update({
            "DATA_DIR": str(DATA),
            "LITE_MODE": "true",
            "WEB_CONCURRENCY": "1",
            "DATABASE_URL": cfg["DATABASE_URL"],
            # The bundled models run inside the backend (src/llms/local_engine.py);
            # model configs keep the "ollama" provider type.
            "LOCAL_MODELS_DIR": str(ROOT / "models"),
            "FALLBACK_MODEL_PROVIDER": "ollama",
            "FALLBACK_MODEL_NAME": BUNDLED_MODEL,
            "OLLAMA_EMBEDDING_MODEL": EMBEDDING_MODEL,
            "LIVE_COMPANION_SECRET": self.live_secret,
            # Where a paired phone connects, on the local network. The port opens
            # only once a phone is being paired (src/services/live/pairing.py).
            # UPGRADE_PHONE_PORT=0 turns pairing off.
            "LIVE_PHONE_PORT": os.environ.get("UPGRADE_PHONE_PORT", "8443"),
            # Local services must never go through a system or corporate proxy.
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONPATH": str(ROOT / "app"),
        })
        return env

    def spawn(self, name: str, args: list[str], cwd: Path, env: dict | None = None) -> subprocess.Popen:
        logfile = LOGS / f"{name}.log"
        fh = open(logfile, "ab")
        log(f"starting {name}: {' '.join(args)}")
        proc = subprocess.Popen(
            args, cwd=str(cwd), env=env or self.env(), stdout=fh, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
        )
        _add_to_job(proc)
        self.procs.append((name, proc))
        return proc

    def run(self, name: str, args: list[str], cwd: Path, env: dict | None = None, timeout: int = 600) -> None:
        logfile = LOGS / f"{name}.log"
        log(f"running {name}: {' '.join(args)}")
        with open(logfile, "ab") as fh:
            r = subprocess.run(
                args, cwd=str(cwd), env=env or self.env(), stdout=fh, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW, timeout=timeout,
            )
        if r.returncode != 0:
            raise StartupError(f"{name} failed (exit code {r.returncode}). See {logfile}.")

    # -- config -------------------------------------------------------------
    def config(self) -> dict:
        """<DATA>/config.json, created on first run with fresh secrets.

        The backend reads the same file (see src/core/bootstrap.py)."""
        path = DATA / "config.json"
        cfg: dict = {}
        if path.exists():
            try:
                cfg = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                cfg = {}
        changed = False
        if not cfg.get("desktop_db_password"):
            cfg["desktop_db_password"] = secrets.token_urlsafe(24)
            changed = True
        url = (f"postgresql+asyncpg://{DB_USER}:{cfg['desktop_db_password']}"
               f"@127.0.0.1:{PG_PORT}/{DB_NAME}")
        if cfg.get("DATABASE_URL") != url:
            cfg["DATABASE_URL"] = url
            changed = True
        if not cfg.get("jwt_secret"):
            cfg["jwt_secret"] = secrets.token_urlsafe(48)
            changed = True
        if not cfg.get("encryption_key"):
            from cryptography.fernet import Fernet

            cfg["encryption_key"] = Fernet.generate_key().decode()
            changed = True
        if changed:
            path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return cfg

    # -- steps --------------------------------------------------------------
    def stop_leftovers(self) -> None:
        """Stop processes an earlier Upgrade run left behind (it crashed, or was
        killed): anything running from the install folder except this launcher.
        Only one launcher runs at a time (see single_instance), so they're stale."""
        if (self.pgdata / "postmaster.pid").exists():
            subprocess.run([pg_bin("pg_ctl"), "-D", str(self.pgdata), "-m", "fast", "-w", "stop"],
                           creationflags=_NO_WINDOW, capture_output=True)
        try:
            import psutil
        except ImportError:
            return
        me = psutil.Process()
        keep = {me.pid, *(p.pid for p in me.parents())}
        root = str(ROOT.resolve()).lower()
        stale = []
        for proc in psutil.process_iter(["pid", "exe", "name"]):
            try:
                exe = (proc.info["exe"] or "").lower()
                if proc.info["pid"] not in keep and exe.startswith(root):
                    stale.append(proc)
            except (psutil.Error, OSError):
                continue
        for proc in stale:
            log(f"stopping leftover process from an earlier run: {proc.info['name']} (pid {proc.pid})")
            try:
                proc.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(stale, timeout=10)

    def check_ports(self) -> None:
        busy = [p for p in (FRONTEND_PORT, BACKEND_PORT) if port_in_use(p)]
        if busy:
            raise StartupError(
                "Upgrade needs ports 3000 and 8000, but "
                + "; ".join(f"port {p} is used by {port_owner(p)}" for p in busy)
                + ". Close that program (for example a running `fagoon up`, or another web "
                "development server) and start Upgrade again."
            )

    def start_postgres(self) -> None:
        self.status = "Starting the database…"
        cfg = self.config()
        if not (self.pgdata / "PG_VERSION").exists():
            log("first run: creating the database cluster")
            if self.pgdata.exists():
                shutil.rmtree(self.pgdata)  # a half-finished earlier attempt
            pwfile = DATA / "pw.tmp"
            pwfile.write_text(cfg["desktop_db_password"], encoding="utf-8")
            try:
                self.run("initdb", [
                    pg_bin("initdb"), "-D", str(self.pgdata), "-U", DB_USER,
                    "--pwfile", str(pwfile), "--auth=scram-sha-256",
                    "--encoding=UTF8", "--locale=C",
                ], cwd=DATA)
            finally:
                pwfile.unlink(missing_ok=True)

        # A previous run that was killed can leave postgres running or a stale
        # pid file; pg_ctl copes with both.
        if port_in_use(PG_PORT):
            log("database already running from an earlier session; restarting it")
            subprocess.run([pg_bin("pg_ctl"), "-D", str(self.pgdata), "-m", "fast", "-w", "stop"],
                           creationflags=_NO_WINDOW, capture_output=True)
        self.run("postgres-start", [
            pg_bin("pg_ctl"), "-D", str(self.pgdata), "-l", str(LOGS / "postgres.log"), "-w", "-t", "60",
            "-o", f"-p {PG_PORT} -c listen_addresses=127.0.0.1", "start",
        ], cwd=DATA)
        self.pg_started = True

        # Create the database and the extensions the backend needs.
        import asyncio

        import asyncpg

        async def prepare():
            pw = cfg["desktop_db_password"]
            conn = await asyncpg.connect(host="127.0.0.1", port=PG_PORT, user=DB_USER, password=pw, database="postgres")
            try:
                if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", DB_NAME):
                    await conn.execute(f'CREATE DATABASE "{DB_NAME}"')
            finally:
                await conn.close()
            conn = await asyncpg.connect(host="127.0.0.1", port=PG_PORT, user=DB_USER, password=pw, database=DB_NAME)
            try:
                await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            finally:
                await conn.close()

        asyncio.run(prepare())
        log("database is ready")

    def migrate(self) -> None:
        self.status = "Preparing the database…"
        app = ROOT / "app"
        self.run("migrations", [python_exe(), "-m", "alembic", "upgrade", "heads"], cwd=app)
        self.run("seed-user", [python_exe(), "scripts/auto_setup_user.py"], cwd=app)

    def start_backend(self) -> None:
        self.status = "Starting the backend…"
        proc = self.spawn("backend", [
            python_exe(), "-m", "uvicorn", "src.launch_server:app",
            "--host", "127.0.0.1", "--port", str(BACKEND_PORT), "--workers", "1",
        ], cwd=ROOT / "app")
        self.backend_proc = proc

    def wait_for_backend(self) -> None:
        wait_for(lambda: http_ok(f"http://127.0.0.1:{BACKEND_PORT}/docs"), "The backend", 300,
                 self.backend_proc, LOGS / "backend.log")

    def start_companion(self) -> None:
        """Live: the part that sees and controls this computer and listens for
        the talk keys (desktop/companion). Windows only. It keeps trying to
        reach the backend by itself, and Upgrade works without it."""
        folder = ROOT / "companion"
        command = companion_command(folder, os.environ.get("UPGRADE_COMPANION", ""))
        if not IS_WINDOWS or command is None:
            return
        env = self.env()
        env.pop("LIVE_COMPANION_SECRET", None)
        env.update({
            "UPGRADE_LIVE_SECRET": self.live_secret,
            "UPGRADE_LIVE_SERVER": f"ws://127.0.0.1:{BACKEND_PORT}/api/v1/live/session",
        })
        try:
            self.spawn("companion", command, cwd=folder, env=env)
        except OSError as e:
            log(f"Live companion not started: {e}")

    def register_bundled_model(self) -> None:
        """Make sure the bundled models are listed under Manage Models for the
        default admin, so chat works without any API key.

        The backend adds the built-in models to an account's models when the
        account first lists them (and never re-adds one the user deleted); this
        does that for the admin right away and logs the result."""
        api = f"http://127.0.0.1:{BACKEND_PORT}/api/v1"
        # Talk to our own backend directly, never through a system proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def call(method: str, url: str, body: dict | None = None, token: str | None = None):
            req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None)
            req.add_header("Content-Type", "application/json")
            if token:
                req.add_header("Authorization", f"Bearer {token}")
            with opener.open(req, timeout=30) as r:
                return json.loads(r.read() or b"null")

        try:
            names = list(json.loads((ROOT / "models" / "models.json").read_text(encoding="utf-8")))
            log(f"bundled models: {names}")
            if BUNDLED_MODEL not in names:
                log(f"WARNING: the bundled model {BUNDLED_MODEL} is not in {ROOT / 'models'}")
        except Exception as e:
            log(f"could not read {ROOT / 'models' / 'models.json'}: {e}")

        try:
            login = call("POST", f"{api}/auth/login",
                         {"email": "admin@fagoon.ai", "password": "adminpassword123"})
        except Exception as e:
            # Most likely the admin password was changed: the admin gets the models
            # when they open the app.
            log(f"not checking the bundled models' registration (admin login: {e})")
            return
        token = (login or {}).get("token")
        if not token:
            log(f"not checking the bundled models' registration (admin login answered {login})")
            return
        try:
            existing = call("GET", f"{api}/llm-models", token=token) or []
            local = [m.get("model_id") for m in existing if m.get("provider") == "ollama"]
            log(f"local models listed for the admin: {local}")
        except Exception as e:
            log(f"could not check the bundled models' registration: {e}")

    def start_frontend(self) -> None:
        env = self.env()
        env.update({"PORT": str(FRONTEND_PORT), "HOSTNAME": "127.0.0.1", "NODE_ENV": "production"})
        node = ROOT / "node" / (("node" + EXE) if IS_WINDOWS else "bin/node")
        self.frontend_proc = self.spawn("frontend", [str(node), "server.js"], cwd=ROOT / "frontend", env=env)

    def wait_for_frontend(self) -> None:
        self.status = "Starting the web interface…"
        wait_for(lambda: http_ok(f"http://127.0.0.1:{FRONTEND_PORT}/"), "The web interface", 120,
                 self.frontend_proc, LOGS / "frontend.log")

    def start_all(self) -> None:
        try:
            self.stop_leftovers()
            self.check_ports()
            self.start_postgres()
            self.migrate()
            # The backend and the web interface start side by side: the web
            # interface is up by the time the backend has loaded the models.
            self.start_backend()
            self.start_frontend()
            self.wait_for_backend()
            self.start_companion()
            self.register_bundled_model()
            self.wait_for_frontend()
            self.status = "Running"
            log(f"Upgrade is running at {APP_URL}")
            webbrowser.open(APP_URL)
        except StartupError as e:
            self.failed = str(e)
        except Exception as e:
            log(traceback.format_exc())
            self.failed = f"Unexpected error: {e}. See {LOGS / 'launcher.log'}."
        finally:
            self.ready.set()

    def stop_all(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        log("stopping")
        for name, proc in reversed(self.procs):
            if proc.poll() is None:
                proc.terminate()
        for name, proc in reversed(self.procs):
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if getattr(self, "pg_started", False):
            subprocess.run([pg_bin("pg_ctl"), "-D", str(self.pgdata), "-m", "fast", "-w", "stop"],
                           creationflags=_NO_WINDOW, capture_output=True)
        log("stopped")


def _stop_signal(signum, frame) -> None:
    raise KeyboardInterrupt  # unwinds main() into launcher.stop_all()


# --------------------------------------------------------------------------- #
# Tray icon
# --------------------------------------------------------------------------- #
def run_tray(launcher: Launcher) -> None:
    import pystray
    from PIL import Image

    icon_path = ROOT / "launcher" / "upgrade.png"
    image = Image.open(icon_path) if icon_path.exists() else Image.new("RGB", (64, 64), (91, 33, 182))

    def on_open(icon, item):
        webbrowser.open(APP_URL)

    def on_logs(icon, item):
        if IS_WINDOWS:
            os.startfile(str(LOGS))  # type: ignore[attr-defined]

    def on_connect_claude(icon, item):
        threading.Thread(target=lambda: info_box("Connect Upgrade to Claude", connect_claude_desktop()),
                         daemon=True).start()

    def on_quit(icon, item):
        icon.title = "Upgrade: stopping…"
        launcher.stop_all()
        icon.stop()

    icon = pystray.Icon("Upgrade", image, "Upgrade: starting…", menu=pystray.Menu(
        pystray.MenuItem("Open Upgrade", on_open, default=True),
        pystray.MenuItem("Open Live (voice and computer control)", lambda icon, item: webbrowser.open(APP_URL + "/live")),
        pystray.MenuItem("Connect to Claude Desktop", on_connect_claude),
        pystray.MenuItem("Show logs", on_logs),
        pystray.MenuItem("Quit Upgrade", on_quit),
    ))

    def watch(icon):
        icon.visible = True
        try:
            icon.notify("Upgrade is starting. Your browser opens when it's ready "
                        "(the first start takes a minute or two).", "Upgrade")
        except Exception:
            pass
        while not launcher.ready.wait(1):
            icon.title = f"Upgrade: {launcher.status}"[:127]
        if launcher.failed:
            icon.title = "Upgrade: failed to start"
            message_box("Upgrade could not start", launcher.failed)
            launcher.stop_all()
            icon.stop()
        else:
            icon.title = f"Upgrade is running: {APP_URL}"

    icon.run(setup=watch)


# --------------------------------------------------------------------------- #
# MCP connector: lets Claude Desktop / Claude Code on this PC use Upgrade
# --------------------------------------------------------------------------- #
def mcp_server_entry() -> dict:
    """How an MCP client starts Upgrade's connector (app/upgrade_mcp, stdio)."""
    return {
        "command": python_exe(),
        "args": ["-m", "upgrade_mcp"],
        # PYTHONPATH is for non-Windows builds; the embeddable Python's ._pth
        # already has ..\app on its path.
        "env": {"UPGRADE_URL": f"http://127.0.0.1:{BACKEND_PORT}", "PYTHONPATH": str(ROOT / "app")},
    }


def claude_desktop_configs() -> list[Path]:
    """Claude Desktop's config file(s): the regular install and the Microsoft Store one."""
    if IS_WINDOWS:
        paths = [Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json"]
        packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
        if packages.is_dir():
            paths += [p / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
                      for p in packages.glob("Claude_*") if (p / "LocalCache" / "Roaming" / "Claude").is_dir()]
        return paths
    if sys.platform == "darwin":
        return [Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"]
    return [Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude" / "claude_desktop_config.json"]


def claude_code_command() -> str:
    e = mcp_server_entry()
    env = " ".join(f'-e {k}="{v}"' for k, v in e["env"].items())
    return f'claude mcp add upgrade --scope user {env} -- "{e["command"]}" -m upgrade_mcp'


def connect_claude_desktop() -> str:
    """Add (or update) the "upgrade" MCP server in Claude Desktop's config. Returns a message for the user."""
    entry = mcp_server_entry()
    done, problems = [], []
    for path in claude_desktop_configs():
        try:
            config = {}
            if path.exists() and path.read_text(encoding="utf-8").strip():
                config = json.loads(path.read_text(encoding="utf-8"))
                shutil.copy2(path, path.with_name(path.name + ".bak"))
            if not isinstance(config, dict):
                raise ValueError("it is not a JSON object")
            servers = config.setdefault("mcpServers", {})
            if not isinstance(servers, dict):
                raise ValueError('its "mcpServers" is not a JSON object')
            servers["upgrade"] = entry
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(config, indent=2), encoding="utf-8")
            os.replace(tmp, path)
            done.append(str(path))
        except (OSError, ValueError) as e:
            problems.append(f"{path}: {e}")
    for p in done:
        log(f"MCP: added Upgrade to {p}")
    for p in problems:
        log(f"MCP: could not update {p}")
    msg = ("Upgrade was added to Claude Desktop. Quit and reopen Claude Desktop, then ask Claude to use "
           "Upgrade (for example: \"Ask Upgrade's local model what the capital of France is\"). "
           "Upgrade must be running.\n\n" if done else "")
    if problems:
        msg += "Could not update Claude Desktop's settings:\n" + "\n".join(problems) + "\n\n"
    msg += "For Claude Code, run this once in a terminal:\n" + claude_code_command()
    return msg


_instance_lock = None


def single_instance() -> bool:
    """True if this is the only Upgrade launcher running for this user."""
    global _instance_lock
    if IS_WINDOWS:
        import ctypes

        _instance_lock = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FagoonUpgradeLauncher")
        return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    import fcntl

    _instance_lock = open(DATA / "launcher.lock", "w")
    try:
        fcntl.flock(_instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def info_box(title: str, text: str) -> None:
    log(f"{title}: {text}")
    if IS_WINDOWS:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)  # MB_ICONINFORMATION


def already_running() -> bool:
    """A second launch just opens the browser if Upgrade is already up."""
    return http_ok(f"http://127.0.0.1:{FRONTEND_PORT}/") and http_ok(f"http://127.0.0.1:{BACKEND_PORT}/docs")


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    log(f"Upgrade desktop launcher: root={ROOT} data={DATA}")

    if "--connect-claude" in sys.argv:
        info_box("Connect Upgrade to Claude", connect_claude_desktop())
        return 0

    if not single_instance():
        # Another launcher is starting or running Upgrade: wait for it, then just
        # open the browser instead of starting a second copy.
        log("Upgrade is already running; waiting for it to be ready")
        deadline = time.time() + 600
        while time.time() < deadline:
            if already_running():
                webbrowser.open(APP_URL)
                return 0
            time.sleep(2)
        info_box("Upgrade", "Upgrade is already starting. Look for its icon in the system tray; "
                 "it opens your browser when it's ready.")
        return 0

    # No early "already running" shortcut here: this is the only launcher, so
    # anything of ours still answering on 3000/8000 is a leftover (for example
    # from before an update) and stop_leftovers() replaces it. Anything else on
    # those ports gets a clear message from check_ports().

    launcher = Launcher()
    # Being stopped (SIGTERM, e.g. at logout on Linux) shuts everything down like Quit.
    signal.signal(signal.SIGTERM, _stop_signal)
    worker = threading.Thread(target=launcher.start_all, daemon=True)
    worker.start()

    headless = "--no-tray" in sys.argv or os.environ.get("UPGRADE_NO_TRAY")
    if headless:
        launcher.ready.wait()
        if launcher.failed:
            message_box("Upgrade could not start", launcher.failed)
            launcher.stop_all()
            return 1
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            launcher.stop_all()
        return 0

    try:
        run_tray(launcher)
    finally:
        launcher.stop_all()
    return 1 if launcher.failed else 0


if __name__ == "__main__":
    sys.exit(main())
