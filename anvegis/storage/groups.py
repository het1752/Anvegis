"""
Group definitions (id, name, member list) persisted locally per account so
your groups are still there next time you open Anvegis. This is metadata
only (who's in the group) - actual group MESSAGES go through HistoryStore
like any other conversation, encrypted at rest the same way.

There is no group encryption key anywhere. A "group" here is just an
address book entry: when you send a group message, Anvegis sends it
separately over each member's own existing pairwise encrypted channel
(the same ML-KEM + AES-256-GCM session used for 1:1 chat). This avoids
ever needing to distribute/rotate a shared group secret, at the cost of
doing one encryption+send per member instead of one - which is the
unavoidable, and actually optimal, trade-off for a serverless P2P design:
there is no relay to fan a single transmission out from.
"""

import json
import logging
import math
import os
import threading
import time

from anvegis.domain.ids import new_group_id

from .paths import get_groups_path

log = logging.getLogger(__name__)

MAX_MEMBERS = 1000  # sanity cap on anything received from the network
MAX_FUTURE_S = 86400  # a timestamp from the network may be at most a day ahead of my clock (clock skew);
# otherwise one peer could write "year 3000" into a group and nobody could ever change it again


def _cap(t: float) -> float:
    return min(t, time.time() + MAX_FUTURE_S)

# A group record:
#   {"name": str, "members": [present members, derived],
#    "joined": {member: ts}, "left": {member: ts}, "deleted": bool,
#    "owner": creator, "adm": {member: ts}, "unadm": {member: ts}, "admins": [derived],
#    "name_ts": time of the last rename (the newest name wins everywhere),
#    "icon": base64 JPEG/PNG group photo ("" = none), "icon_ts": time of the last change (newest wins)}
# Admin rights work the same way (latest event per person wins). A group with no admin data at
# all (created by an older version) has no admin concept: everybody may manage it, as before.
# Membership is merged per person, latest event wins (a join after a leave brings them back,
# a leave after a join removes them), so add / remove / leave converge on every device no
# matter who was offline when it happened. ``deleted`` = *I* am no longer in the group; the
# record is kept (hidden) only so my "left" notice can still reach members who were offline.


class GroupStore:
    def __init__(self, my_name: str):
        self.my_name = my_name
        self.path = get_groups_path(my_name)
        self._lock = threading.Lock()
        self.groups = {}
        self.rev = 0  # +1 on every saved change (caches built from group data use it)
        self._load()

    # ---------------- persistence
    def _load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path) as f:
                    self.groups = json.load(f)
            except Exception:
                log.exception("could not read %s", self.path)
                self.groups = {}
        for rec in self.groups.values():  # records written by older versions
            rec.setdefault("joined", {})
            rec.setdefault("left", {})
            rec.setdefault("owner", "")
            rec.setdefault("adm", {})
            rec.setdefault("unadm", {})
            rec.setdefault("name_ts", 0.0)
            rec.setdefault("icon", "")
            rec.setdefault("icon_ts", 0.0)
            for m in rec.get("members", []):
                rec["joined"].setdefault(m, 0)
            self._normalize(rec)

    def _save(self):
        self.rev += 1
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.groups, f)
        os.replace(tmp, self.path)

    def _normalize(self, rec: dict):
        j, gone = rec["joined"], rec["left"]
        names = set(j) | set(gone)
        rec["members"] = sorted(n for n in names if j.get(n, 0) >= gone.get(n, -1) and n in j)
        rec["deleted"] = self.my_name not in rec["members"]
        adm, un, ms = rec.get("adm", {}), rec.get("unadm", {}), rec["members"]
        if not adm and not rec.get("owner"):
            rec["admins"] = list(ms)  # legacy group: no admin concept, everybody manages it
        else:
            ad = [n for n in ms if n in adm and adm[n] >= un.get(n, -1)]
            if not ad and ms:  # nobody left with the role: the longest-standing member takes over
                ad = [min(ms, key=lambda n: (j.get(n, 0), n))]  # (same answer on every device)
            rec["admins"] = sorted(ad)

    @staticmethod
    def _clean_ts(d) -> dict:
        out = {}
        if isinstance(d, dict):
            for k, v in list(d.items())[:MAX_MEMBERS]:
                try:
                    t = float(v)
                except (TypeError, ValueError):
                    continue
                if isinstance(k, str) and k and math.isfinite(t):
                    out[k] = _cap(t)
        return out

    # ---------------- reads
    def get(self, group_id: str):
        """The group if I am in it, else None (groups I left / was removed from are hidden)."""
        with self._lock:
            rec = self.groups.get(group_id)
            return rec if rec and not rec.get("deleted") else None

    def get_any(self, group_id: str):
        """Also returns groups I left (needed to keep telling others about it)."""
        with self._lock:
            return self.groups.get(group_id)

    def list_all(self):
        with self._lock:
            return {g: r for g, r in self.groups.items() if not r.get("deleted")}

    def list_syncable(self):
        """Every record, including the ones I left (their tombstones must still propagate)."""
        with self._lock:
            return dict(self.groups)

    def payload(self, group_id: str) -> dict:
        """What goes over the wire to other members."""
        with self._lock:
            r = self.groups.get(group_id) or {}
            return {
                "group_name": r.get("name", "Group"),
                "members": list(r.get("members", [])),
                "joined": dict(r.get("joined", {})),
                "left": dict(r.get("left", {})),
                "name_ts": r.get("name_ts", 0.0),
                "icon": r.get("icon", ""),
                "icon_ts": r.get("icon_ts", 0.0),
                "owner": r.get("owner", ""),
                "adm": dict(r.get("adm", {})),
                "unadm": dict(r.get("unadm", {})),
            }

    # ---------------- writes
    def create(self, name: str, members: list, my_name: str) -> str:
        group_id = new_group_id()
        now = time.time()
        rec = {
            "name": name,
            "members": [],
            "joined": {m: now for m in set(members) | {my_name}},
            "left": {},
            "name_ts": now,
            "icon": "",
            "icon_ts": 0.0,
            "owner": my_name,  # the creator starts as the (only) admin
            "adm": {my_name: now},
            "unadm": {},
        }
        self._normalize(rec)
        with self._lock:
            self.groups[group_id] = rec
            self._save()
        return group_id

    def merge(
        self,
        group_id: str,
        name: str,
        members: list,
        joined=None,
        left=None,
        owner="",
        adm=None,
        unadm=None,
        name_ts=0.0,
        icon="",
        icon_ts=0.0,
    ) -> bool:
        """Merge membership info received from a peer. True if anything changed."""
        with self._lock:
            rec = self.groups.get(group_id)
            before = json.dumps(rec, sort_keys=True) if rec else None
            new_rec = rec is None
            if new_rec:
                rec = {
                    "name": name or "Group",
                    "members": [],
                    "joined": {},
                    "left": {},
                    "owner": "",
                    "adm": {},
                    "unadm": {},
                    "name_ts": _cap(float(name_ts)) if isinstance(name_ts, (int, float)) and math.isfinite(name_ts) else 0.0,
                    "icon": "",
                    "icon_ts": 0.0,
                }
            j, gone = rec["joined"], rec["left"]
            for m in list(members)[:MAX_MEMBERS]:
                j.setdefault(m, 0)  # older peers send a plain member list
            for m, t in self._clean_ts(joined).items():
                j[m] = max(j.get(m, 0), t)
            for m, t in self._clean_ts(left).items():
                gone[m] = max(gone.get(m, -1), t)
            if isinstance(owner, str) and owner and not rec.get("owner"):
                rec["owner"] = owner[:256]
            for key, src in (("adm", adm), ("unadm", unadm)):
                d = rec.setdefault(key, {})
                for m, t in self._clean_ts(src).items():
                    d[m] = max(d.get(m, -1), t)
            nts = _cap(float(name_ts)) if isinstance(name_ts, (int, float)) and math.isfinite(name_ts) else 0.0
            if name and not new_rec and nts > rec.get("name_ts", 0.0):  # a newer rename wins, a stale invite doesn't
                rec["name"], rec["name_ts"] = name, nts
            its = _cap(float(icon_ts)) if isinstance(icon_ts, (int, float)) and math.isfinite(icon_ts) else 0.0
            if its > rec.get("icon_ts", 0.0):  # the newest group photo (or its removal) wins
                rec["icon"] = icon if isinstance(icon, str) else ""
                rec["icon_ts"] = its
            self._normalize(rec)
            if new_rec and rec["deleted"]:
                return False  # not about me
            if json.dumps(rec, sort_keys=True) == before:
                return False
            self.groups[group_id] = rec
            self._save()
            return True

    def upsert_from_invite(self, group_id: str, name: str, members: list) -> bool:
        return self.merge(group_id, name, members)

    def add_member(self, group_id: str, member: str) -> bool:
        with self._lock:
            rec = self.groups.get(group_id)
            if not rec or rec.get("deleted") or member in rec["members"]:
                return False
            rec["joined"][member] = max(time.time(), rec["left"].get(member, 0) + 0.001)
            self._normalize(rec)
            self._save()
            return True

    def remove_member(self, group_id: str, member: str) -> bool:
        """Mark ``member`` as having left / been removed (also used for myself: leaving)."""
        with self._lock:
            rec = self.groups.get(group_id)
            if not rec or member not in rec["members"]:
                return False
            rec["left"][member] = max(time.time(), rec["joined"].get(member, 0) + 0.001)
            self._normalize(rec)
            self._save()
            return True

    def set_icon(self, group_id: str, icon_b64: str) -> bool:
        """New group photo (base64) or "" to remove it."""
        with self._lock:
            rec = self.groups.get(group_id)
            if not rec or rec.get("deleted") or rec.get("icon", "") == icon_b64:
                return False
            rec["icon"], rec["icon_ts"] = icon_b64, max(time.time(), rec.get("icon_ts", 0.0) + 0.001)
            self._save()
            return True

    def name_taken(self, name: str, exclude: str = "") -> bool:
        """Is there already a group of mine called ``name`` (case-insensitive)?"""
        want = " ".join((name or "").split()).casefold()
        with self._lock:
            return any(
                gid != exclude and not r.get("deleted") and " ".join(r["name"].split()).casefold() == want
                for gid, r in self.groups.items()
            )

    def rename(self, group_id: str, name: str) -> bool:
        with self._lock:
            rec = self.groups.get(group_id)
            if not rec or rec.get("deleted") or rec["name"] == name:
                return False
            rec["name"], rec["name_ts"] = name, max(time.time(), rec.get("name_ts", 0.0) + 0.001)
            self._save()
            return True

    def is_admin(self, group_id: str, name: str) -> bool:
        with self._lock:
            rec = self.groups.get(group_id)
            return bool(rec) and name in rec.get("admins", [])

    def set_admin(self, group_id: str, member: str, flag: bool) -> bool:
        with self._lock:
            rec = self.groups.get(group_id)
            if not rec or rec.get("deleted") or member not in rec["members"]:
                return False
            if not rec["adm"] and not rec.get("owner"):  # legacy group: everybody is an admin today
                rec["adm"] = {m: 0.0 for m in rec["members"]}
            now = time.time()
            if flag:
                if member in rec["admins"]:
                    return False
                rec["adm"][member] = max(now, rec["unadm"].get(member, 0) + 0.001)
            else:
                if member not in rec["admins"]:
                    return False
                rec["unadm"][member] = max(now, rec["adm"].get(member, 0) + 0.001)
            self._normalize(rec)
            self._save()
            return True

    def remove(self, group_id: str):
        """Hard-delete the record locally (no notice is kept)."""
        with self._lock:
            if group_id in self.groups:
                del self.groups[group_id]
                self._save()
