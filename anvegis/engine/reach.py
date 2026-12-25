"""Reaching people behind other routers - only the networks the USER added.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in ``Engine.__init__``).

Why this exists: discovery by broadcast never crosses a router, so people on 10.20.3.x and 10.20.7.x do not see
each other even though they can ping each other.  A TCP connection DOES cross routers - the only missing piece is
finding each other's addresses.  There is no server and no admin, and **nothing happens by default**: the user adds
the private networks (or single addresses) he wants to reach in Settings > Network.  Only then does this PC:

1. **Search** those networks with tiny direct UDP packets (preferred ones first and more often).
2. **Answer** a probe only when it comes from my own subnet or from one of those networks.
3. **Share addresses** over live encrypted links (``MSG_PEERS``) - only addresses inside the user's networks are
   shared or accepted.  Each address is only a hint; who somebody is still comes from their key in the handshake.
4. Offer **"Connect to IP"** as a manual fallback (one private address typed by the user, direct TCP handshake).

The user's list is the single gate (:meth:`reach_allows`).  Routing between the networks is done by the routers -
Anvegis never changes routes and does not use a gateway address.
"""

from __future__ import annotations

import ipaddress
import logging
import random
import socket
import threading
import time

from anvegis.network.link import Link
from anvegis.network.netutil import (
    MAX_REACH_ENTRIES,
    ReachEntryError,
    count_reach_targets,
    in_reach_networks,
    is_probe_target,
    iter_reach_targets,
    normalize_reach_entries,
    parse_reach_entry,
    reach_networks,
    same_subnet24,
    valid_port,
)
from anvegis.network.sockets import Deadline, close_socket
from anvegis.protocol.messages import MSG_DIR_REPLY, MSG_DIR_REQ, MSG_PEERS
from anvegis.security.crypto import name_handshake_connector, signed_kex_as_connector

log = logging.getLogger(__name__)

TICK_S = 0.1  # pacing resolution of the reach loop
HINT_ACCEPT_MIN_S = 5.0  # a contact may hand me a list of addresses at most this often
SAVE_PEERS_EVERY_S = 300.0  # remembered addresses are written to disk this often (and at shutdown)
STARTUP_DELAY_S = 3.0  # let the normal broadcast find the people on my own subnet first
MANUAL_PORT_TRIES = 10  # "Connect to IP" without a port: the default chat port and the 9 above it
DIR_PAGE = 500  # addresses in one directory page
DIR_REQ_MIN_S = 10.0  # a contact may ask me for a directory page at most this often
DIR_REFRESH_S = 300.0  # how often I ask a directory peer for its list
DIR_MAX_PAGES = 40  # pages taken from one directory peer per refresh (40 x 500 = 20,000 addresses)
DIR_CACHE_S = 30.0  # the list I serve is rebuilt at most this often


class ReachMixin:
    """Subnet search, shared addresses and "Connect to IP"."""

    # ------------------------------------------------------------------
    # public API (GUI)
    # ------------------------------------------------------------------
    def set_probe(self, enabled: bool, entries=None) -> list:
        """Switch the search on / off and set the networks to search (Settings > Network).  ``entries`` is the user's
        list; it is validated here again (private only, at most /16, no duplicates).  Returns the problems found
        (an empty list when everything was fine).  Takes effect at once: a new search starts."""
        clean, problems = normalize_reach_entries(entries if entries is not None else self.reach_entries)
        nets = tuple(reach_networks(clean))  # one atomic swap: the loop never sees a half-built list
        self.reach_entries = clean
        self._reach_nets = nets
        self.probe_enabled = bool(enabled)
        self._scan_requested = self.reach_active()
        self._reach_wake.set()
        return problems

    def reach_active(self) -> bool:
        """True when the search is switched on AND the user has added at least one network."""
        return bool(self.probe_enabled and self._reach_nets)

    def reach_allows(self, ip: str) -> bool:
        """The gate: may I send a packet to / answer / accept an address on ANOTHER network?  Only when the search
        is on and the address is inside a network the user added.  (Addresses on my own subnet are handled by the
        normal broadcast discovery and never ask this.)"""
        return bool(self.probe_enabled and in_reach_networks(self._reach_nets, ip))

    def add_reach_entry(self, text: str, preferred: bool = False) -> tuple:
        """Add one subnet / address to the user's list (used by 'Connect to IP').  Returns ``(ok, message)``."""
        try:
            net, _note = parse_reach_entry(text)
        except ReachEntryError as e:
            return False, str(e)
        if any(e["net"] == str(net) for e in self.reach_entries):
            return True, f"{net} is already in your list."
        if len(self.reach_entries) >= MAX_REACH_ENTRIES:
            return False, f"The list is full ({MAX_REACH_ENTRIES} entries). Remove one first."
        self.set_probe(True, self.reach_entries + [{"net": str(net), "pref": bool(preferred)}])
        return True, f"{net} was added to your networks."

    def scan_now(self) -> None:
        """Start searching the user's networks right now (button in the Connect dialog); does nothing when the list
        is empty or the search is off."""
        if not self.reach_active():
            return
        self._scan_requested = True
        self._reach_wake.set()

    def scan_status(self) -> dict:
        """``{"active", "sent", "total", "remote_online"}`` - progress of the current search."""
        st = dict(self._scan_state)
        online, _off = self._remote_targets(include_linked=True)
        st["remote_online"] = len(online)
        st["networks"] = len(self._reach_nets)
        st["active_switch"] = self.reach_active()
        return st

    def connect_to_ip(self, ip_text: str, port=None) -> tuple:
        """Connect to a PC whose address you know (it may be on another subnet).  Returns ``(started, message)``
        at once; the outcome comes later as a status message.  Works over a direct TCP handshake, so it also
        works when UDP discovery is blocked.  The person is shown in the list like anybody else, with the usual
        key pinning (trust on first use, like SSH)."""
        ip = (ip_text or "").strip()
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            return False, "That is not a valid IPv4 address (example: 10.20.3.4)."
        if ip == self.local_ip:
            return False, "That is this PC's own address."
        if not (is_probe_target(ip, self.cfg.network.allow_public_ips) or ip.startswith("127.")):
            return False, "Only private / LAN / VPN addresses are allowed (see ANVEGIS_ALLOW_PUBLIC_IPS)."
        if port is not None and not valid_port(port):
            return False, "The port must be between 1024 and 65535 (leave it empty for the default)."
        threading.Thread(target=self._connect_ip_worker, args=(ip, port), daemon=True).start()
        return True, f"Connecting to {ip} ..."

    # ------------------------------------------------------------------
    # who is on another subnet
    # ------------------------------------------------------------------
    def _remote_targets(self, include_linked: bool = False) -> tuple:
        """``(online, offline)``: addresses of known people who are NOT on my /24 (a broadcast cannot reach them)
        AND are inside a network the user added.  People with a live link are left out (the link keeps them online)
        unless ``include_linked``."""
        me = self.local_ip
        with self.active_lock:
            live = {n for n, peer_link in self.active.items() if not peer_link.dead}
        online, offline = [], []
        with self.buddies_lock:
            for h, i in self.buddies.items():
                ip = i.get("ip")
                if not ip or ip.startswith("127.") or same_subnet24(ip, me) or not self.reach_allows(ip):
                    continue
                if h in live and not include_linked:
                    continue
                (online if i.get("online") else offline).append(ip)
        return list(dict.fromkeys(online)), list(dict.fromkeys(offline))

    def _remote_peer_ips(self, online_only: bool = True) -> list:
        """Remote addresses (see above) for the goodbye packet: everybody online, linked or not."""
        online, offline = self._remote_targets(include_linked=True)
        return online if online_only else online + offline

    # ------------------------------------------------------------------
    # the background loop
    # ------------------------------------------------------------------
    def _reach_loop(self):
        net = self.cfg.network
        now = time.time()
        next_sweep = now + STARTUP_DELAY_S
        next_pref = float("inf")
        next_hb = next_known = 0.0
        next_gossip = now + net.gossip_interval
        next_save = now + SAVE_PEERS_EVERY_S
        started = now
        last_ip = self.local_ip
        sweep = None
        tokens = 0.0
        last_tick = now
        while not self._stop.is_set():
            self._reach_wake.wait(TICK_S)
            self._reach_wake.clear()
            if self._stop.is_set():
                break
            try:
                now = time.time()
                dt = min(now - last_tick, 1.0)
                last_tick = now
                if not self.listening()["chat"]:
                    continue  # not accepting connections = invisible: send nothing
                ip_now = self.local_ip
                if ip_now != last_ip:  # I switched network: search again
                    last_ip = ip_now
                    sweep = None
                    self._scan_requested = True
                nets = self._reach_nets
                if not self.reach_active():
                    sweep = None  # nothing added or switched off: not a single packet is sent
                    self._scan_state.update(active=False, total=0, sent=0)
                elif (
                    sweep is None
                    and not ip_now.startswith("127.")
                    and now - started >= STARTUP_DELAY_S
                    and (self._scan_requested or now >= next_sweep or now >= next_pref)
                ):
                    pref_only = not (self._scan_requested or now >= next_sweep)
                    self._scan_requested = False
                    known = {i["ip"] for i in self.buddy_snapshot().values() if i.get("ip") and i.get("online")}
                    sweep = iter_reach_targets(nets, ip_now, skip=known, pref_only=pref_only)
                    total = count_reach_targets(nets, pref_only)
                    self._scan_state.update(active=True, sent=0, total=total, preferred_only=pref_only)
                    tokens = 0.0
                    if not pref_only:
                        next_sweep = float("inf")
                    log.info("searching %d network(s) from %s (%d addresses%s)", len(nets), ip_now, total, ", preferred only" if pref_only else "")

                # 1. the search: a few tiny packets per tick, preferred networks first
                if sweep is not None:
                    tokens = min(tokens + net.probe_rate_pps * dt, net.probe_rate_pps * 0.5)
                    payload = self._hb_payload(probe=True)
                    sent = 0
                    done = False
                    while sent < int(tokens):
                        try:
                            target = next(sweep)
                        except StopIteration:
                            done = True
                            break
                        self._send_udp(payload, target)
                        sent += 1
                    tokens -= sent
                    self._scan_state["sent"] += sent
                    if done:
                        sweep = None
                        self._scan_state.update(active=False)
                        if not self._scan_state.get("preferred_only"):
                            next_sweep = now + net.probe_repeat if net.probe_repeat else float("inf")
                        has_pref = any(p for _n, p in nets)
                        next_pref = now + net.probe_preferred_repeat if (has_pref and net.probe_preferred_repeat) else float("inf")

                # 2. heartbeats keep people on other subnets "online" (no link yet), 3. check offline contacts
                if now >= next_hb or now >= next_known:
                    online, offline = self._remote_targets()
                    if now >= next_hb:
                        next_hb = now + net.broadcast_interval
                        hb = self._hb_payload(probe=False)
                        for ip in online:
                            self._send_udp(hb, ip)
                    if now >= next_known:
                        next_known = now + net.known_probe_interval
                        probe = self._hb_payload(probe=True)
                        for ip in offline:
                            self._send_udp(probe, ip)

                # 3b. ask the directory peers I am linked to for the addresses they know
                self._ask_directories(now)

                # 4. share addresses of other people over the live links
                if now >= next_gossip:
                    next_gossip = now + net.gossip_interval
                    with self.active_lock:
                        names = [n for n, peer_link in self.active.items() if not peer_link.dead]
                    for n in names:
                        self._send_hints_to(n)

                if now >= next_save:
                    next_save = now + SAVE_PEERS_EVERY_S
                    self._save_peers()
            except Exception:  # noqa: BLE001 - this loop must never die
                log.exception("reach loop")

    # ------------------------------------------------------------------
    # shared addresses (MSG_PEERS)
    # ------------------------------------------------------------------
    def _send_hints_to(self, name: str) -> None:
        """Tell a contact my ports and the addresses of other people who are online.  The addresses are hints:
        the receiver probes them, and who is there is decided by the key in the handshake, never by this list."""
        with self.active_lock:
            peer_link = self.active.get(name)
        if peer_link is None or peer_link.dead:
            return
        net = self.cfg.network
        ips = []
        if net.gossip_max_hints > 0:
            recipient_ip = self.get_buddy(name).get("ip")
            with self.buddies_lock:
                for h, i in self.buddies.items():
                    ip = i.get("ip")
                    if h == name or not ip or not i.get("online") or ip == recipient_ip or ip.startswith("127."):
                        continue
                    if is_probe_target(ip, net.allow_public_ips) and (same_subnet24(ip, self.local_ip) or self.reach_allows(ip)):
                        ips.append(ip)  # only addresses inside my own subnet / the networks I added are shared
            ips = list(dict.fromkeys(ips))
            if len(ips) > net.gossip_max_hints:
                ips = random.sample(ips, net.gossip_max_hints)
        body = {
            "ips": ips,
            "port": self.chat_port,
            "file_port": self.file_port if self.listening()["file"] else None,
        }
        if self.directory_serve:
            body["dir"] = True  # "ask me for the addresses I know" (MSG_DIR_REQ); older versions ignore this
        self._safe_send(peer_link, MSG_PEERS, body)

    def _on_peers(self, name: str, d) -> None:
        """A contact's ports (trusted: they came over the authenticated link) and addresses of other people
        (hints: each one is probed with a tiny packet, nothing more)."""
        if not isinstance(d, dict):
            return
        port, file_port = d.get("port"), d.get("file_port")
        with self.buddies_lock:
            entry = self.buddies.get(name)
            if entry is not None:
                if valid_port(port):
                    entry["port"] = port
                if valid_port(file_port):
                    entry["file_port"] = file_port
        net = self.cfg.network
        if d.get("dir") is True:
            self._dir_peers.add(name)  # a directory peer (the addresses it gives are hints, like gossip)
        else:
            self._dir_peers.discard(name)
        ips = d.get("ips")
        if net.gossip_max_hints <= 0 or not isinstance(ips, list):
            return
        now = time.time()
        with self._misc_lock:
            if now - self._hint_last.get(name, 0.0) < HINT_ACCEPT_MIN_S:
                return  # a contact cannot make me send packets in a steady stream
            self._hint_last[name] = now
            if len(self._hint_last) > 4096:
                self._hint_last = {k: t for k, t in self._hint_last.items() if now - t < 600}
        known = {i["ip"] for i in self.buddy_snapshot().values() if i.get("ip") and i.get("online")}
        known.add(self.local_ip)
        probe = self._hb_payload(probe=True)
        for raw in ips[: net.gossip_max_hints]:
            if not isinstance(raw, str) or len(raw) > 15 or raw in known:
                continue
            if is_probe_target(raw, net.allow_public_ips) and self.reach_allows(raw):
                self._send_udp(probe, raw)  # a hint outside the networks I added is dropped

    # ------------------------------------------------------------------
    # address directory (MSG_DIR_REQ / MSG_DIR_REPLY)
    # ------------------------------------------------------------------
    # Searching a /16 takes minutes and looks like a port scan.  A PC that is always on (and set up with
    # ANVEGIS_DIRECTORY_SERVE) hands the addresses of the online people it knows, page by page, to the contacts
    # that ask over their encrypted link - so a newcomer needs ONE link to find everybody, not a scan.  What
    # comes back is only a list of hints: each address inside the networks the USER added gets a tiny probe, and who
    # is there is decided by the key in the handshake.  Anything outside the user's networks is dropped.
    def set_directory_serve(self, on: bool) -> None:
        """Serve (or stop serving) the address directory to my contacts."""
        self.directory_serve = bool(on)
        self._dir_cache = (0.0, [])

    def _dir_addresses(self) -> list:
        """The addresses I would serve: online people on my own subnet or inside the networks I added."""
        built, cached = self._dir_cache
        now = time.time()
        if now - built < DIR_CACHE_S and cached:
            return cached
        net = self.cfg.network
        ips = set()
        with self.buddies_lock:
            for i in self.buddies.values():
                ip = i.get("ip")
                if not ip or not i.get("online") or ip.startswith("127."):
                    continue
                if is_probe_target(ip, net.allow_public_ips) and (same_subnet24(ip, self.local_ip) or self.reach_allows(ip)):
                    ips.add(ip)
        out = sorted(ips, key=lambda a: tuple(int(x) for x in a.split(".")))
        self._dir_cache = (now, out)
        return out

    def _on_dir_req(self, link: Link, d) -> None:
        """A contact asks for a page of the directory (only answered when I serve one; at most every 10 s each)."""
        if not self.directory_serve or not isinstance(d, dict):
            return
        offset = d.get("o")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            return
        now = time.time()
        with self._misc_lock:
            if offset == 0 and now - self._dir_req_last.get(link.name, 0.0) < DIR_REQ_MIN_S:
                return  # a contact cannot make me build and send pages in a steady stream
            if offset == 0:
                self._dir_req_last[link.name] = now
            if len(self._dir_req_last) > 4096:
                self._dir_req_last = {k: t for k, t in self._dir_req_last.items() if now - t < 600}
        ips = self._dir_addresses()
        page = ips[offset : offset + DIR_PAGE]
        more = offset + len(page) < len(ips)
        self._safe_send(link, MSG_DIR_REPLY, {"ips": page, "next": offset + len(page) if more else None})

    def _ask_directories(self, now: float) -> None:
        """Ask every directory peer I have a live link to for its list (first page; the rest follows replies)."""
        if not self.reach_active() or not self._dir_peers:
            return
        for name in list(self._dir_peers):
            asked = self._dir_asked.get(name)
            if asked is not None and now - asked[0] < DIR_REFRESH_S:
                continue
            with self.active_lock:
                peer_link = self.active.get(name)
            if peer_link is None or peer_link.dead:
                continue
            self._dir_asked[name] = [now, 0, 0]
            self._safe_send(peer_link, MSG_DIR_REQ, {"o": 0})

    def _on_dir_reply(self, name: str, d) -> None:
        """A page of addresses from a directory peer I asked a moment ago (unsolicited pages are ignored)."""
        asked = self._dir_asked.get(name)
        if asked is None or name not in self._dir_peers or not isinstance(d, dict) or time.time() - asked[0] > 60.0:
            return
        ips = d.get("ips")
        if not isinstance(ips, list):
            return
        known = {i["ip"] for i in self.buddy_snapshot().values() if i.get("ip") and i.get("online")}
        known.add(self.local_ip)
        probe = self._hb_payload(probe=True)
        net = self.cfg.network
        for raw in ips[:DIR_PAGE]:
            if not isinstance(raw, str) or len(raw) > 15 or raw in known:
                continue
            if is_probe_target(raw, net.allow_public_ips) and self.reach_allows(raw):
                self._send_udp(probe, raw)  # outside the networks I added: dropped
        nxt = d.get("next")
        asked[1] += 1
        if isinstance(nxt, int) and not isinstance(nxt, bool) and nxt > asked[2] and asked[1] < DIR_MAX_PAGES:
            asked[0], asked[2] = time.time(), nxt
            with self.active_lock:
                peer_link = self.active.get(name)
            if peer_link is not None and not peer_link.dead:
                self._safe_send(peer_link, MSG_DIR_REQ, {"o": nxt})

    # ------------------------------------------------------------------
    # "Connect to IP"
    # ------------------------------------------------------------------
    def _connect_ip_worker(self, ip: str, port) -> None:
        net = self.cfg.network
        for _ in range(2):  # if UDP gets through, normal discovery finishes the job (ports, status, ...)
            self._send_hb(ip, probe=True)
            if self._stop.wait(0.3):
                return
        ports = [port] if port else [net.chat_port + i for i in range(MANUAL_PORT_TRIES)]
        for p in ports:
            try:
                handle = self._dial_unknown(ip, p)
            except ConnectionRefusedError:
                continue  # nothing listens on this port: the next one may be it
            except OSError:
                break  # unreachable / filtered: other ports will not help
            except Exception as e:  # noqa: BLE001 - key problems, invalid name, blocked ...
                self.bridge.error.emit(f"Could not connect to {ip}: {e}")
                return
            self.bridge.error.emit(f"Connected to {self.display_name(handle)} ({ip}).")
            self._save_peers()
            return
        self._stop.wait(1.5)  # TCP failed - maybe the UDP answer arrived and discovery connected us
        if any(i.get("ip") == ip and i.get("online") for i in self.buddy_snapshot().values()):
            self.bridge.error.emit(f"Found someone at {ip}.")
            return
        self.bridge.error.emit(
            f"Could not reach {ip}: no Anvegis answered. Check that it is running there and that the firewall "
            f"allows TCP {net.chat_port} and UDP {net.discovery_port}."
        )

    def _dial_unknown(self, ip: str, port: int) -> str:
        """Open a chat link to an address whose owner I do not know yet.  Returns the contact handle."""
        net = self.cfg.network
        conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            conn.settimeout(net.chat_connect_timeout)
            conn.connect((ip, port))
            conn.settimeout(net.handshake_timeout)
            deadline = Deadline(conn, net.handshake_timeout).start()  # a TOTAL time limit for the handshake
            try:
                result = signed_kex_as_connector(conn, self.identity, None)  # no pinned key yet: first use
                aes, their_pub = result.cipher, result.their_identity_pub
                their_name = name_handshake_connector(conn, aes, self.my_name)
                if their_pub == self.identity.public_key_bytes():
                    raise ValueError("that address is this very account")
                if not self._valid_account_name(their_name):
                    raise ValueError("the other side sent an invalid name")
                proven = self._sync_chain(conn, result, their_name)
                handle = self._authorize_peer(their_name, their_pub, result.continuity, proven)
            finally:
                deadline.cancel()
            conn.settimeout(None)
        except BaseException:
            close_socket(conn)
            raise
        if self.is_blocked(handle):
            close_socket(conn)
            raise ValueError("that person is blocked")
        with self.buddies_lock:
            entry = self.buddies.setdefault(handle, self._blank_buddy())
            entry["ip"], entry["port"], entry["last_seen"] = ip, port, time.time()
        peer_link = Link(handle, conn, aes, outgoing=True)
        if not self._register_link(peer_link):
            peer_link.close()  # a link to this person already exists
            return handle
        self._start_link(peer_link)
        return handle
