"""Passive Live Link discovery on one private interface. No network probes."""

import hashlib
import re
import socket
import struct
import sys
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address, IPv4Network

from safe_files import read_json

LAN = tuple(
    IPv4Network(net) for net in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "169.254.0.0/16")
)


def local_ip(value):
    if not isinstance(value, str):
        raise ValueError("Enter a local IPv4 address.")
    try:
        address = IPv4Address(value.strip())
    except ValueError:
        raise ValueError("Enter a valid IPv4 address.") from None
    if not any(address in network for network in LAN):
        raise ValueError("Use the private IPv4 address on your trusted home network.")
    return str(address)


def _windows_rows(raw):
    # MIB_IPADDRTABLE: count followed by 24-byte MIB_IPADDRROW records.
    if len(raw) < 4:
        raise OSError("Missing IPv4 address table.")
    count = struct.unpack_from("<I", raw)[0]
    if count > (len(raw) - 4) // 24:
        raise OSError("Incomplete IPv4 address table.")
    for offset in range(4, 4 + 24 * count, 24):
        ip, mask = struct.unpack_from("4s4x4s", raw, offset)
        yield socket.inet_ntoa(ip), socket.inet_ntoa(mask)


def _interfaces():
    if sys.platform == "win32":
        import ctypes as c

        table = c.WinDLL("iphlpapi").GetIpAddrTable
        table.argtypes = [c.c_void_p, c.POINTER(c.c_ulong), c.c_int]
        table.restype = c.c_ulong
        size = c.c_ulong(4096)
        for _ in range(3):
            if not 4 <= size.value <= 4_194_304:
                break
            buf = c.create_string_buffer(size.value)
            status = table(buf, c.byref(size), 0)
            if status == 0:
                yield from _windows_rows(buf.raw[: size.value])
                return
            if status != 122:  # ERROR_INSUFFICIENT_BUFFER
                raise c.WinError(status)
        raise OSError("Network adapters changed. Refresh and try again.")
    if sys.platform.startswith("linux"):
        import fcntl

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            for _, name in socket.if_nameindex():
                request = struct.pack("256s", name.encode()[:15])
                try:
                    ip, mask = (
                        socket.inet_ntoa(fcntl.ioctl(probe, op, request)[20:24])
                        for op in (0x8915, 0x891B)
                    )
                except OSError:
                    continue
                yield ip, mask


def networks():
    result = {}
    for ip, mask in _interfaces():
        try:
            address = IPv4Address(local_ip(ip))
            network = IPv4Network((ip, mask), strict=False)
        except ValueError:
            continue
        if network.prefixlen >= 31 or address in (
            network.network_address,
            network.broadcast_address,
        ):
            continue
        if any(network.subnet_of(block) for block in LAN):
            result[ip] = network
    return result


def local_addresses():
    def priority(ip):
        return next(i for i, block in enumerate(LAN) if IPv4Address(ip) in block), ip

    return sorted(networks(), key=priority)


def device_key(device):
    return hashlib.sha256(device.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Phone:
    phone_ip: str
    pc_ip: str
    trusted: tuple[str, ...] = ()

    def __post_init__(self):
        if self.phone_ip != local_ip(self.phone_ip) or self.pc_ip != local_ip(self.pc_ip):
            raise ValueError("Enter the IP addresses without spaces.")
        if self.phone_ip == self.pc_ip:
            raise ValueError("The phone and PC must have different addresses.")
        if (
            not isinstance(self.trusted, tuple)
            or len(self.trusted) > 64
            or any(
                not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key)
                for key in self.trusted
            )
            or len(set(self.trusted)) != len(self.trusted)
        ):
            raise ValueError("Invalid or full phone list. Use Data & privacy to forget phones.")

    @classmethod
    def load(cls, storage):
        path = storage.directory / "phone.json"
        if not path.exists():
            return None
        data = read_json(path, 8192)
        # Preserve the selected adapter. Address-only entries require one approval.
        if (
            not isinstance(data, dict)
            or set(data) not in ({"phone_ip", "pc_ip"}, {"phone_ip", "pc_ip", "trusted"})
            or not isinstance(data.get("trusted", []), list)
        ):
            raise ValueError("Invalid phone records. Check Data & privacy.")
        return cls(data["phone_ip"], data["pc_ip"], tuple(data.get("trusted", [])))

    def save(self, storage):
        self.check_adapter()
        storage._write("phone.json", asdict(self))

    def check_adapter(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((self.pc_ip, 0))


@dataclass(frozen=True)
class Candidate:
    address: str
    key: str


class Discovery:
    """Owned by one tracking session. Access mutable fields under the bridge lock."""

    def __init__(self, storage, pc_ip, *, interactive=True):
        self.storage = storage
        self.pc_ip = local_ip(pc_ip)
        self.network = networks().get(self.pc_ip)
        if self.network is None:
            raise ValueError("Choose your private LAN adapter under Show, then start again.")
        self.saved = Phone.load(storage)
        self.trusted = self.saved.trusted if self.saved else ()
        self.interactive = interactive
        self.pending = None
        self.denied = set()
        self.active = None
        self.last_seen = None
        self.pending_seen = 0.0
        self.proof = {}
        self.notice = "Waiting for Live Link Face"

    def on_link(self, ip):
        if ip == self.pc_ip:
            return False
        address = IPv4Address(ip)
        return address in self.network and address not in (
            self.network.network_address,
            self.network.broadcast_address,
        )

    def _save(self, candidate, trusted):
        record = Phone(candidate.address, self.pc_ip, trusted)
        if record != self.saved:
            record.save(self.storage)
            self.saved = record
            self.trusted = record.trusted

    def offer(self, ip, device, subject, now):
        """Accept only remembered IDs. Require a short continuous stream before prompting."""
        source = (ip, device, subject)
        if self.active == source:
            self.last_seen = now
            self.pending = None
            return True
        if self.active:
            if now - self.last_seen < 1.5:
                return False
            if device == self.active[1] and subject != self.active[2]:
                return False
        key = device_key(device)
        if key in self.denied:
            return False
        candidate = Candidate(ip, key)
        known = key in self.trusted
        if known and (not self.active or device == self.active[1]):
            self._save(candidate, self.trusted)
            self.active = source
            self.last_seen = now
            self.pending = None
            self.proof.clear()
            return True
        if not self.interactive:
            self.notice = "Use the desktop app to approve a new phone or restart to switch."
            return False
        if self.pending and now - self.pending_seen <= 1.5:
            if self.pending == candidate:
                self.pending_seen = now
            return False
        self.pending = None
        if len(self.denied) >= 64:
            return False
        if candidate not in self.proof and len(self.proof) >= 16:
            self.proof.pop(next(iter(self.proof)))
        first, count = self.proof.get(candidate, (now, 0))
        if now - first > 1:
            first, count = now, 0
        self.proof[candidate] = (first, count + 1)
        if count >= 2:
            self.proof.clear()
            self.pending = candidate
            self.pending_seen = now
            self.notice = "Waiting for phone approval"
        return False

    def resolve(self, candidate, accepted, now):
        """Return True if a different performer needs a clean tracking session."""
        if candidate is not self.pending or candidate is None:
            return False
        self.pending = None
        if not accepted:
            self.denied.add(candidate.key)
            self.notice = "Phone ignored until next start"
            return False
        if now - self.pending_seen > 1.5:
            self.notice = "Phone no longer streaming"
            return False
        trusted = self.trusted
        if candidate.key not in trusted:
            trusted = (*trusted, candidate.key)
        self._save(candidate, trusted)
        self.notice = "Phone remembered"
        return self.active is not None
