# Security

Anvegis is a serverless chat for a **trusted local network** (an office, a home). It is experimental and has not had an
independent security audit. Please do not use it where lives or large sums depend on it.

## What is protected
* Everything between two computers: ML-KEM-768 key exchange, ML-DSA-65 signatures over the whole handshake,
  AES-256-GCM with a counter nonce and replay protection.
* Chat history on disk (AES-256-GCM, one encrypted row per message in `history.db`; the row is bound to its chat and message id). The chat key (contact name / group id), message id and message order are NOT encrypted. Identity and history keys are encrypted too when **app lock** is on.
* Contacts are pinned to their identity key; a different key is refused and shown as a warning.

## What is NOT protected (known limits)
* Trust on first use: the first key seen for a name is trusted. Compare fingerprints (128-bit) for important contacts.
* A person is identified by their name (shown with a short key tag, `Alice #A3F9C1`, to tell two people with the same
  name apart; the tag is only a visual cue). Look-alike names from other alphabets are not detected.
* Without app lock the key files are plain files protected only by the operating system (mode 600 on Linux / macOS).
  On Windows the default data folder is inside Documents, which may be synced to the cloud.
* Files from any peer are saved without asking by default (up to the size limit set in Settings, default 50 GB).
  Switching on "Ask me before saving a file" in Settings > General makes each one wait for Accept / Decline.
* A text message is at most 65,536 characters (like WhatsApp); longer ones are not sent and are ignored when received.
* Pictures (previews, profile and group photos, wallpapers) are decoded only if they are real PNG or JPEG data of
  at most 7 MB and 64 megapixels; the format is detected from the file contents, not the name.
* UDP discovery announcements are not signed; they can be spoofed to hide or misdirect a contact (never to read or
  alter messages).
* Cross-subnet discovery : NOTHING is sent to other networks by default; the user adds the
  private networks / addresses he wants to reach (`reach_networks` in his preferences). Every entry is validated
  (private IPv4 only - 10/8, 172.16/12 -, at most a /16, at most 16 entries, no hostnames / IPv6 / public /
  loopback / link-local / multicast) when typed, when the file is loaded and before use, so a hand-edited preferences
  file cannot aim packets elsewhere. That list is the only gate: tiny unsigned UDP probes go only inside it, a probe is
  answered with the (unsigned, public) announcement only when it comes from the own subnet or the list (so a forged
  probe from another network gets no answer), and addresses shared by a contact (`MSG_PEERS`) are hints only: each is
  probed once only if it is inside the list, they are length- and count-limited and accepted at most every 5 s per
  contact. A hint, probe or heartbeat can never change who somebody is - that is decided only by the key in the signed
  handshake. An announcement that carries no identity key can create at most 3 new contacts per sending address (2.5.1), so a junk-name flood
  from one host cannot fill the contact list. \"Connect to IP\" is trust on first use like any first contact: compare fingerprints. The search is visible
  to network monitoring; remove the networks or switch it off where scanning is not allowed.
* A group change is accepted only from an admin the receiver knows about.
* A history file that cannot be decrypted (damaged, or wrong key restored) is moved aside as `*.corrupt-<time>`, never
  overwritten. Reply quotes are always shown from the local copy of the quoted message.
* While Anvegis runs, keys are in memory. Anvegis uses PyQt5 / Qt 5.15, which no longer receives upstream security fixes.
