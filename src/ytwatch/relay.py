"""Local HTTP CONNECT relay for YouTube traffic."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import ipaddress
import logging
import os
import plistlib
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from .youtube import WatchError

ALLOWED_HOSTS = frozenset({
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "ytimg.com",
    "ggpht.com",
    "youtubei.googleapis.com",
})

DEFAULT_PORT = 8899
MAX_CONNECTIONS = 64
HEADER_TIMEOUT = 10.0
MAX_HEADER_BYTES = 16 * 1024
IDLE_TIMEOUT = 300.0

_LAUNCHD_LABEL = "com.ytwatch.relay"
_SYSTEMD_UNIT = "ytwatch-relay.service"

log = logging.getLogger("ytwatch.relay")


def is_allowed_host(host: str) -> bool:
    """Return True if host is an allowed YouTube domain or a true subdomain of one."""
    host = host.strip().lower().rstrip(".")
    if not host or host.startswith(".") or any(c in host for c in (" ", "\t", "@", "/", ":", "\\")):
        return False
    return any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS)


def validate_bind_host(host: str) -> str:
    """Return the private IP address to listen on, refusing public and all-interface addresses."""
    cleaned = host.strip()
    if not cleaned:
        raise WatchError("Bind address cannot be empty. Pass --host with a Tailscale or local IP address.")
    bare = cleaned[1:-1] if cleaned.startswith("[") and cleaned.endswith("]") else cleaned
    try:
        # Resolve as the system would: "0" and "0x0" also mean every interface.
        found = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(bare, None, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError, ValueError):
        raise WatchError(f"Cannot use {cleaned} as an address. Pass --host with a Tailscale or local IP address.") from None
    for ip in found:
        real = getattr(ip, "ipv4_mapped", None) or ip
        if real.is_unspecified or real.is_multicast or real.is_global:
            raise WatchError(
                f"Refusing to bind to {cleaned}: the relay must never be reachable from the public internet. "
                "Pass --host with a Tailscale or local IP address."
            )
    return str(found[0])


def tailscale_ip() -> str | None:
    """Return the local Tailscale IPv4 address if Tailscale is running, else None."""
    exe = shutil.which("tailscale")
    if not exe:
        return None
    try:
        res = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        try:
            ip = ipaddress.ip_address(candidate)
            if ip.version == 4 and not ip.is_unspecified:
                return candidate
        except ValueError:
            continue
    return None


def resolve_host(host: str | None) -> str:
    """Return a validated bind host from --host or Tailscale."""
    if host is not None:
        return validate_bind_host(host)
    ts = tailscale_ip()
    if ts:
        return validate_bind_host(ts)
    raise WatchError(
        "No --host given and Tailscale is not running. "
        "Pass --host with your Tailscale or local IP address (never 0.0.0.0 or ::)."
    )


def password_file_path() -> Path:
    """Return the path to the relay password file."""
    override = os.environ.get("YTWATCH_RELAY_PASSWORD_FILE")
    if override:
        return Path(override)
    return Path.home() / ".config" / "ytwatch" / "relay-password"


def load_or_create_password(path: Path | None = None) -> str:
    """Load the relay password or generate a new user-only one on first run."""
    target = path or password_file_path()
    if target.exists():
        existing = target.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    target.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target.parent, 0o700)
    pw = secrets.token_urlsafe(24)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(pw + "\n")
    os.chmod(target, 0o600)
    return pw


def _check_auth(header_value: str, expected_password: str) -> bool:
    if not header_value:
        return False
    scheme, _, token = header_value.strip().partition(" ")
    if scheme.lower() != "basic" or not token:
        return False
    try:
        decoded = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    if ":" not in decoded:
        return False
    _, _, given_password = decoded.partition(":")
    return hmac.compare_digest(given_password.encode("utf-8"), expected_password.encode("utf-8"))


async def _send_response(writer: asyncio.StreamWriter, status: str, extra_headers: str = "") -> None:
    payload = f"HTTP/1.1 {status}\r\n{extra_headers}Content-Length: 0\r\nConnection: close\r\n\r\n"
    writer.write(payload.encode("latin-1"))
    await writer.drain()


class RelayServer:
    """Asyncio HTTP CONNECT proxy restricted to YouTube domains."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        password: str | None = None,
        *,
        allowed_ports: frozenset[int] | set[int] | tuple[int, ...] = (443,),
        max_connections: int = MAX_CONNECTIONS,
        header_timeout: float = HEADER_TIMEOUT,
        max_header_bytes: int = MAX_HEADER_BYTES,
        idle_timeout: float = IDLE_TIMEOUT,
    ) -> None:
        self.host = validate_bind_host(host)
        self.port = port
        self.password = password if password is not None else load_or_create_password()
        self.allowed_ports = frozenset(allowed_ports)
        self.max_connections = max_connections
        self.header_timeout = header_timeout
        self.max_header_bytes = max_header_bytes
        self.idle_timeout = idle_timeout
        self._server: asyncio.AbstractServer | None = None
        self._active = 0

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.port
        return int(self._server.sockets[0].getsockname()[1])

    def proxy_url(self) -> str:
        host_repr = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://ytwatch:{self.password}@{host_repr}:{self.bound_port}"

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def _read_headers(self, reader: asyncio.StreamReader) -> tuple[bytes, bytes] | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.header_timeout
        buf = bytearray()
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError
            chunk = await asyncio.wait_for(reader.read(4096), timeout=remaining)
            if not chunk:
                return None
            buf.extend(chunk)
            sep_idx = buf.find(b"\r\n\r\n")
            sep_len = 4
            if sep_idx == -1:
                sep_idx = buf.find(b"\n\n")
                sep_len = 2
            if sep_idx != -1:
                if sep_idx > self.max_header_bytes:
                    raise ValueError("header too large")
                return bytes(buf[:sep_idx]), bytes(buf[sep_idx + sep_len :])
            if len(buf) > self.max_header_bytes:
                raise ValueError("header too large")

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._active >= self.max_connections:
            log.warning("REFUSED 503 too many concurrent connections")
            try:
                await _send_response(writer, "503 Service Unavailable")
            except OSError:
                pass
            writer.close()
            return

        self._active += 1
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            try:
                parsed = await self._read_headers(reader)
            except TimeoutError:
                log.warning("REFUSED 408 request header timeout")
                await _send_response(writer, "408 Request Timeout")
                return
            except ValueError:
                log.warning("REFUSED 431 request header too large")
                await _send_response(writer, "431 Request Header Fields Too Large")
                return

            if parsed is None:
                return
            head_bytes, rest = parsed
            lines = head_bytes.decode("latin-1").splitlines()
            if not lines:
                await _send_response(writer, "400 Bad Request")
                return

            parts = lines[0].split(" ")
            if len(parts) != 3:
                await _send_response(writer, "400 Bad Request")
                return
            method, target, _version = parts

            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if not _check_auth(headers.get("proxy-authorization", ""), self.password):
                log.warning("REFUSED 407 unauthorized")
                await _send_response(
                    writer,
                    "407 Proxy Authentication Required",
                    'Proxy-Authenticate: Basic realm="ytwatch"\r\n',
                )
                return

            if method != "CONNECT":
                log.warning("REFUSED 403 method %s", method)
                await _send_response(writer, "403 Forbidden")
                return

            if ":" not in target:
                log.warning("REFUSED 403 target without port %s", target)
                await _send_response(writer, "403 Forbidden")
                return

            host_part, port_str = target.rsplit(":", 1)
            if host_part.startswith("[") and host_part.endswith("]"):
                host_part = host_part[1:-1]
            try:
                port = int(port_str)
            except ValueError:
                await _send_response(writer, "400 Bad Request")
                return

            if port not in self.allowed_ports:
                log.warning("REFUSED 403 %s:%d (port not allowed)", host_part, port)
                await _send_response(writer, "403 Forbidden")
                return

            if not is_allowed_host(host_part):
                log.warning("REFUSED 403 %s:%d (host not allowed)", host_part, port)
                await _send_response(writer, "403 Forbidden")
                return

            try:
                upstream_reader, upstream_writer = await asyncio.wait_for(
                    asyncio.open_connection(host_part, port),
                    timeout=10.0,
                )
            except (OSError, TimeoutError):
                log.warning("FAILED 502 %s:%d", host_part, port)
                await _send_response(writer, "502 Bad Gateway")
                return

            log.info("CONNECT %s:%d", host_part, port)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()

            if rest:
                upstream_writer.write(rest)
                await upstream_writer.drain()

            await self._tunnel(reader, writer, upstream_reader, upstream_writer)
        except (OSError, ConnectionError):
            pass
        finally:
            self._active -= 1
            for w in (upstream_writer, writer):
                if w is not None and not w.is_closing():
                    w.close()
                    try:
                        await w.wait_closed()
                    except OSError:
                        pass

    async def _tunnel(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
    ) -> None:
        loop = asyncio.get_running_loop()
        last_activity = loop.time()

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            nonlocal last_activity
            while True:
                remaining = self.idle_timeout - (loop.time() - last_activity)
                if remaining <= 0:
                    raise TimeoutError
                try:
                    data = await asyncio.wait_for(src.read(65536), timeout=remaining)
                except TimeoutError:
                    if loop.time() - last_activity >= self.idle_timeout:
                        raise
                    continue
                if not data:
                    return
                last_activity = loop.time()
                dst.write(data)
                await dst.drain()

        tasks = [
            asyncio.create_task(pump(client_reader, upstream_writer)),
            asyncio.create_task(pump(upstream_reader, client_writer)),
        ]
        try:
            _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            # Collect both: a client hanging up mid-download is normal and should not fill the log.
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()


def _command_argv(host: str, port: int) -> list[str]:
    exe = shutil.which("ytwatch")
    if exe:
        return [exe, "relay", "--host", host, "--port", str(port)]
    return [sys.executable, "-m", "ytwatch.cli", "relay", "--host", host, "--port", str(port)]


def install_service(host: str, port: int, *, platform: str | None = None, home: Path | None = None) -> Path:
    """Install a login service (launchd on macOS, user systemd on Linux)."""
    plat = platform or sys.platform
    base = home or Path.home()
    argv = _command_argv(host, port)

    if plat == "darwin":
        plist_path = base / "Library" / "LaunchAgents" / f"{_LAUNCHD_LABEL}.plist"
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "Label": _LAUNCHD_LABEL,
            "ProgramArguments": argv,
            "RunAtLoad": True,
            "KeepAlive": True,
        }
        plist_path.write_bytes(plistlib.dumps(data))
        subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
        res = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
        if res.returncode != 0:
            raise WatchError(f"launchctl load failed: {res.stderr.strip() or res.stdout.strip()}")
        return plist_path

    if plat.startswith("linux"):
        unit_path = base / ".config" / "systemd" / "user" / _SYSTEMD_UNIT
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        exec_start = " ".join(argv)
        unit = (
            "[Unit]\n"
            "Description=ytwatch YouTube relay proxy\n"
            "After=network-online.target\n\n"
            "[Service]\n"
            f"ExecStart={exec_start}\n"
            "Restart=on-failure\n"
            "RestartSec=5\n\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )
        unit_path.write_text(unit, encoding="utf-8")
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
        res = subprocess.run(
            ["systemctl", "--user", "enable", "--now", _SYSTEMD_UNIT],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise WatchError(f"systemctl --user enable failed: {res.stderr.strip() or res.stdout.strip()}")
        return unit_path

    raise WatchError(f"Auto-start installation is only supported on macOS and Linux (got {plat}).")


def uninstall_service(*, platform: str | None = None, home: Path | None = None) -> Path | None:
    """Remove the installed login service if present."""
    plat = platform or sys.platform
    base = home or Path.home()

    if plat == "darwin":
        plist_path = base / "Library" / "LaunchAgents" / f"{_LAUNCHD_LABEL}.plist"
        if plist_path.exists():
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            plist_path.unlink()
            return plist_path
        return None

    if plat.startswith("linux"):
        unit_path = base / ".config" / "systemd" / "user" / _SYSTEMD_UNIT
        if unit_path.exists():
            subprocess.run(["systemctl", "--user", "disable", "--now", _SYSTEMD_UNIT], capture_output=True)
            unit_path.unlink()
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
            return unit_path
        return None

    raise WatchError(f"Auto-start removal is only supported on macOS and Linux (got {plat}).")


async def _serve(server: RelayServer) -> None:
    await server.start()
    print(f"YTWATCH_PROXY={server.proxy_url()}", flush=True)
    await server.serve_forever()


def run_relay(
    host: str | None = None,
    port: int = DEFAULT_PORT,
    *,
    install: bool = False,
    uninstall: bool = False,
) -> str | None:
    """Run the relay server, or install/uninstall its login service."""
    if install and uninstall:
        raise WatchError("Pass either --install or --uninstall, not both.")
    if uninstall:
        removed = uninstall_service()
        return f"Removed relay service ({removed})." if removed else "Relay service was not installed."

    bound_host = resolve_host(host)
    password = load_or_create_password()

    if install:
        service_path = install_service(bound_host, port)
        server = RelayServer(bound_host, port, password)
        return f"Installed relay service at {service_path}.\nYTWATCH_PROXY={server.proxy_url()}"

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    server = RelayServer(bound_host, port, password)
    try:
        asyncio.run(_serve(server))
    except KeyboardInterrupt:
        pass
    return None
