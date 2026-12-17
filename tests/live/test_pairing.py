"""Pairing a phone: the code, the device token, the certificate, and the port the phone uses."""

import asyncio
import hashlib
import socket
import ssl
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.services.live import hub as hub_module
from src.services.live import pairing

from .test_session import URL, USER, app, hello, token  # noqa: F401 - app is a fixture

PHONE = {"x-through-phone-port": "1"}
CLAIM = "/api/v1/live/pair/claim"


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("LIVE_PHONE_PORT", raising=False)
    monkeypatch.delenv("LIVE_PHONE_ADDRESSES", raising=False)
    for name, value in (("_codes", {}), ("_wrong", 0), ("_memory", {}), ("_door", None), ("_door_lock", None)):
        monkeypatch.setattr(pairing, name, value)
    return tmp_path


@pytest.fixture
def both(app):  # noqa: F811
    """One client for both doors: a request with the PHONE header arrives
    through the phone's port, any other at the app itself."""
    gate = pairing.PhoneGate(app, "/api/v1")

    async def doors(scope, receive, send):
        through_phone = any(k == b"x-through-phone-port" for k, _ in scope.get("headers") or [])
        await (gate if through_phone else app)(scope, receive, send)

    with TestClient(doors) as client:
        yield client


# --- the code and the token ---------------------------------------------------

def test_a_code_becomes_a_device_token_once(fresh):
    code = pairing.new_code("u1")
    assert len(code) == 6 and code.isdigit()

    device_token, device = pairing.claim(f"{code[:3]} {code[3:]}", "Sam's iPhone")

    assert pairing.find(device_token) == {"id": device["id"], "user": "u1", "name": "Sam's iPhone"}
    assert [d["name"] for d in pairing.devices("u1")] == ["Sam's iPhone"]
    assert pairing.devices("u2") == []
    with pytest.raises(pairing.PairingError):
        pairing.claim(code, "A second phone")
    # The file holds a hash of the token, never the token.
    assert device_token not in (fresh / "live_devices.json").read_text()


def test_a_token_nobody_gave_out_is_nobody(fresh):
    pairing.claim(pairing.new_code("u1"), "Phone")
    assert pairing.find("x" * 43) is None
    assert pairing.find("") is None
    assert pairing.find(None) is None
    assert pairing.find(12345) is None


def test_a_forgotten_phone_no_longer_gets_in():
    device_token, device = pairing.claim(pairing.new_code("u1"), "Phone")
    assert pairing.forget("u2", device["id"]) is False  # not theirs
    assert pairing.find(device_token) is not None
    assert pairing.forget("u1", device["id"]) is True
    assert pairing.find(device_token) is None
    assert pairing.devices("u1") == []


def test_wrong_codes_cancel_the_pending_one():
    code = pairing.new_code("u1")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(pairing.MAX_WRONG - 1):
        with pytest.raises(pairing.PairingError, match="not right"):
            pairing.claim(wrong, "Phone")
    with pytest.raises(pairing.PairingError, match="Too many"):
        pairing.claim(wrong, "Phone")
    with pytest.raises(pairing.PairingError):
        pairing.claim(code, "Phone")  # the real code went with the rest


def test_a_code_runs_out(monkeypatch):
    monkeypatch.setattr(pairing, "CODE_TTL", -1.0)
    with pytest.raises(pairing.PairingError, match="run out"):
        pairing.claim(pairing.new_code("u1"), "Phone")


def test_a_new_code_replaces_the_users_old_one():
    old = pairing.new_code("u1")
    other = pairing.new_code("u2")
    new = pairing.new_code("u1")
    assert pairing.claim(other, "Phone")[1]["user"] == "u2"
    if old != new:
        with pytest.raises(pairing.PairingError):
            pairing.claim(old, "Phone")
    assert pairing.claim(pairing.new_code("u1"), "Phone")[1]["user"] == "u1"


def test_there_is_a_limit_to_the_phones_of_one_user(monkeypatch):
    monkeypatch.setattr(pairing, "MAX_DEVICES", 2)
    for _ in range(2):
        pairing.claim(pairing.new_code("u1"), "Phone")
    with pytest.raises(pairing.PairingError, match="already paired"):
        pairing.claim(pairing.new_code("u1"), "Phone")
    pairing.claim(pairing.new_code("u2"), "Phone")  # someone else still can


def test_a_phones_name_is_tidied():
    _, device = pairing.claim(pairing.new_code("u1"), "  Sam's\n\x00 iPhone " + "x" * 200)
    assert device["name"].startswith("Sam's iPhone x") and len(device["name"]) == pairing.NAME_MAX
    assert pairing.claim(pairing.new_code("u1"), None)[1]["name"] == "Phone"


def test_without_a_data_folder_pairings_last_for_the_run(monkeypatch):
    monkeypatch.delenv("DATA_DIR")
    device_token, device = pairing.claim(pairing.new_code("u1"), "Phone")
    assert pairing.find(device_token)["id"] == device["id"]
    assert pairing.forget("u1", device["id"]) is True
    assert pairing.find(device_token) is None


# --- the certificate and the link ---------------------------------------------

def test_the_certificate_is_made_once_and_its_fingerprint_is_its_sha256():
    cert_file, key_file, fingerprint = pairing.certificate()
    assert pairing.certificate() == (cert_file, key_file, fingerprint)
    der = ssl.PEM_cert_to_DER_cert(cert_file.read_text())
    assert fingerprint == hashlib.sha256(der).hexdigest()
    assert "PRIVATE KEY" in key_file.read_text()


def test_the_link_holds_the_addresses_the_code_and_the_fingerprint():
    made = pairing.link(["https://192.168.1.20:8443", "https://10.0.0.5:8443"], "481205", "ab" * 32)
    parts = urlparse(made)
    assert (parts.scheme, parts.netloc) == ("upgrade", "pair")
    assert parse_qs(parts.query) == {"a": ["https://192.168.1.20:8443", "https://10.0.0.5:8443"],
                                     "c": ["481205"], "f": ["ab" * 32]}


def test_addresses_are_this_computers_own_on_a_network(monkeypatch):
    assert all(pairing._usable(a) for a in pairing.lan_addresses())
    assert not pairing._usable("127.0.0.1") and not pairing._usable("169.254.3.4") and not pairing._usable("::1")
    assert pairing._usable("192.168.1.20") and pairing._usable("10.0.0.5")
    monkeypatch.setenv("LIVE_PHONE_ADDRESSES", "192.168.7.7, my-pc.lan")
    assert pairing.lan_addresses() == ["192.168.7.7", "my-pc.lan"]


# --- over the API -------------------------------------------------------------

def test_a_hosted_upgrade_has_no_pairing(both):
    assert both.post("/api/v1/live/pair", headers=USER).status_code == 404
    assert both.get("/api/v1/live/devices", headers=USER).status_code == 404


def test_a_code_is_claimed_on_the_phones_port_only(both):
    code = pairing.new_code(USER["x-test-user"])
    assert both.post(CLAIM, json={"code": code, "name": "Phone"}).status_code == 404  # the app's own door
    answer = both.post(CLAIM, json={"code": code, "name": "Sam's iPhone"}, headers=PHONE)
    assert answer.status_code == 200
    body = answer.json()
    assert pairing.find(body["device"])["id"] == body["id"]
    assert body["profile"]["assistant"] == "Upgrade"


def test_a_wrong_code_says_so_in_words(both):
    pairing.new_code(USER["x-test-user"])
    answer = both.post(CLAIM, json={"code": "12", "name": "Phone"}, headers=PHONE)
    assert answer.status_code == 403
    assert "not right" in answer.json()["detail"]


def test_the_phones_port_reaches_nothing_else(both):
    for method, path in (("GET", "/api/v1/live/status"), ("POST", "/api/v1/live/pair"), ("GET", CLAIM),
                         ("GET", "/api/v1/live/devices"), ("PUT", "/api/v1/live/profile"), ("GET", "/docs")):
        answer = both.request(method, path, headers={**USER, **PHONE})
        assert answer.status_code == 404, (method, path)
    with pytest.raises(WebSocketDisconnect), both.websocket_connect("/api/v1/ws", headers=PHONE):
        pass


def test_a_paired_phone_joins_as_a_viewer(both):
    device_token, _ = pairing.claim(pairing.new_code(USER["x-test-user"]), "Sam's iPhone")
    with both.websocket_connect(URL, headers=PHONE) as phone:
        ready = hello(phone, role="computer", device=device_token)  # a phone is a viewer whatever it says
        assert ready["type"] == "ready"
        assert ready["profile"]["assistant"] == "Upgrade"
        assert ready["computer"]["connected"] is False  # it did not become the computer
        [hub] = hub_module._hubs.values()
        assert [(c.role, c.user_id, c.name) for c in hub.clients] == [("viewer", USER["x-test-user"], "Sam's iPhone")]


def test_only_a_device_token_signs_in_on_the_phones_port(both):
    for credentials in ({"token": token()}, {"secret": "companion-secret", "role": "computer"}, {"device": "x" * 43}, {}):
        with both.websocket_connect(URL, headers=PHONE) as phone:
            with pytest.raises(WebSocketDisconnect) as closed:
                hello(phone, **credentials)
            assert closed.value.code == 4401, credentials


def test_a_device_token_also_works_at_the_apps_own_door(both):
    device_token, _ = pairing.claim(pairing.new_code(USER["x-test-user"]), "Phone")
    with both.websocket_connect(URL) as phone:
        assert hello(phone, device=device_token)["type"] == "ready"


def test_unpairing_lists_removes_and_ends_the_phones_session(both, monkeypatch):
    monkeypatch.setenv("LIVE_PHONE_PORT", "8443")
    device_token, device = pairing.claim(pairing.new_code(USER["x-test-user"]), "Sam's iPhone")
    listed = both.get("/api/v1/live/devices", headers=USER).json()
    assert [(d["id"], d["name"]) for d in listed] == [(device["id"], "Sam's iPhone")]
    assert set(listed[0]) == {"id", "name", "created", "seen"}

    with both.websocket_connect(URL, headers=PHONE) as phone:
        assert hello(phone, device=device_token)["type"] == "ready"
        assert both.delete(f"/api/v1/live/devices/{device['id']}", headers=USER).json() == {"ok": True}
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                phone.receive_json()
        assert closed.value.code == 4401

    assert both.get("/api/v1/live/devices", headers=USER).json() == []
    assert both.delete(f"/api/v1/live/devices/{device['id']}", headers=USER).status_code == 404
    with both.websocket_connect(URL, headers=PHONE) as phone, pytest.raises(WebSocketDisconnect):
        hello(phone, device=device_token)


def test_asking_for_a_code_opens_the_port_and_describes_it(both, monkeypatch):
    opened = []

    async def open_door(application, prefix):  # the real one is tested below
        opened.append(prefix)
        return 8443

    monkeypatch.setattr(pairing, "open_door", open_door)
    monkeypatch.setenv("LIVE_PHONE_ADDRESSES", "192.168.1.20,10.0.0.5")
    assert both.post("/api/v1/live/pair").status_code == 401  # signed in only

    answer = both.post("/api/v1/live/pair", headers=USER).json()

    assert opened == [pairing_prefix()]
    assert answer["addresses"] == ["https://192.168.1.20:8443", "https://10.0.0.5:8443"]
    assert answer["expires_in"] == 300 and len(answer["code"]) == 6
    assert answer["fingerprint"] == pairing.certificate()[2]
    assert answer["link"] == pairing.link(answer["addresses"], answer["code"], answer["fingerprint"])
    # The phone claims it.
    claimed = both.post(CLAIM, json={"code": answer["code"], "name": "Phone"}, headers=PHONE)
    assert claimed.status_code == 200


def pairing_prefix() -> str:
    from src.core.settings import system_setting
    return system_setting.API_V1_STR


# --- the real port ------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def ask(port: int, request: bytes) -> tuple[bytes, str]:
    """One request over TLS, trusting nothing: (the answer, the certificate's fingerprint)."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=context)
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        writer.write(request)
        await writer.drain()
        return await asyncio.wait_for(reader.read(), 5), hashlib.sha256(der).hexdigest()
    finally:
        writer.close()


async def test_the_port_speaks_tls_with_this_installs_certificate(monkeypatch):
    async def tiny(scope, receive, send):
        marked = b"through the phone's port" if scope.get(pairing.SCOPE_KEY) else b"unmarked"
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(marked)).encode())]})
        await send({"type": "http.response.body", "body": marked})

    port = free_port()
    monkeypatch.setenv("LIVE_PHONE_PORT", str(port))
    monkeypatch.setenv("LIVE_PHONE_HOST", "127.0.0.1")
    try:
        assert await pairing.open_door(tiny, "/api/v1") == port
        assert pairing.door_port() == port
        assert await pairing.open_door(tiny, "/api/v1") == port  # already open

        answer, fingerprint = await ask(port, b"POST /api/v1/live/pair/claim HTTP/1.1\r\nHost: pc\r\n"
                                              b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        assert fingerprint == pairing.certificate()[2]
        assert answer.startswith(b"HTTP/1.1 200") and answer.endswith(b"through the phone's port")

        answer, _ = await ask(port, b"GET /api/v1/users HTTP/1.1\r\nHost: pc\r\nConnection: close\r\n\r\n")
        assert answer.startswith(b"HTTP/1.1 404")
    finally:
        await pairing.close_door()
    assert pairing.door_port() is None
    with pytest.raises(OSError):
        await ask(port, b"")


async def test_a_taken_port_moves_to_the_next(monkeypatch):
    async def tiny(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    with socket.socket() as squatter:
        squatter.bind(("127.0.0.1", 0))
        squatter.listen()
        taken = squatter.getsockname()[1]
        monkeypatch.setenv("LIVE_PHONE_PORT", str(taken))
        monkeypatch.setenv("LIVE_PHONE_HOST", "127.0.0.1")
        try:
            opened = await pairing.open_door(tiny, "/api/v1")
            assert taken < opened < taken + pairing.PORTS_TO_TRY
        finally:
            await pairing.close_door()


async def test_no_port_is_configured_no_door():
    with pytest.raises(pairing.PairingError) as refused:
        await pairing.open_door(None, "/api/v1")
    assert refused.value.status == 404
    await pairing.open_door_if_paired(None, "/api/v1")  # nothing to do, and no error
