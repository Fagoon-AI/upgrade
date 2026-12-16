"""Start the companion:  python -m upgrade_companion [--server ws://...] [doctor]"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

DEFAULT_SERVER = "ws://127.0.0.1:8000/api/v1/live/session"


def main(argv: list[str] | None = None) -> int:
    from .hotkey import DEFAULT_TALK_KEYS

    parser = argparse.ArgumentParser(
        prog="upgrade_companion",
        description="Lets Upgrade's Live agent see and control this Windows computer.")
    parser.add_argument("command", nargs="?", choices=["run", "doctor"], default="run",
                        help="run (default) or doctor: check that everything works on this computer")
    parser.add_argument("--server", default=os.environ.get("UPGRADE_LIVE_SERVER", DEFAULT_SERVER))
    parser.add_argument("--token", default=os.environ.get("UPGRADE_LIVE_TOKEN"),
                        help="a login token, when not started by the desktop app (which sets UPGRADE_LIVE_SECRET)")
    parser.add_argument("--talk-keys", default=os.environ.get("UPGRADE_TALK_KEYS", DEFAULT_TALK_KEYS),
                        help=f"keys to hold while speaking (default {DEFAULT_TALK_KEYS})")
    parser.add_argument("--no-voice", action="store_true", help="no microphone, speaker or talk keys")
    parser.add_argument("--fake", action="store_true", help="a pretend computer, for trying the connection")
    parser.add_argument("--log-level", default=os.environ.get("UPGRADE_COMPANION_LOG", "INFO"))
    args = parser.parse_args(argv)

    logging.basicConfig(level=args.log_level.upper(), stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("companion")
    secret = os.environ.get("UPGRADE_LIVE_SECRET")

    if args.command == "doctor":
        from .doctor import run as doctor

        return doctor(args.server if (secret or args.token) else None, secret, args.token)

    if not secret and not args.token:
        print("No credentials: set UPGRADE_LIVE_SECRET (the desktop app does) or pass --token.", file=sys.stderr)
        return 2

    from .client import Companion

    if args.fake:
        from .desktop import FakeDesktop

        desktop = FakeDesktop()
    elif sys.platform != "win32":
        print("The companion controls Windows only (use --fake to try the connection).", file=sys.stderr)
        return 2
    else:
        from .windows import WindowsDesktop

        desktop = WindowsDesktop()

    microphone = speaker = confirm = hook = None
    if not args.fake and not args.no_voice:
        from .audio import Microphone, Speaker

        microphone, speaker = Microphone(), Speaker()
    if not args.fake:
        from .confirm import ConfirmBox

        confirm = ConfirmBox()

    companion = Companion(args.server, desktop, secret=secret, token=args.token,
                          microphone=microphone, speaker=speaker, confirm=confirm)

    if not args.fake:
        from .hotkey import KeyboardHook

        try:
            hook = KeyboardHook(companion.hotkey_event, args.talk_keys)
            if hook.start():
                log.info("hold %s to talk; press Esc twice to stop", args.talk_keys)
            else:
                log.warning("talk keys unavailable: %s", hook.error)
        except Exception as e:  # noqa: BLE001 - the companion still works from the web app
            log.warning("talk keys unavailable: %s", e)
            hook = None

    try:
        asyncio.run(companion.run())
    except KeyboardInterrupt:
        pass
    finally:
        companion.close()
        if hook is not None:
            hook.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
