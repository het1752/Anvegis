"""Groups: create / invite / leave. Group messages ride each member's pairwise link.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import json
import logging
import os
import time

from anvegis.domain.ids import group_history_key, is_valid_group_id
from anvegis.domain.images import clean_image_b64
from anvegis.domain.names import neutralize_markup
from anvegis.protocol.messages import (
    MSG_GROUP_INVITE,
)

log = logging.getLogger(__name__)


class GroupMixin:
    """Groups: create / invite / leave. Group messages ride each member's pairwise link."""

    GROUP_NAME_MAX = 48
    GROUP_UPDATE_REPEAT_S = 120.0  # an unchanged group update is repeated on a link at most this often (a peer that could not use it yet gets another chance)

    def check_group_name(self, name: str, exclude: str = "") -> str:
        """ "" if ``name`` is fine for a group of mine, else the reason it is not."""
        name = " ".join((name or "").split())
        if not name:
            return "Give the group a name."
        if len(name) > self.GROUP_NAME_MAX:
            return f"The group name can be at most {self.GROUP_NAME_MAX} characters."
        if self.groups.name_taken(name, exclude):
            return f"You already have a group called '{name}'. Choose a different name."
        return ""

    def create_group(self, name: str, members: list) -> str:
        """Create a group. Returns its id, or "" if the name is empty / already used by another group."""
        name = " ".join((name or "").split())
        if self.check_group_name(name):
            return ""
        gid = self.groups.create(name, members, self.my_name)
        info = self.groups.get(gid)
        self._announce_group(gid, info["members"])
        return gid

    def _group_wire(self, gid: str) -> tuple:
        """``(version, payload dict, serialized bytes)`` of a group as it goes over the wire.  It is built once and
        reused until the group, the set of contacts or a contact's key changes: sending a message used to rebuild
        it for every member (members x members x contacts work); now it is built once per change."""
        version = (self.groups.rev, self.buddies.epoch, self.trust.rev, self._pub_epoch)
        with self._gp_lock:
            hit = self._gp_cache.get(gid)
        if hit is not None and hit[0] == version:
            return hit
        payload = self._build_group_payload(gid)
        hit = (version, payload, json.dumps(payload).encode("utf-8"))
        with self._gp_lock:
            if len(self._gp_cache) > 2048:
                self._gp_cache.clear()
            self._gp_cache[gid] = hit
        return hit

    def _group_payload(self, gid: str) -> dict:
        return self._group_wire(gid)[1]

    def _send_group_update(self, link, gid: str, force: bool = True) -> bool:
        """Send the current group update on ``link``.  With ``force=False`` it is skipped when the peer already got
        this exact version on this link (the update does not need to be repeated before every message)."""
        version, _payload, raw = self._group_wire(gid)
        prev = link.group_sent.get(gid)
        if not force and prev is not None and prev[0] == version and time.time() - prev[1] < self.GROUP_UPDATE_REPEAT_S:
            return True
        try:
            link.send(MSG_GROUP_INVITE, raw)
        except OSError:
            return False
        link.group_sent[gid] = (version, time.time())
        return True

    def _build_group_payload(self, gid: str) -> dict:
        """The group as it goes over the wire.  Members are written as account names (plus ``#TAG`` of their
        key where another person of the same name is known), because a handle is only meaningful on this device."""
        p = self.groups.payload(gid)
        wire = self.member_wire_id
        for key in ("joined", "left", "adm", "unadm"):
            p[key] = {wire(m): t for m, t in p[key].items()}
        p["members"] = [wire(m) for m in p["members"]]
        p["owner"] = wire(p["owner"]) if p["owner"] else ""
        return {"group_id": gid, **p}

    def _localize_group_info(self, info: dict, sender: str) -> dict:
        """A received group update with every member id turned into one of MY contact handles; members that
        cannot be told apart from another person of the same name are left out."""

        def one(wire_id):
            return self.member_handle_from_wire(wire_id, sender) if isinstance(wire_id, str) else None

        def mapping(m):
            out: dict = {}
            for k, v in (m or {}).items() if isinstance(m, dict) else ():
                h = one(k)
                if h is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
                    out[h] = max(out.get(h, v), v)
            return out

        members: list = []
        for w in info.get("members") or []:
            h = one(w)
            if h is not None and h not in members:
                members.append(h)
        owner = one(str(info.get("owner") or "")) if info.get("owner") else None
        return {
            **info,
            "members": members,
            "joined": mapping(info.get("joined")),
            "left": mapping(info.get("left")),
            "adm": mapping(info.get("adm")),
            "unadm": mapping(info.get("unadm")),
            "owner": owner or "",
        }

    def _announce_group(self, gid: str, recipients):
        """Send the current membership of ``gid`` to ``recipients`` (offline ones get it on link-up)."""
        for m in recipients:
            if m != self.my_name:
                self._pool.submit(self._send_group_invite, m, gid, key=("invite", m, gid))

    def add_group_member(self, group_id: str, new_member: str) -> bool:
        info = self.groups.get(group_id)
        if not info or not self.groups.is_admin(group_id, self.my_name):
            return False  # only admins add people
        if new_member in info["members"]:
            return True
        self.groups.add_member(group_id, new_member)
        self._announce_group(group_id, self.groups.get(group_id)["members"])
        self.bridge.group_render_needed.emit(group_id)
        return True

    def remove_group_member(self, group_id: str, member: str) -> bool:
        """Remove someone from the group for everybody (they are told too)."""
        info = self.groups.get(group_id)
        if not info or member == self.my_name or member not in info["members"]:
            return False
        if not self.groups.is_admin(group_id, self.my_name):
            return False  # only admins remove people
        self.groups.remove_member(group_id, member)
        # everyone still in + the person who was removed
        self._announce_group(group_id, list(self.groups.get(group_id)["members"]) + [member])
        self.bridge.group_render_needed.emit(group_id)
        return True

    def set_group_admin(self, group_id: str, member: str, make_admin: bool) -> bool:
        """Give / take the admin role (admins only; you cannot take it from yourself or the creator)."""
        info = self.groups.get(group_id)
        if not info or not self.groups.is_admin(group_id, self.my_name) or member not in info["members"]:
            return False
        if not make_admin and (member == self.my_name or member == info.get("owner")):
            return False
        if not self.groups.set_admin(group_id, member, make_admin):
            return False
        self._announce_group(group_id, self.groups.get(group_id)["members"])
        self.bridge.group_render_needed.emit(group_id)
        return True

    def rename_group(self, group_id: str, new_name: str):
        """Rename a group for everybody (admins only; the name must be unique among my groups).
        Returns ``(ok, message)``."""
        info = self.groups.get(group_id)
        if not info:
            return False, "This group no longer exists."
        if not self.groups.is_admin(group_id, self.my_name):
            return False, "Only group admins can rename the group."
        new_name = " ".join((new_name or "").split())
        if new_name == info["name"]:
            return True, ""
        why = self.check_group_name(new_name, exclude=group_id)
        if why:
            return False, why
        self.groups.rename(group_id, new_name)
        self._announce_group(group_id, self.groups.get(group_id)["members"])
        self.bridge.group_render_needed.emit(group_id)
        return True, ""

    def set_group_icon(self, group_id: str, icon_b64: str):
        """New group photo for everybody (admins only); ``""`` removes it. Returns ``(ok, message)``."""
        info = self.groups.get(group_id)
        if not info:
            return False, "This group no longer exists."
        if not self.groups.is_admin(group_id, self.my_name):
            return False, "Only group admins can change the group photo."
        if icon_b64 and not clean_image_b64(icon_b64, self.cfg.limits.avatar_max_bytes):
            return False, "That picture is not usable (it must be a small JPEG or PNG)."
        if self.groups.set_icon(group_id, icon_b64):
            self._announce_group(group_id, self.groups.get(group_id)["members"])
            self.bridge.group_render_needed.emit(group_id)
        return True, ""

    def can_manage_group(self, group_id: str) -> bool:
        return self.groups.is_admin(group_id, self.my_name)

    def leave_group(self, group_id: str):
        """Leave for real: every other member is told (offline ones when they next connect)."""
        info = self.groups.get(group_id)
        if not info:
            return
        others = [m for m in info["members"] if m != self.my_name]
        self.groups.remove_member(group_id, self.my_name)
        self._announce_group(group_id, others)

    def sync_groups_with(self, name: str):
        """Send ``name`` the membership of every group we share with them (or that they left /
        were removed from) so everything converges after being offline. Both sides do this on
        every link-up and the receiver merges."""
        with self.active_lock:
            link = self.active.get(name)
        if not link or link.dead:
            return
        for gid, g in self.groups.list_syncable().items():
            if name in g["members"] or name in g.get("left", {}):
                self._send_group_update(link, gid, force=True)

    def _send_group_invite(self, member: str, group_id: str, info: dict = None):
        if not self.open_chat(member, quiet=True):
            return  # offline: sync_groups_with() delivers it when they come back
        with self.active_lock:
            link = self.active.get(member)
        if link:
            self._send_group_update(link, group_id, force=True)

    def _valid_names(self, mapping) -> dict:
        """``{name: timestamp}`` of a group update, without names that are not acceptable."""
        return {k: v for k, v in (mapping or {}).items() if self._valid_member_name(str(k))}

    @staticmethod
    def _ts(value) -> float:
        return float(value) if isinstance(value, (int, float)) else 0.0

    def _merge_group_update(self, gid: str, info: dict, members: list, joined: dict, left: dict) -> bool:
        """Fold a received group update into the local group. True if anything changed."""
        owner = str(info.get("owner") or "")
        return self.groups.merge(
            gid,
            neutralize_markup(str(info.get("group_name") or "Group")[: self.GROUP_NAME_MAX]),
            members,
            joined,
            left,
            owner if self._valid_member_name(owner) else "",
            self._valid_names(info.get("adm")),
            self._valid_names(info.get("unadm")),
            self._ts(info.get("name_ts")),
            clean_image_b64(info.get("icon"), self.cfg.limits.avatar_max_bytes),
            self._ts(info.get("icon_ts")),
        )

    def _on_group_invite(self, sender: str, info: dict):
        if self.is_blocked(sender):
            return
        gid = str(info.get("group_id") or "")
        info = self._localize_group_info(info, sender)  # member ids on the wire -> my contact handles
        members = [str(m) for m in (info.get("members") or []) if self._valid_member_name(str(m))]
        joined, left = self._valid_names(info.get("joined")), self._valid_names(info.get("left"))
        if not is_valid_group_id(gid) or not (members or left):
            return
        existing = self.groups.get_any(gid)
        if existing is None and self.my_name not in members:
            return  # not about a group I am (or was) part of
        # ---- who may change this group? (the sender is authenticated, but that alone gives no rights)
        if existing is None:
            if not self._may_start_group(sender, members, joined, info):
                return
            if len(self.groups.list_syncable()) >= self.MAX_GROUPS:
                return
        elif sender not in existing.get("members", []):
            return  # outsiders (and people who were removed) cannot change a group
        elif sender not in existing.get("admins", []):
            # a plain member can only announce that THEY themselves left; nothing else is taken from them
            if sender not in left:
                return
            info, members, joined, left = {"group_id": gid}, [], {}, {sender: left[sender]}
        was_in = self.groups.get(gid) is not None
        if not self._merge_group_update(gid, info, members, joined, left):
            return
        g = self.groups.get(gid)
        if g is None:  # I was removed (or left on another device)
            if was_in:
                self.bridge.group_invited.emit(gid, str((existing or {}).get("name", "Group")), [], sender)
            return
        self._announce_group_members(gid, g, sender)

    def _announce_group_members(self, gid: str, g: dict, sender: str) -> None:
        others = [m for m in g["members"] if m != self.my_name]
        for m in others:  # show every member (offline) in the roster even if never seen yet
            with self.buddies_lock:
                self.buddies.setdefault(m, self._blank_buddy())
        self.bridge.group_invited.emit(gid, g["name"], g["members"], sender)
        self.bridge.buddy_updated.emit()
        for m in others:  # new members may owe us / be owed pending group messages
            self._schedule_flush(m)

    MAX_GROUPS = 1000  # groups I keep (incl. ones I left); a stranger cannot make me store more

    def _valid_member_name(self, name: str) -> bool:
        """A member of a group as I store it: me, or one of my contact handles."""
        return name == self.my_name or self._valid_handle(name)

    def _may_start_group(self, sender: str, members: list, joined: dict, info: dict) -> bool:
        """A group I have never heard of: whoever announces it must belong to it and run it (the owner, or an
        admin it names; a group without any admin data is an old-style group everybody manages)."""
        if sender not in members and sender not in joined:
            return False
        owner = str(info.get("owner") or "")
        adm, unadm = self._valid_names(info.get("adm")), self._valid_names(info.get("unadm"))
        if not owner and not adm:
            return True
        return sender == owner or (sender in adm and adm[sender] >= unadm.get(sender, -1))

    def _migrate_legacy_group_history_files(self):
        try:
            existing = set(os.listdir(self.history.dir))
        except OSError:
            return
        for gid in self.groups.list_all():
            stray = f"group{gid}.dat"
            if stray not in existing:
                continue
            src = os.path.join(self.history.dir, stray)
            dst = self.history._path_for(group_history_key(gid))
            try:
                if not os.path.exists(dst):
                    os.replace(src, dst)
                else:
                    os.remove(src)
            except OSError:
                pass
