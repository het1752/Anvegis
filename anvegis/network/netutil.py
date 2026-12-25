"""
Network helpers: automatic local-IP detection and port checks.

get_local_ip() never sends a packet: connecting a UDP socket just makes the
OS pick the outgoing interface, whose address we then read back. That gives
the IP other machines on the LAN would use to reach you - no typing needed.
"""

import ipaddress
import socket


def get_local_ip() -> str:
    """Best-guess LAN IPv4 of this machine ('127.0.0.1' if offline)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no traffic is actually sent
        ip = s.getsockname()[0]
        if ip and not ip.startswith("0."):
            return ip
    except OSError:
        pass
    finally:
        s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def subnet_broadcast(ip: str) -> str | None:
    """Directed broadcast for a typical /24 LAN (1.2.3.4 -> 1.2.3.255).
    Sending to this as well as 255.255.255.255 makes discovery work on
    machines with several network adapters (VPN, Docker, Wi-Fi + Ethernet)
    where the limited broadcast only leaves through one of them."""
    parts = ip.split(".")
    if len(parts) != 4 or ip.startswith("127."):
        return None
    return ".".join(parts[:3] + ["255"])


PORT_MIN = 1024  # unprivileged ports only
PORT_MAX = 65535


def valid_port(p) -> bool:
    return isinstance(p, int) and PORT_MIN <= p <= PORT_MAX


_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT range, also used by VPN overlays


def is_lan_address(ip: str) -> bool:
    """True for private (RFC 1918), loopback, link-local and VPN-overlay (100.64/10) IPv4 addresses.

    Anvegis is a LAN tool: by default it ignores discovery packets and connections from anywhere else."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return bool(addr.is_private or addr.is_loopback or addr.is_link_local or addr in _CGNAT)


# ---------------------------------------------------------------------------
# Reaching other networks (broadcasts never cross a router, direct packets do)
#
# NOTHING is searched by default.  The user adds the private networks / single addresses he wants to reach
# (Settings > Network).  Every entry is validated here - when typed, when loaded from the preferences file and again
# before the engine uses it - so a hand-edited file cannot make the app send packets anywhere else.
# ---------------------------------------------------------------------------
MAX_REACH_ENTRIES = 16  # the list holds at most this many networks / addresses
MIN_REACH_PREFIX = 16  # a network may be at most a /16 (65 534 hosts)
MAX_ENTRY_LEN = 18  # "255.255.255.255/32"
BIG_RANGE_HOSTS = 4096  # above this the dialog asks the user to confirm
_RFC1918 = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_VPN_RANGE = ipaddress.ip_network("100.64.0.0/10")  # CGNAT / Tailscale-style VPN: accepted for a typed "Connect to IP"
_ENTRY_CHARS = frozenset("0123456789./")


class ReachEntryError(ValueError):
    """An entry for the list of networks to search is not acceptable; the message is shown to the user."""


def same_subnet24(a: str, b: str) -> bool:
    """True when two IPv4 addresses share their first three numbers (the usual /24 LAN)."""
    pa, pb = a.split("."), b.split(".")
    return len(pa) == 4 and len(pb) == 4 and pa[:3] == pb[:3]


def is_probe_target(ip: str, allow_public: bool = False) -> bool:
    """True for an IPv4 address that Anvegis may send a direct discovery packet to: a normal unicast address
    (not loopback, link-local, multicast, unspecified, broadcast) that is private / LAN / VPN unless
    ``allow_public``."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified or addr.is_reserved:
        return False
    if allow_public:
        return True
    # only REAL private space: 10/8, 172.16/12 and the VPN range 100.64/10 (not the documentation /
    # benchmarking blocks that Python's is_private also counts, such as 203.0.113.0/24 or 198.18.0.0/15)
    return any(addr in net for net in _RFC1918) or addr in _VPN_RANGE


def parse_reach_entry(text) -> tuple:
    """``(network, note)`` for one typed entry - a subnet (``10.20.3.0/24``) or one address (``10.20.3.4``).
    ``note`` is ``None`` or a sentence about a correction that was made.  Raises :class:`ReachEntryError` with a
    plain-language reason when the entry is not acceptable.  Only PRIVATE IPv4 space (10/8, 172.16/12)
    is accepted, at most a /16; hostnames, IPv6, public / loopback / link-local / multicast addresses and anything
    with unusual characters are refused."""
    if not isinstance(text, str):
        raise ReachEntryError("Type a subnet such as 10.20.3.0/24 or one address such as 10.20.3.4.")
    t = text.strip()
    if not t:
        raise ReachEntryError("Type a subnet such as 10.20.3.0/24 or one address such as 10.20.3.4.")
    if len(t) > MAX_ENTRY_LEN:
        raise ReachEntryError("That is too long for an IPv4 address or subnet.")
    if not set(t) <= _ENTRY_CHARS or t.count("/") > 1:
        raise ReachEntryError("Use only digits and dots, plus one '/' for a subnet (no names, no spaces).")
    host_part = t.split("/")[0]
    if host_part.count(".") != 3 or any(not x for x in host_part.split(".")):
        raise ReachEntryError("An IPv4 address has four numbers, like 10.20.3.4.")
    try:
        net = ipaddress.ip_network(t, strict=False)
    except ValueError:
        raise ReachEntryError("That is not a valid IPv4 address or subnet.") from None
    if net.version != 4:
        raise ReachEntryError("Only IPv4 is supported.")
    if net.prefixlen < MIN_REACH_PREFIX:
        raise ReachEntryError(f"That network is too big - use /{MIN_REACH_PREFIX} or smaller (for example 10.20.0.0/16).")
    if not any(net.subnet_of(p) for p in _RFC1918):
        raise ReachEntryError("Only private networks are allowed, such as 10.x.x.x or 172.16-31.x.x.")
    if net.prefixlen == 32 and int(str(net.network_address).split(".")[3]) in (0, 255):
        raise ReachEntryError("An address ending in .0 or .255 is a network / broadcast address, not a PC.")
    note = None
    if "/" in t and str(net.network_address) != host_part:
        note = f"{t} was corrected to the network {net}."
    return net, note


def normalize_reach_entries(raw) -> tuple:
    """``(entries, problems)`` from a stored / typed list.  ``entries`` is a clean list of
    ``{"net": "10.20.3.0/24", "pref": bool}`` (private only, no duplicates, at most ``MAX_REACH_ENTRIES``);
    ``problems`` lists what was dropped and why.  Safe for ANY input (wrong types, huge lists, garbage)."""
    entries, problems, seen = [], [], set()
    if not isinstance(raw, (list, tuple)):
        return entries, ["The list of networks is not a list."] if raw not in (None, "", []) else []
    for item in raw[:200]:
        if isinstance(item, str):
            text, pref = item, False
        elif isinstance(item, dict):
            text, pref = item.get("net"), bool(item.get("pref", False))
        else:
            problems.append("Skipped an entry of the wrong type.")
            continue
        try:
            net, _note = parse_reach_entry(text)
        except ReachEntryError as e:
            problems.append(f"{str(text)[:40]!r}: {e}")
            continue
        if str(net) in seen:
            continue
        if len(entries) >= MAX_REACH_ENTRIES:
            problems.append(f"At most {MAX_REACH_ENTRIES} networks are kept; the rest were ignored.")
            break
        seen.add(str(net))
        entries.append({"net": str(net), "pref": pref})
    return entries, problems


def reach_networks(entries) -> list:
    """``[(IPv4Network, preferred)]`` for a clean entry list (re-validated, so it is safe to use directly)."""
    clean, _p = normalize_reach_entries(entries)
    return [(ipaddress.ip_network(e["net"]), bool(e["pref"])) for e in clean]


def reach_host_count(net) -> int:
    """How many addresses a search of ``net`` sends a packet to (a single address counts as one)."""
    return 1 if net.prefixlen == 32 else max(0, net.num_addresses - 2)


def count_reach_targets(nets, pref_only: bool = False) -> int:
    return sum(reach_host_count(n) for n, pref in nets if pref or not pref_only)


def iter_reach_targets(nets, own_ip: str, skip=(), pref_only: bool = False):
    """Yield the addresses to search, preferred networks first (one at a time, so a /16 never sits in memory).
    Addresses on my own /24 are left out (a broadcast already reaches them)."""
    skip = set(skip) | {own_ip}
    seen = set()
    for want_pref in (True, False):
        if pref_only and not want_pref:
            break
        for net, pref in nets:
            if pref != want_pref:
                continue
            addrs = [net.network_address] if net.prefixlen == 32 else net.hosts()
            for addr in addrs:
                ip = str(addr)
                if ip in skip or ip in seen or same_subnet24(ip, own_ip) or not is_probe_target(ip):
                    continue
                seen.add(ip)
                yield ip


def in_reach_networks(nets, ip: str) -> bool:
    """True when ``ip`` is inside one of the networks the user chose."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(addr in net for net, _pref in nets)
