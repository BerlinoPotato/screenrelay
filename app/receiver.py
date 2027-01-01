"""Private-network discovery and the lifecycle of one local receiver."""
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

from phone_setup import PhoneSetup
from winjob import OwnedProcess
from web_viewer import WebViewer


@dataclass(frozen=True)
class Interface:
    name: str
    address: str
    prefix_length: int
    profile: str = ""
    index: int = 0


_NETWORK_QUERY = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ports = @(Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceType -in 6,71 } |
    Select-Object -ExpandProperty ifIndex)
$rows = @(foreach ($profile in Get-NetConnectionProfile) {
    if ($profile.NetworkCategory -ne 'Private' -or $ports -notcontains $profile.InterfaceIndex) { continue }
    foreach ($ip in Get-NetIPAddress -InterfaceIndex $profile.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue) {
        if ($ip.AddressState -ne 'Preferred' -or $ip.SkipAsSource) { continue }
        [pscustomobject]@{ name=$profile.InterfaceAlias; address=$ip.IPAddress;
            prefix_length=[int]$ip.PrefixLength; profile=$profile.Name; index=[int]$profile.InterfaceIndex }
    }
})
ConvertTo-Json -InputObject $rows -Compress
"""


class ReceiverError(Exception):
    """A short message safe to present on the controller."""


def discover_interfaces():
    system = Path(os.environ["SystemRoot"]) / "System32"
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        answer = subprocess.run(
            [str(powershell), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", _NETWORK_QUERY],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=12, check=True,
        )
        candidates = [Interface(**row) for row in json.loads(answer.stdout.decode("utf-8-sig"))]
        result = []
        for interface in candidates:
            ip = ipaddress.IPv4Address(interface.address)
            if (not (ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local)
                    and 1 <= interface.prefix_length <= 32 and interface not in result):
                result.append(interface)
        return sorted(result, key=lambda item: (item.name.casefold(), item.address))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise ReceiverError("Windows could not confirm a private network. Check Network settings, then retry.") from exc


def _available_port(address, preferred, *, exclude=()):
    for _ in range(16):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((address, preferred))
            port = sock.getsockname()[1]
        if port not in exclude:
            return port
    raise OSError("No distinct listener port is available")


class Session:
    def __init__(self, engine_path, interface, port, *, setup_port=None):
        engine = Path(engine_path).resolve()
        config = Path(__file__).with_name("receiver.yml")
        if not engine.is_file() or not config.is_file():
            raise ReceiverError("Receiver files are missing. Extract the complete Screen Relay folder and retry.")
        self.interface = interface
        self._engine = engine
        self._viewer = None
        ip = ipaddress.IPv4Address(interface.address)
        if ip.is_unspecified or ip.is_multicast or not 1 <= interface.prefix_length <= 32:
            raise ReceiverError("Choose a private network with a usable IPv4 address.")
        network = ipaddress.IPv4Network((ip, interface.prefix_length), strict=False)
        try:
            self.port = _available_port(interface.address, port)
        except OSError as exc:
            raise ReceiverError(f"Cannot open port {port} on {interface.name}. Check the network or close the app using that port, then retry.") from exc
        try:
            self.rtsp_port = _available_port("127.0.0.1", 0, exclude=(self.port,))
            self.key = f"{secrets.randbelow(10000):04d}"
            route = "live/" + secrets.token_urlsafe(16)
            path = route + "/" + self.key
            self.server_url = f"rtmp://{interface.address}:{self.port}/{route}"
            self.playback_url = f"rtsp://127.0.0.1:{self.rtsp_port}/{path}"
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MTX_", "RTSP_"))}
            env.update(MTX_AUTHINTERNALUSERS_0_USER="any", MTX_AUTHINTERNALUSERS_0_IPS=str(network),
                       MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_ACTION="publish",
                       MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_PATH=path,
                       MTX_AUTHINTERNALUSERS_1_USER="any", MTX_AUTHINTERNALUSERS_1_IPS="127.0.0.1",
                       MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_ACTION="read",
                       MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_PATH=path,
                       MTX_RTMPADDRESS=f"{interface.address}:{self.port}",
                       MTX_RTSPADDRESS=f"127.0.0.1:{self.rtsp_port}")
            self.process = OwnedProcess(engine, config, env)
        except OSError as exc:
            raise ReceiverError("Windows could not start the receiver. Extract the complete folder and check Windows Security.") from exc
        if setup_port is None:
            setup_port = 1936 if port else 0
        self._setup = None
        self.setup_url = None
        engine_ports = (self.port, self.rtsp_port)
        try:
            if setup_port == 0:
                setup_port = _available_port(interface.address, 0, exclude=engine_ports)
            if setup_port not in engine_ports:
                self._setup = PhoneSetup(interface.address, setup_port, network, self.server_url, self.key)
                self.setup_url = self._setup.url
        except (OSError, RuntimeError):
            # The controller can still show the two working RTMP fields.
            pass

    @property
    def safari_pairing(self):
        return self._setup.safari

    @property
    def safari_receiving(self):
        return self._setup is not None and 0 < time.monotonic() - self.safari_pairing.last_picture < 7

    def open_web_viewer(self):
        if not self.setup_url:
            raise ReceiverError("The pairing link is unavailable. Restart the receiver and check its setup port.")
        if not self.process.running():
            raise ReceiverError("The receiver is offline. Restart it and try again.")
        if self._viewer is not None:
            if self._viewer.process.running():
                return self._viewer.new_invitation()
            self._viewer.close()
            self._viewer = None
        try:
            hls_port = _available_port("127.0.0.1", 0, exclude=(self.port, self.rtsp_port))
            self._viewer = WebViewer(self._engine, self, hls_port)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ReceiverError("The local web viewer could not start. Check the extracted receiver files and retry.") from exc
        return self._viewer.new_invitation()

    @property
    def viewer_stop_requested(self):
        return self._viewer is not None and self._viewer.stop_requested.is_set()

    def probe(self):
        """404 means our reader is up but no stream is ready. 200 means tracks are ready."""
        packet = f"DESCRIBE {self.playback_url} RTSP/1.0\r\nCSeq: 1\r\nAccept: application/sdp\r\n\r\n"
        try:
            with socket.create_connection(("127.0.0.1", self.rtsp_port), timeout=.65) as sock:
                sock.sendall(packet.encode("ascii"))
                with sock.makefile("rb") as response:
                    status = response.readline(256).split()
                    if len(status) >= 2 and status[0] == b"RTSP/1.0":
                        return int(status[1])
        except (OSError, ValueError):
            pass
        return None

    def close(self):
        try:
            if self._viewer is not None:
                self._viewer.close()
                self._viewer = None
        finally:
            try:
                if self._setup is not None:
                    self._setup.close()
                    self._setup = None
                    self.setup_url = None
            finally:
                self.process.close()
