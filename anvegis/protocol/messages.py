"""Protocol constants. These define the wire format and are NOT configurable.

Anything tunable (ports, timeouts, sizes...) lives in :mod:`anvegis.config.settings`.
"""

PROTOCOL_MAGIC = "ANVEGIS3"  # discovery packets without this are ignored; bump on incompatible changes
HANDSHAKE_VERSION = 3  # v3 = HKDF directional keys + transcript-bound signatures + 3-message handshake

# --- message types carried inside an encrypted chat link -------------------
MSG_TEXT = 1
MSG_FILE_META = 2
MSG_FILE_CHUNK = 3
MSG_FILE_END = 4
MSG_GROUP_TEXT = 5
MSG_GROUP_INVITE = 6
MSG_READ_RECEIPT = 7
MSG_FILE_ACK = 8
MSG_PING = 9
MSG_DELIVERED = 10  # receiver -> sender: "stored + SHA-256 verified"
MSG_PRESENCE = 11  # status emoji / text pushed instantly
MSG_PROFILE = 12  # full name / DOB / bio
MSG_TYPING = 13
MSG_FILE_CHUNK_ACK = 14  # per-chunk verdict (index + ok flag)
MSG_FILE_ACCEPT = 15  # receiver ready / refuses the file
MSG_EDIT = 16  # sender -> receiver: new text for one of the sender's own messages
MSG_DELETE = 17  # sender -> receiver: "delete for everyone" of one of the sender's own messages
MSG_REACT = 18  # a reaction (emoji, or "" = remove) on a message
MSG_PIN = 19  # pin / unpin a message in a chat
MSG_CHAT_SETTING = 20  # disappearing-messages timer of a chat (newest change wins)
MSG_CHAIN_REQ = 21  # (handshake, encrypted) "I trust one of these keys of yours: send me the rotations since"
MSG_CHAIN_HOPS = 22  # (handshake, encrypted) a batch of signed rotations, answering MSG_CHAIN_REQ
MSG_DIR_REQ = 24  # "send me the next page of the online addresses you know" (only answered by a peer that serves a directory)
MSG_DIR_REPLY = 25  # a page of addresses (hints, like MSG_PEERS) + where the next page starts
MSG_PEERS = 23  # peer hints: IP addresses of other people I know + my own ports, so networks behind routers join up

# --- file chunk frame layout:  index(4, big-endian) | sha256(32) | data ----
CHUNK_INDEX_BYTES = 4
SHA256_BYTES = 32
CHUNK_HEADER_BYTES = CHUNK_INDEX_BYTES + SHA256_BYTES

# --- UDP discovery ---------------------------------------------------------
MAX_DATAGRAM_BYTES = 65536  # largest UDP datagram we read
