import asyncio
import base64
import os
import plistlib
import stat
import subprocess
from pathlib import Path

import pytest

from ytwatch import relay
from ytwatch.youtube import WatchError


def _auth_header(password: str, user: str = "ytwatch") -> str:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Proxy-Authorization: Basic {token}\r\n"


async def _send_raw(host: str, port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(request)
        await writer.drain()
        return await asyncio.wait_for(reader.read(4096), timeout=2.0)
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.parametrize(
    "host",
    [
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "youtu.be",
        "googlevideo.com",
        "r1---sn-abc.googlevideo.com",
        "ytimg.com",
        "i.ytimg.com",
        "ggpht.com",
        "yt3.ggpht.com",
        "youtubei.googleapis.com",
        "YOUTUBE.COM.",
    ],
)
def test_allowed_hosts(host):
    assert relay.is_allowed_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "evil-youtube.com",
        "youtube.com.evil.com",
        "notyoutube.com",
        "example.com",
        ".youtube.com",
        "127.0.0.1",
        "",
        "youtube.com:443",
        "user@youtube.com",
    ],
)
def test_disallowed_hosts(host):
    assert not relay.is_allowed_host(host)


@pytest.mark.parametrize("bad_host", ["0.0.0.0", "::", "[::]", "::0", "0:0:0:0:0:0:0:0", "", "   ",
                                      "0", "0x0", "::ffff:0.0.0.0", "8.8.8.8", "2606:4700::1111"])
def test_refuses_public_or_empty_bind(bad_host):
    with pytest.raises(WatchError):
        relay.validate_bind_host(bad_host)


def test_tailscale_default_and_missing(monkeypatch):
    monkeypatch.setattr(relay.shutil, "which", lambda name: "/usr/bin/tailscale")
    monkeypatch.setattr(
        relay.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout="100.64.0.12\n", stderr=""),
    )
    assert relay.resolve_host(None) == "100.64.0.12"

    monkeypatch.setattr(relay.shutil, "which", lambda name: None)
    with pytest.raises(WatchError):
        relay.resolve_host(None)


def test_password_file_permissions_and_reuse(tmp_path, monkeypatch):
    pw_file = tmp_path / "cfg" / "relay-password"
    monkeypatch.setenv("YTWATCH_RELAY_PASSWORD_FILE", str(pw_file))

    first = relay.load_or_create_password()
    assert len(first) >= 24
    assert pw_file.exists()
    if os.name != "nt":  # on Windows the home folder itself is private to the user
        assert stat.S_IMODE(pw_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(pw_file.parent.stat().st_mode) == 0o700

    second = relay.load_or_create_password()
    assert second == first


def test_relay_auth_and_filtering():
    async def scenario():
        server = relay.RelayServer("127.0.0.1", 0, password="secret-password")
        await server.start()
        try:
            port = server.bound_port

            # No password -> 407
            resp = await _send_raw("127.0.0.1", port, b"CONNECT youtube.com:443 HTTP/1.1\r\nHost: youtube.com:443\r\n\r\n")
            assert resp.startswith(b"HTTP/1.1 407 ")
            assert b'Proxy-Authenticate: Basic realm="ytwatch"' in resp

            # Wrong password -> 407
            resp = await _send_raw(
                "127.0.0.1",
                port,
                b"CONNECT youtube.com:443 HTTP/1.1\r\n"
                + _auth_header("wrong-password").encode("ascii")
                + b"\r\n",
            )
            assert resp.startswith(b"HTTP/1.1 407 ")

            # Plain GET -> 403
            resp = await _send_raw(
                "127.0.0.1",
                port,
                b"GET http://youtube.com/ HTTP/1.1\r\n"
                + _auth_header("secret-password").encode("ascii")
                + b"\r\n",
            )
            assert resp.startswith(b"HTTP/1.1 403 ")

            # Other port -> 403
            resp = await _send_raw(
                "127.0.0.1",
                port,
                b"CONNECT youtube.com:80 HTTP/1.1\r\n"
                + _auth_header("secret-password").encode("ascii")
                + b"\r\n",
            )
            assert resp.startswith(b"HTTP/1.1 403 ")

            # Other host -> 403
            resp = await _send_raw(
                "127.0.0.1",
                port,
                b"CONNECT example.com:443 HTTP/1.1\r\n"
                + _auth_header("secret-password").encode("ascii")
                + b"\r\n",
            )
            assert resp.startswith(b"HTTP/1.1 403 ")

            # Lookalike host -> 403
            resp = await _send_raw(
                "127.0.0.1",
                port,
                b"CONNECT evil-youtube.com:443 HTTP/1.1\r\n"
                + _auth_header("secret-password").encode("ascii")
                + b"\r\n",
            )
            assert resp.startswith(b"HTTP/1.1 403 ")
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_real_transfer_through_relay(monkeypatch):
    async def scenario():
        async def handle_echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                while data := await reader.read(4096):
                    writer.write(b"ECHO:" + data)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        echo_server = await asyncio.start_server(handle_echo, "127.0.0.1", 0)
        echo_port = echo_server.sockets[0].getsockname()[1]

        real_open = asyncio.open_connection

        async def redirected_open(host: str, port: int, *args, **kwargs):
            if host == "www.youtube.com" and port == echo_port:
                return await real_open("127.0.0.1", echo_port, *args, **kwargs)
            return await real_open(host, port, *args, **kwargs)

        monkeypatch.setattr(asyncio, "open_connection", redirected_open)

        proxy = relay.RelayServer(
            "127.0.0.1",
            0,
            password="tunnel-password",
            allowed_ports=(443, echo_port),
        )
        await proxy.start()
        try:
            reader, writer = await real_open("127.0.0.1", proxy.bound_port)
            try:
                req = (
                    f"CONNECT www.youtube.com:{echo_port} HTTP/1.1\r\n"
                    f"Host: www.youtube.com:{echo_port}\r\n"
                    + _auth_header("tunnel-password")
                    + "\r\n"
                ).encode("ascii")
                writer.write(req)
                await writer.drain()

                status_line = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=2.0)
                assert status_line.startswith(b"HTTP/1.1 200 ")

                writer.write(b"hello relay")
                await writer.drain()
                reply = await asyncio.wait_for(reader.readexactly(len(b"ECHO:hello relay")), timeout=2.0)
                assert reply == b"ECHO:hello relay"
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            await proxy.stop()
            echo_server.close()
            await echo_server.wait_closed()

    asyncio.run(scenario())


def test_header_size_limit():
    async def scenario():
        server = relay.RelayServer("127.0.0.1", 0, password="pw", max_header_bytes=256)
        await server.start()
        try:
            oversized = b"CONNECT youtube.com:443 HTTP/1.1\r\nX-Pad: " + (b"a" * 300) + b"\r\n\r\n"
            resp = await _send_raw("127.0.0.1", server.bound_port, oversized)
            assert resp.startswith(b"HTTP/1.1 431 ")
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_install_uninstall_linux_and_macos(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(relay.subprocess, "run", fake_run)

    unit = relay.install_service("100.64.0.5", 8899, platform="linux", home=tmp_path)
    assert unit == tmp_path / ".config" / "systemd" / "user" / "ytwatch-relay.service"
    assert unit.exists()
    content = unit.read_text(encoding="utf-8")
    assert "--host 100.64.0.5 --port 8899" in content
    assert ["systemctl", "--user", "enable", "--now", "ytwatch-relay.service"] in calls

    removed = relay.uninstall_service(platform="linux", home=tmp_path)
    assert removed == unit
    assert not unit.exists()

    calls.clear()
    plist = relay.install_service("100.64.0.5", 8899, platform="darwin", home=tmp_path)
    assert plist == tmp_path / "Library" / "LaunchAgents" / "com.ytwatch.relay.plist"
    assert plist.exists()
    parsed = plistlib.loads(plist.read_bytes())
    assert parsed["Label"] == "com.ytwatch.relay"
    assert "--host" in parsed["ProgramArguments"]
    assert ["launchctl", "load", str(plist)] in calls

    removed_mac = relay.uninstall_service(platform="darwin", home=tmp_path)
    assert removed_mac == plist
    assert not plist.exists()


def test_run_relay_install_formats_ipv6_proxy_url(tmp_path, monkeypatch):
    monkeypatch.setattr(relay, "install_service", lambda host, port: tmp_path / "ytwatch-relay.service")
    monkeypatch.setattr(relay, "load_or_create_password", lambda: "test-pw-123")

    out_v6 = relay.run_relay(host="::1", port=8899, install=True)
    assert out_v6 is not None
    assert "YTWATCH_PROXY=http://ytwatch:test-pw-123@[::1]:8899" in out_v6

    out_v4 = relay.run_relay(host="100.64.0.5", port=8899, install=True)
    assert out_v4 is not None
    assert "YTWATCH_PROXY=http://ytwatch:test-pw-123@100.64.0.5:8899" in out_v4



def test_login_service_fallback_command_really_starts_the_cli(monkeypatch):
    monkeypatch.setattr(relay.shutil, "which", lambda name: None)
    argv = relay._command_argv("127.0.0.1", 8899)
    done = subprocess.run([*argv[:argv.index("relay") + 1], "--help"], capture_output=True, text=True)
    assert "--install" in done.stdout
