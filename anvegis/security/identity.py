"""
Persistent ML-DSA-65 identity per account name, used to SIGN the ephemeral
ML-KEM public key during every chat handshake. This is what stops someone
on the LAN from just answering at "Bob's IP:port" and being trusted as Bob
- they'd need Bob's private identity key to produce a valid signature.

ROTATION MODEL (key continuity, like SSH host key rotation):
  - Each identity key is used for ANVEGIS_IDENTITY_ROTATE_AFTER_DAYS, then a new
    keypair is generated automatically on startup.
  - The NEW key is signed by the OLD private key before the old key is
    discarded. This "continuity signature" is broadcast alongside the new
    public key for ANVEGIS_IDENTITY_GRACE_DAYS after rotation.
  - Anyone who already trusted the old key can verify the continuity
    signature and automatically carry their trust forward to the new key,
    without falling back to blind trust-on-first-use.
  - Anyone meeting you for the first time during the grace window just
    trusts the new key directly (normal TOFU), same as meeting you for
    the first time ever.

This is intentionally NOT a PKI / certificate authority - there's no
central trust root, by design, to match a simple internal-LAN tool. It
only raises the bar from "zero authentication" to "TOFU + continuity",
which is the same model SSH has used successfully for decades.
"""

import json
import os
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa

from anvegis.config.settings import Settings, get_settings
from anvegis.domain.fingerprint import fingerprint_of
from anvegis.storage.paths import get_identity_dir, write_private

SECONDS_PER_DAY = 86400
MAX_CHAIN_SENT = 4  # newest rotations offered INLINE in the handshake (small frame, no extra round trip);
# a friend who needs more asks for the rest over the encrypted link (see crypto.sync_rotation_chain) - no limit


class Identity:
    """Manages this account's own long-term signing key, including
    automatic rotation. Call rotate_if_due() once at startup."""

    def __init__(self, my_name: str, settings: Settings | None = None, vault=None):
        sec = (settings or get_settings()).security
        # with app lock on, the private key lives (encrypted) in the vault instead of identity.key
        self._vault = vault if (vault is not None and vault.enabled) else None
        self._rotate_after_days = sec.identity_rotate_after_days
        self._grace_period_days = sec.identity_grace_period_days
        self.dir = get_identity_dir(my_name)
        self.meta_path = os.path.join(self.dir, "identity.json")
        self.key_path = os.path.join(self.dir, "identity.key")
        self._priv = None
        self._meta = {}
        self._load_or_create()

    def _load_or_create(self):
        if self._vault is not None:
            seed = self._vault.get("identity_seed")
            if seed and os.path.exists(self.meta_path):
                self._priv = mldsa.MLDSA65PrivateKey.from_seed_bytes(seed)
                with open(self.meta_path) as f:
                    self._meta = json.load(f)
            else:
                self._generate_fresh(continuity_sig=None, continuity_old_pub=None)
            return
        if os.path.exists(self.key_path) and os.path.exists(self.meta_path):
            with open(self.key_path, "rb") as f:
                raw = f.read()
            self._priv = mldsa.MLDSA65PrivateKey.from_seed_bytes(raw)
            with open(self.meta_path) as f:
                self._meta = json.load(f)
        else:
            self._generate_fresh(continuity_sig=None, continuity_old_pub=None)

    def _generate_fresh(self, continuity_sig, continuity_old_pub):
        self._priv = mldsa.MLDSA65PrivateKey.generate()
        self._meta = {
            "created": time.time(),
            "continuity_sig": continuity_sig.hex() if continuity_sig else None,
            "continuity_old_pub": continuity_old_pub.hex() if continuity_old_pub else None,
            "chain": [],
        }
        self._save()

    def _chain(self) -> list:
        """Every remembered rotation, oldest first: ``[{"old_pub": hex, "sig": hex}, ...]``.  Identities made by
        older versions only knew the last one."""
        chain = self._meta.get("chain")
        if isinstance(chain, list):
            return chain
        sig, old = self._meta.get("continuity_sig"), self._meta.get("continuity_old_pub")
        return [{"old_pub": old, "sig": sig}] if sig and old else []

    def _save(self):
        if self._vault is not None:
            self._vault.set("identity_seed", self._priv.private_bytes_raw())
        else:
            write_private(self.key_path, self._priv.private_bytes_raw())
        write_private(self.meta_path, json.dumps(self._meta).encode("utf-8"))

    # ---- app lock hooks -----------------------------------------------------
    def seed_bytes(self) -> bytes:
        return self._priv.private_bytes_raw()

    def attach_vault(self, vault) -> None:
        """App lock was just switched on: from now on the key is saved in the vault, and the plain file is wiped."""
        from .vault import shred_file

        self._vault = vault
        shred_file(self.key_path)

    def detach_vault(self) -> None:
        """App lock was just switched off: write the key back as a plain file."""
        self._vault = None
        write_private(self.key_path, self._priv.private_bytes_raw())

    def rotate_if_due(self) -> bool:
        """Returns True if a rotation happened."""
        age_days = (time.time() - self._meta.get("created", time.time())) / SECONDS_PER_DAY
        if age_days < self._rotate_after_days:
            return False
        old_priv = self._priv
        old_pub_bytes = old_priv.public_key().public_bytes_raw()
        new_priv = mldsa.MLDSA65PrivateKey.generate()
        new_pub_bytes = new_priv.public_key().public_bytes_raw()
        continuity_sig = old_priv.sign(new_pub_bytes)
        self._priv = new_priv
        chain = self._chain() + [{"old_pub": old_pub_bytes.hex(), "sig": continuity_sig.hex()}]
        self._meta = {
            "created": time.time(),
            "continuity_sig": continuity_sig.hex(),
            "continuity_old_pub": old_pub_bytes.hex(),
            "chain": chain,  # EVERY rotation is kept: a friend who was away for any number of rotations can follow them
        }
        self._save()
        return True

    def public_key_bytes(self) -> bytes:
        return self._priv.public_key().public_bytes_raw()

    def sign(self, data: bytes) -> bytes:
        return self._priv.sign(data)

    def continuity_record(self):
        """Returns (sig_bytes, old_pub_bytes) if still within the grace
        period since the last rotation, else (None, None)."""
        age_days = (time.time() - self._meta.get("created", time.time())) / SECONDS_PER_DAY
        if age_days > self._grace_period_days:
            return None, None
        sig_hex = self._meta.get("continuity_sig")
        old_pub_hex = self._meta.get("continuity_old_pub")
        if not sig_hex or not old_pub_hex:
            return None, None
        return bytes.fromhex(sig_hex), bytes.fromhex(old_pub_hex)

    def continuity_chain(self, max_hops: int = MAX_CHAIN_SENT) -> list:
        """The newest ``max_hops`` rotations as ``[(old_pub, signature), ...]``, OLDEST first (each signature is
        made by ``old_pub`` over the next key in the list; the last one signs the current key).  Not limited by
        the grace period: somebody who was away for a while needs the whole way."""
        out = []
        for hop in self._chain()[-max_hops:]:
            try:
                out.append((bytes.fromhex(hop["old_pub"]), bytes.fromhex(hop["sig"])))
            except (KeyError, TypeError, ValueError):
                out.clear()  # damaged record: offer nothing rather than a broken chain
        return out

    def chain_from(self, known_ids: set, id_of) -> list:
        """The rotations a friend needs who still trusts one of the keys whose short ids are in ``known_ids``:
        ``[(old_pub, signature), ...]`` oldest first, starting at the NEWEST such key (the shortest way), or ``[]``
        if none of them is in my history.  ``id_of`` maps a public key to its short id."""
        hops = []
        for hop in self._chain():
            try:
                hops.append((bytes.fromhex(hop["old_pub"]), bytes.fromhex(hop["sig"])))
            except (KeyError, TypeError, ValueError):
                return []  # damaged record: offer nothing rather than a broken chain
        for i in range(len(hops) - 1, -1, -1):  # newest first: stop at the first match
            if id_of(hops[i][0]) in known_ids:
                return hops[i:]
        return []

    def fingerprint(self) -> str:
        """Short human-checkable fingerprint of the current public key,
        e.g. to read out over a phone call to confirm identity out-of-band."""
        return fingerprint_of(self.public_key_bytes())


def verify_signature(pub_bytes: bytes, signature: bytes, data: bytes) -> bool:
    try:
        pub = mldsa.MLDSA65PublicKey.from_public_bytes(pub_bytes)
        pub.verify(signature, data)
        return True
    except (InvalidSignature, ValueError):
        return False
