# Anvegis

Anvegis is a desktop chat and file-sharing application for a local network (LAN). It needs no server, no
internet connection and no account. Every computer running Anvegis finds the others on the same network -
and, also on other subnets behind routers of the same private network (a big office with
several LANs / VLANs) once you add those networks yourself (nothing is searched by default) -
automatically, and all messages and files are encrypted with post-quantum cryptography before they leave
your computer.

Developed and built by Het Patel.


## Contents

1. What you can do with Anvegis
2. Requirements
3. Installation and first start
4. The full flow, step by step
5. Running several copies on one computer
6. Configuration with the .env file
7. Where Anvegis keeps your data
8. Backup and restore
9. How it works inside
10. Security: what is protected and what is not
11. Troubleshooting
12. Command line options
13. What is inside this folder, file by file
14. License


## 1. What you can do with Anvegis

Chatting
- One-to-one chats and group chats, with live typing indicators.
- Message status like on WhatsApp: a clock while the message has not been sent to anybody, one tick when it
  has been sent, two ticks when it has been delivered, and two sky-blue ticks when it has been read. In a
  group, double ticks mean every member has received it, and blue ticks mean every member has read it.
- Messages wait in an outbox when the other person is offline and are sent automatically when they are back.
- Reply to a message (the quoted message is shown above your reply, always taken from your own copy of the chat,
  never from what the sender claims it said).
- Edit your own messages (within a time limit, 15 minutes by default) and delete messages, either only on your
  device or for everyone.
- Forward a message to other chats and groups.
- React to a message with one of six emoji. Click a reaction under a message to switch your own on or off.
- Pin one message per chat. Star messages to keep them in one list.
- Mention people in a group with @name. Mentioned people are notified even when the group is muted.
- Search inside one chat (Ctrl+F) or across all chats and groups (Ctrl+Shift+F).
- Drafts: a half-written message is kept for every chat and shown in the lists as "Draft".
- Disappearing messages: new messages in a chat vanish after 1 hour, 1 day or 7 days. Starred messages are kept.

Files and pictures
- Send files by drag and drop, by the attach button, or by pasting with Ctrl+V (a screenshot or copied files).
- Every file is sent in verified chunks (SHA-256 per chunk, with automatic re-send of damaged chunks) and the
  whole file is verified again at the end.
- PNG and JPEG pictures (up to 7 MB) are shown as a preview inside the chat. Click a picture for the full-size viewer.
  Other picture types (GIF, BMP, WebP ...) arrive as ordinary files, with no preview.
- Files and pictures can be sent to a whole group. Members who are offline receive them when they are back.

Groups
- The person who creates a group is its first admin. Admins can add and remove members, make other people
  admins (any number of admins is allowed), rename the group and set the group photo. Anyone can leave.
- Group names must be unique on your device. Every group gets its own colour and symbol, or a photo.

People and privacy
- Profile with full name, date of birth, bio and a photo. Status: Online, Away or Not available. Offline is
  shown automatically when a person has closed Anvegis.
- Block a person: they cannot connect to you and nothing from them reaches you.
- Mute a chat or group (1 hour, 8 hours, 1 week, always) and use Do not disturb to silence everything for a while.
- Voice messages: press the microphone button in a chat or group, speak, and press "Stop and send" (up to
  5 minutes). The receiver gets an inline player with play/pause and a seek bar. A voice message travels like
  a file (same encrypted channel, checked in chunks), so for a single person they can only be sent while that
  person is online.
- Optional app lock (Settings > App lock): protect Anvegis with a PIN or passphrase of 8 to 15 characters. See section 10.

Look and feel
- Dark (Graphite) and light (Paper) themes. The look is deliberately plain: flat colours, square corners, one
  green accent colour, and a different font for each job (Tahoma for the interface, Trebuchet MS for titles,
  Calibri for message text, Consolas for fingerprints and keys; other systems use the closest fallback).
- For every chat you can choose the colour of your own bubbles and a wallpaper (a preset or your own PNG / JPEG picture, up to 7 MB).
  This is only visible to you.
- System tray icon with notifications, unread counters on every list and tab, and a simple start-up screen.

Safety
- Backup and restore of your chats, groups, contacts and identity key into one password-protected file.
- Optional app lock with a PIN, per account. "Lock now" (Ctrl+L, or the tray menu) hides every window until the
  PIN is entered.


## 2. Requirements

- A computer running Windows, Linux or macOS.
- Python 3.10 or newer (Anvegis was developed and tested with Python 3.12).
- The two Python packages listed in requirements.txt: PyQt5 (the user interface) and cryptography (the
  encryption).
- All computers must be on the same local network (same Wi-Fi or same cable network).


## 3. Installation and first start

1. Extract the zip file. You get one folder with the same name as the zip file. Open a terminal (Command
   Prompt or PowerShell on Windows) inside that folder.

2. Create a virtual environment (recommended, done once):

       python -m venv venv

3. Activate it.

   Windows (Command Prompt):

       venv\Scripts\activate

   Windows (PowerShell):

       venv\Scripts\Activate.ps1

   Linux and macOS:

       source venv/bin/activate

4. Install the required packages (once):

       pip install -r requirements.txt

5. Start Anvegis:

       python main.py

On Linux you may also use `python3` instead of `python`. If PowerShell says that running scripts is disabled,
run `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` once, or use Command Prompt.

Do the same on every computer that should take part. (If you got this project from GitHub, copy .env.example
to .env first: Anvegis reads all its settings from .env.) After that, they find each other automatically.


## 4. The full flow, step by step

### 4.1 Start-up screen
When Anvegis starts it shows a simple start-up screen for a moment. You can click it or press any
key to skip it. How long it stays is set by ANVEGIS_SPLASH_SECONDS in the .env file (0 turns it off).

### 4.2 Welcome screen
On the first start Anvegis asks for the name other people will see (for example "alice"). The name is remembered
and offered again next time. If you already have a backup file, use "Restore from a backup" on this screen.
Your IP address and ports are detected automatically, nothing needs to be typed.

### 4.3 Main window
The main window has three tabs at the bottom:
- Contacts: everybody Anvegis has seen on the network. Each row shows the photo, name, time and preview of the
  last message, the unread count and the status (Online, Away, Not available, or "last seen ...").
- Chats: all conversations (people and groups) with the latest message first.
- Groups: your groups, with the member count, how many are online and the unread count.

The buttons at the top are: Starred messages, Search all messages, Do not disturb, and Settings. Click your
own card to edit your profile. The bottom line shows your IP address and the ports in use.

### 4.4 Finding people
Nothing to do. Every copy of Anvegis announces itself on the network every few seconds and listens for the
others. When somebody new appears they show up in Contacts within a moment and a secure connection is opened
automatically. A person who closes Anvegis is shown as offline right away.

People on other subnets (behind a router, for example 10.20.3.x and 10.20.7.x) are found too, as long as the
two networks can reach each other (a ping between the two computers works). Broadcasts never cross a router, so
Anvegis also sends tiny direct packets, shares the addresses of the people it knows over the encrypted links and
remembers addresses between runs. There is no server and no admin: every computer does the same. After start-up
the search runs in the background (only the networks you added in Settings > Network,
which both sides must add). People that a contact knows inside those networks are shared with you automatically. See "Reaching other subnets" in section 9 and the ANVEGIS_PROBE_* settings.

### 4.5 Chatting
Click a contact to open the chat window. Type and press Enter to send (Shift+Enter makes a new line).
Right-click a message to see everything you can do with it: reply, message info, copy, edit, react,
forward, star, pin, delete for me, delete for everyone.

The buttons above the message box are: emoji, search in this chat, mute, theme and wallpaper, disappearing
messages, attach a file, open the received-files folder, and clear the chat (only on your device).

"Message info" shows when a message was sent, delivered and read, and that its SHA-256 check passed. In a
group it lists who has read it, who has received it but not read it, and who has not received it yet.

A text message can be up to 65,536 characters long (the same as WhatsApp). The message box stops at that limit.

### 4.6 Groups
Press "Create group", choose a name and tick the people to add. Inside a group window the buttons are Add,
Remove, Admins, Rename, Photo and Leave (the first five are for admins only). Typing "@" offers the members
so you can mention somebody.

### 4.7 Files and pictures
Drag files into a chat or group window, use the attach button, or press Ctrl+V after copying a picture or
files. A picture shows a preview first, so you can check it before sending. Received files are saved in the
"Received Files" folder (you can change the folder in Settings, General) and the folder button opens it.

### 4.8 Settings
- Profile: photo (PNG or JPEG, at most 7 MB), full name, date of birth, bio, status and your security fingerprint.
- Network: your IP address and the chat and file ports.
- General: theme (Graphite or Paper), notifications, the folder for received files, whether Anvegis saves incoming
  files automatically (the default) or asks first (Accept / Decline; if nobody answers within 90 seconds the file stays queued on the sender's side and is offered again later; Decline is final),
  and the largest file you accept from anybody (default 50 GB; bigger files are refused automatically).
- Backup: create or restore a backup.


## 5. Running several copies on one computer

You can start several copies on one computer to try Anvegis alone. Open one terminal per copy and use a
different name for each:

    python main.py --name alice
    python main.py --name bob

Every copy needs its own name. If a port is already used by another copy, Anvegis picks the next free one by
itself and tells you in the status bar. The copies find each other like computers on a network would.


## 6. Configuration with the .env file

The file named .env in the main folder holds every setting of Anvegis. Each setting is on its own line with a
short explanation above it and its allowed range. The program has no built-in defaults: every value is read
from this file, and Anvegis refuses to start (with a message that names the missing lines) if an ANVEGIS_ line is
missing or a value is out of range. To change a setting, edit the value after the =, save the file and start
Anvegis again. Only ANVEGIS_DATA_DIR may be empty (empty = the usual folder). Lines that start with
# are explanations only. Example:

    ANVEGIS_SPLASH_SECONDS=6

Some useful settings:
- ANVEGIS_SPLASH_SECONDS: how long the start-up screen is shown (1.5 as shipped, 0 = off).
- ANVEGIS_CHAT_PORT and ANVEGIS_FILE_PORT: default TCP ports (60000 and 60001).
- ANVEGIS_DISCOVERY_PORT: UDP port used to find other people (35777). It must be the same on every computer.
- ANVEGIS_BROADCAST_INTERVAL_S and ANVEGIS_BUDDY_TIMEOUT_S: how often Anvegis announces itself and how long it waits
  before it treats a person as offline.
- ANVEGIS_PROBE_ENABLED (default false), ANVEGIS_PROBE_RATE_PPS, ANVEGIS_PROBE_PREFERRED_REPEAT_S,
  ANVEGIS_PROBE_REPEAT_S: searching the networks YOU added (default on/off switch, packets per second, how often the
  preferred / all networks are searched again). The networks themselves are not in this file: each user adds them in
  Settings > Network, and the list starts empty.
- ANVEGIS_KNOWN_PROBE_INTERVAL_S, ANVEGIS_PROBE_REPLY_PER_S, ANVEGIS_GOSSIP_MAX_HINTS, ANVEGIS_GOSSIP_INTERVAL_S,
  ANVEGIS_MAX_AUTO_LINKS: checking remembered contacts, the answer rate limit, sharing addresses of other people,
  and how many live links are opened automatically (the rest open on demand when you chat or send).
- ANVEGIS_EDIT_WINDOW_MINUTES: how long a message can be edited after sending (15, 0 = no limit).
- ANVEGIS_AVATAR_MAX_BYTES: largest profile or group photo that is sent.
- ANVEGIS_DATA_DIR: where Anvegis keeps its data (see the next section).
- ANVEGIS_LOG_LEVEL and the other ANVEGIS_LOG_ settings: log detail and log file.

A real environment variable with the same name always wins over the .env file.


## 7. Where Anvegis keeps your data

All data is kept in one folder: "Anvegis" in your home folder on Linux and macOS, and "Documents\Anvegis" on
Windows. Set ANVEGIS_DATA_DIR in .env to use another place. Inside it:

- History: your chat history in one SQLite file (`history.db`), one encrypted (AES-256-GCM) row per message, one set per account name. Old `<contact>.dat` files are imported the first time a chat is opened and kept as `<contact>.dat.migrated` (you may delete those once you have checked your chats).
- Identity: your ML-DSA-65 identity key, which proves to others that you are you.
- Vault: only if you turned on app lock: your identity key and history key, encrypted with your PIN (vault.json).
- Voice: voice messages you recorded.
- Groups: the list of your groups, members, admins, names and photos.
- Profiles: what Anvegis knows about your contacts (profiles and last seen).
- Trust: the pinned identity key of every contact and whether you verified it (trust.json).
- Config: your preferences (theme, mute list, blocked people, drafts, wallpapers, and so on).
- Received Files: files other people sent you.
- Backgrounds and Pasted: wallpapers you chose and pictures you pasted before sending.
- Backups: a safety copy of the old data, made automatically before a backup is restored.


## 8. Backup and restore

Create a backup: Settings, Backup, "Create backup". Choose a passphrase (8 to 12 characters with a lowercase letter, an UPPERCASE letter, a digit and a special
character, same rules as the app lock PIN) and a file
name. Your chats, groups, contacts, identity key and preferences are packed into one file that ends with
.anvegisbak and is encrypted with your passphrase. Received files are not included. If you forget the
passphrase the backup cannot be opened.

Restore a backup: on a new computer choose "Restore from a backup" on the welcome screen. On a computer
that is already running Anvegis use Settings, Backup, "Restore from backup"; Anvegis then restarts to finish. The
old data of that account is first copied into the Backups folder, so nothing is lost.


## 9. How it works inside

Finding people. Every copy sends a small UDP announcement (name, IP address, ports, public identity key) to
the local network every few seconds, immediately when it starts, and a goodbye message when it closes. Every
copy listens for these announcements. A newcomer is answered at once, so everybody sees everybody within
a couple of seconds. Of two people, the one whose name comes first alphabetically opens the connection, so two
people never connect to each other at the same time. A copy that cannot accept connections connects out to
everybody.

Reaching other networks (only the ones you add). A UDP broadcast stops at the first router, but a TCP connection
does not, so the only thing missing between 10.20.3.x and 10.20.7.x is finding each other's address. Your routers
(or VPN) must already route between the networks - ping must work - because Anvegis never changes routes and does not
use a gateway address. NOTHING is searched by default and the list of networks is empty. In Settings > Network you add
the private networks (a subnet such as 10.20.3.0/24, or one address such as 10.20.3.4; only private ones such as 10.x and
172.16-31.x, at most a /16, up to 16 entries) and may star the ones to search first and more often. Every entry is
validated when typed, when the preferences file is loaded and again before use; public, loopback, link-local,
multicast, IPv6 and hostname entries are refused with a reason. The list is the single gate for everything that
leaves your own subnet: (1) it sends tiny (~80 byte) direct UDP probes only to those addresses (ANVEGIS_PROBE_RATE_PPS
per second, preferred networks first); (2) it answers a probe only when it comes from your own subnet or from one of
your networks, so another network cannot make this PC send packets back; (3) over every live encrypted link the two
sides exchange their ports and addresses of other online people (message type 23) - only addresses inside your own
subnet or your networks are sent, and only addresses inside your networks are probed; each address is only a hint and
who is really there is decided by the key in the handshake; (4) people inside your networks are kept "online" with
small heartbeats until a link exists. It remembers each contact's last address (peers.json).
Beyond ANVEGIS_MAX_AUTO_LINKS
the links open on demand when you chat or send. Older copies ignore the new message and heartbeat, so mixed versions
still work; searching across routers needs the new version on both sides.

Secure connection. When two copies connect they do a three-message handshake (version 3). 1) The listener
sends a fresh ML-KEM-768 public key, signed with its ML-DSA-65 identity key. 2) The connector answers with the
ML-KEM ciphertext and an ML-DSA-65 signature over a hash of the WHOLE handshake (both identity keys, the KEM
public key and the ciphertext), so the two halves cannot be spliced together from different sessions. 3) The
listener returns its own signature over the same transcript hash. The ML-KEM shared secret is then run
through HKDF-SHA256 (salted with the transcript hash) to make two separate AES-256 keys, one per direction;
the raw secret is never used as a key. From then on everything is encrypted with AES-256-GCM (which also
detects any change to the data). The encrypted exchange of names that follows doubles as key confirmation.
The connection stays open and is also used for presence and keep-alive checks.

Trust and fingerprints. There is no server or certificate authority, so trust works like SSH. The first
signature-verified handshake with a name pins that person's ML-DSA-65 key (saved in the Trust folder, so it
survives restarts). In their profile you can compare the fingerprint with the person (in person or by phone)
and press "Mark as verified"; a check mark then appears next to their name. If the same name later shows up
with a DIFFERENT key and no valid rotation proof (the new key signed by the old one), the connection is
refused, you get a security warning once, and you decide in the profile whether to trust the new key
(which clears the verified mark) or keep the old one.

Messages. A message gets a unique id and is shown on your screen at once with a clock. The outbox sends it
over the encrypted connection. The receiver checks the SHA-256 of the text, stores it, and sends back
"delivered". When the receiver looks at the chat it sends back "read". These replies turn the clock into
ticks. A message that arrives twice is ignored. Edits, deletes, reactions, pins and the disappearing-message
timer are small extra messages; if the other person is offline they are kept and sent when the person is
back. Each of these can only change things that belong to the person who sent the change.

Groups. There is no group server. A group message is sent to every member over each member's own secure
connection. The member list, admins, name and photo are shared as small records that are merged by "newest
change wins", so everybody ends up with the same state even if somebody was offline when it changed. Every
time two people connect they exchange their groups, which is how an offline member catches up.

Files. Every file uses its own connection. It is cut into chunks, each chunk has a SHA-256 and must be
acknowledged, damaged chunks are sent again, and the finished file is verified as a whole. A file sent to a
group is delivered to every member separately and shown as one message with ticks for each member.

Storage. History is compressed and encrypted with a local key before it is written to disk. Groups, contacts
and preferences are small JSON files.


## 10. Security: what is protected and what is not

Protected
- Everything that travels between two computers (messages, files, profiles, photos) is encrypted with
  AES-256-GCM, using keys derived with HKDF from an ML-KEM-768 exchange, and both sides are checked with
  ML-DSA-65 signatures over the whole handshake. These are post-quantum algorithms.
- A contact whose identity key changes unexpectedly is refused and flagged (see "Trust and fingerprints").
- Every message and file is checked with SHA-256, so damage or tampering is detected.
- Your chat history is encrypted on disk.
- Key files (the identity key and the history key) and the history files are written readable by you only
  (mode 600, folders 700 on Linux and macOS), and every write goes to a temp file that is flushed to disk and
  then renamed, so a power cut cannot leave a half-written history or key.
- Replay protection: every encrypted frame carries a counter (used as the AES-GCM nonce), and the receiver
  refuses a frame it has already seen or one that is too old. Someone who records your traffic and plays it
  back later gets the link dropped and you get a security alert, and nothing is processed twice.
- With app lock on (optional), your identity key and history key are encrypted with your PIN (see below).
- Nobody can edit or delete a message that is not theirs, or react in somebody else's name. Only members of a
  group can send files or messages into it, and only the group's admins can add or remove people, change admins,
  or rename it (a member can always leave on their own).
- Incoming connections are limited before the other side is trusted: a short time limit for the whole handshake,
  a small maximum size for handshake messages, and a limit on how many half-open connections one address may
  have. By default Anvegis only talks to private / LAN / VPN addresses (ANVEGIS_ALLOW_PUBLIC_IPS=false).
- Files from other people are saved under a safe name (no folders, no control or right-to-left characters, no
  Windows device names), are never allowed to overwrite an existing file, and are refused above your size limit
  or when the disk would be left with less than ANVEGIS_FILE_DISK_RESERVE_MB.
- Names, status texts, profiles and group names that come from the network cannot contain markup, and every label
  that shows text from the network (message previews, reply quotes, message info, names) is drawn as plain text, so
  nothing a peer sends can change how a label looks.
- A reply quote shows the original message from your own history. A peer cannot put words in somebody else's mouth by
  faking the quote; if you do not have the original, the quote says "Original message not available".
- A chat history file that cannot be read is never overwritten: a damaged file (or one made with a different key) is
  moved aside as `<name>.dat.corrupt-<time>` and you are told; a file that is only unreadable for a moment blocks
  writing until it can be read and merged.

App lock (optional, per account)
- Turn it on in Settings > App lock. Choose a PIN or passphrase of 8 to 15 characters with at least one lowercase letter, one
  UPPERCASE letter, one digit and one special character (the special-character rule is the single setting
  PIN_REQUIRE_SPECIAL in anvegis/security/vault.py).
- The PIN is NOT stored anywhere, not even as a hash. Anvegis writes one file, Vault/<account>/vault.json, holding
  your identity key and history key encrypted with AES-256-GCM under a key made from your PIN with scrypt
  (slow and memory-hungry on purpose: 128 MB and a fraction of a second per guess). Anvegis checks a PIN by trying to
  decrypt that file; a wrong PIN simply fails. The plain key files are wiped when you turn the lock on.
- Every account has its own vault and its own PIN. Another account on the same computer is not affected.
- At start-up the PIN is asked before anything is loaded. After 5 wrong PINs the window closes, with a short,
  growing pause after each wrong try. "Lock now" hides all windows and hides message text in notifications.
- If you forget the PIN, the history and identity key cannot be recovered. A backup (Settings > Backup) is a
  separate safety net, protected by its own passphrase.
- Not covered: contact names, profile and settings files stay readable, and while Anvegis is running the keys
  are in memory, as in every program. A short PIN is only as strong as the one you pick; a long passphrase is much stronger.

Please be aware
- The first time you meet a name, its key is trusted on first use. Compare the fingerprint (and press "Mark as
  verified") to be sure you are not talking to an impostor.
- Without app lock, the key that protects your history on disk is stored in the same Anvegis data folder, so
  protect your computer (screen lock, disk encryption) or turn on app lock. Anybody who can read the whole
  folder can read the history.
- Searching other networks happens ONLY for networks you added (the list is empty by default): tiny UDP packets go
  to those private addresses, and probes are answered only when they come from your own subnet or those networks
  (rate-limited, ANVEGIS_PROBE_REPLY_PER_S). Shared addresses are only hints and are dropped unless they are inside
  your networks, so a lying contact can at most make you send a few probes there; it can never make you trust the
  wrong key. Remove the networks or switch the search off in Settings > Network on a network where scanning is not
  allowed - your network team may see it.
- Anvegis is meant for a trusted local network. The announcements that make people visible on the network are
  not secret, so anybody on the same network can see that a copy of Anvegis with a certain name exists.
- Admin rules in groups are enforced by the application. They protect against mistakes and honest users, not
  against somebody who runs a modified copy of Anvegis.
- Blocking stops connections and messages on your side. The blocked person is not told.
- A person IS their name, but every contact is shown as `Full Name (account) #TAG`. The 6-character TAG is the start
  of their key fingerprint: it stays the same across normal key rotation and is different for a different person, so
  two people with the same name are told apart at a glance. A self-chosen full name is never shown without the real
  account name. Two people with the same name still cannot both be trusted: whoever was met first keeps the
  name, and the other one is refused with a "key changed" warning (never click "Trust new key" unless the
  fingerprint matches). If you do accept a different key, the chat gets a marker line: messages above it came from the
  old key, messages below from the new one. The TAG is a quick visual cue (24 bits), not a proof: compare the full
  fingerprint. Names with invisible, control or right-to-left characters, or with < or >, are refused,
  but look-alike letters from other alphabets (for example a Cyrillic "A") are not detected: compare fingerprints.
- By default files from anybody on the network are saved without asking (up to your size limit). You can switch on
  "Ask me before saving a file" in Settings > General to get an Accept / Decline box for each one. Either way, treat
  them like downloads: do not open programs you did not expect.
- The discovery announcements (UDP) are not signed. A person on the network can make a contact look offline or
  point to a wrong address for a while, but cannot read or change messages, because every connection is checked
  against the contact's pinned key.
- On Windows the data folder is Documents\Anvegis by default, which OneDrive may back up. Without app lock the keys
  are stored there as plain files: turn on app lock or move the folder (ANVEGIS_DATA_DIR) out of synced folders.
- Chat files are named after the contact. On a case-insensitive file system (Windows, macOS) two names that differ
  only by upper / lower case would share a file.
- A group change is only accepted from an admin the receiver already knows about, so a member who was offline
  when an admin changed the group learns about it when they next meet an admin.


## 11. Troubleshooting

I cannot see the other person.
- On different subnets (for example 10.20.3.x and 10.20.7.x): a ping between the two computers must work, and the
  firewalls must allow TCP 60000 / 60001 and UDP 35777 between them. Add the other network in Settings > Network on both computers. Routers that do NAT between the subnets cannot be used (the address seen would be wrong).
- Both computers must be on the same network, or on networks that can reach each other. Some Wi-Fi networks (guest or public Wi-Fi, and
  routers with "client isolation" or "AP isolation") block computers from reaching each other. Use another
  network or turn that option off.
- Allow Anvegis through the firewall: TCP ports 60000 and 60001 and UDP port 35777 (or the values you set).
- The discovery port (ANVEGIS_DISCOVERY_PORT) must be the same on every computer.
- Wait a few seconds after starting.

Two copies on one computer.
- Use a different name for each copy. A busy port is replaced by a free one automatically.

Messages stay on the clock.
- The other person is offline or not reachable. They are sent automatically when the person is back.

The window shows warnings in the terminal such as "failed to open iris" or "Ignoring XDG_SESSION_TYPE=wayland".
- These are harmless graphics warnings from Qt on some Linux systems. Anvegis still works. To remove the Wayland
  warning you can start with `QT_QPA_PLATFORM=wayland python main.py` or `QT_QPA_PLATFORM=xcb python main.py`.

On Linux the app does not start and mentions a Qt platform plugin (xcb).
- Install the xcb system libraries, for example on Ubuntu: `sudo apt install libxcb-xinerama0`.

I lost my chats after moving to a new computer.
- Chats are only on the computer where they were written. Make a backup (section 8) before you move.

Where are the logs?
- Anvegis does not write any log file. Messages are printed to the terminal only, so start Anvegis from a terminal
  (python main.py) to see them. Set ANVEGIS_LOG_LEVEL=DEBUG in .env for more detail.


## 12. Command line options

    python main.py                       start Anvegis (asks for a name on the first start)
    python main.py --name alice          start with this name, without asking
    python main.py --port 60010          use this TCP chat port (it is remembered)
    python main.py --file-port 60011     use this TCP file port (it is remembered)
    python main.py --version             show the version

`python -m anvegis` does the same as `python main.py`.


## 13. What is inside this folder, file by file

After you extract the zip you get one folder, named like the zip file. This is what it contains.

Top level

- main.py: the file you run. It only starts the application (python main.py).
- requirements.txt: the two Python packages Anvegis needs (PyQt5 and cryptography). Used by "pip install -r".
- .gitignore: keeps .env, caches and virtual environments out of git.
- .env: all settings of Anvegis, with explanations (section 6). Edit it to change the behaviour of the app.
- README.md: this guide.
- LICENSE: the MIT license that applies to Anvegis.
- SECURITY.md: what is protected, the known limits, and how to report a vulnerability.
- assets: the Anvegis logo, as anvegis.png and anvegis.ico. They are meant for desktop shortcuts and packaging. The
  application itself draws all of its icons by code at run time, so it does not need to read these files.
- anvegis: the application itself (the Python package). Described below.

Folder anvegis

- __init__.py: the name, author and version of the application.
- __main__.py: lets you start the app with "python -m anvegis".
- app.py: the start-up sequence. It reads the settings, sets up console logging, shows the start-up screen and the
  welcome dialog, starts the engine and opens the main window.
- logging_setup.py: sets up console logging (no log file is written).

Folder anvegis/config (settings)

- settings.py: reads and checks every setting from the .env file and the environment.
- preferences.py: the preferences each account saves (theme, mute list, blocked people, drafts and so on).

Folder anvegis/domain (rules without any screen or network code)

- ids.py: creates message ids and group ids.
- hashing.py: SHA-256 helper.
- message_state.py: decides which tick a message shows (clock, one tick, two ticks, blue ticks) from the
  receipts of its recipients.
- profile.py: rules for names, birthdays, bios and photos in a profile.
- status.py: the three status choices (Online, Away, Not available).
- reactions.py: the six allowed reaction emoji.
- mentions.py: finds @mentions in a message.
- images.py: checks that a received photo is a small, real JPEG or PNG.

Folder anvegis/security (cryptography)

- crypto.py: the three-message ML-KEM-768 / ML-DSA-65 handshake, HKDF key derivation and the AES-256-GCM
  encryption of every frame.
- identity.py: creates, stores and checks your ML-DSA-65 identity key and signatures.
- vault.py: the optional app lock: PIN rules and the PIN-encrypted vault file that holds your keys.

Folder anvegis/protocol (the language the computers speak)

- voice.py (domain): voice-message file names and the strict WAV check that decides who gets a player.
- messages.py: the numbers that identify every kind of message on the wire (text, file, edit, reaction, pin
  and so on).
- framing.py: how data is cut into length-prefixed frames on a TCP connection.

Folder anvegis/network (connections)

- link.py: one live encrypted connection to one person.
- netutil.py: finds your own IP address, checks ports, and works out which subnets to search (cross-subnet discovery).
- sockets.py: small socket helpers.

Folder anvegis/engine (the brain of the app, no screens)

- core.py: the Engine class, which combines all the parts below.
- discovery.py: UDP announcements and listening, so people find each other; also the tiny direct heartbeats / probes
  and the direct answers that work across routers.
- reach.py: reaching other subnets: the background search, and sharing addresses of people.
- presence.py: who is online, keep-alive checks and automatic connecting.
- trust.py (engine): decides whether a contact's identity key is acceptable and warns when it changed.
- links.py: opens connections, runs the handshake and passes each received frame to the right part.
- messaging.py: text messages, receipts, outbox, edit, delete, reactions, pin, star, forward, search, block and
  disappearing messages.
- groups.py: creating groups, members, admins, rename and group photo.
- files.py: sending and receiving files in verified chunks, to a person or to a whole group.
- profile.py: profiles, display names and the cache of contacts.
- lifecycle.py: starting and stopping, opening the network ports, and the clean-up of expired messages.
- events.py: the way the engine reports events to the screen.

Folder anvegis/storage (saving to disk)

- paths.py: where every kind of data is saved.
- history.py: the encrypted and compressed chat history.
- groups.py: the saved list of groups.
- peers.py: the saved cache of contacts (profile, last seen and last known address).
- trust.py: the pinned identity key of every contact, the verified mark and key-change warnings.
- chat_settings.py: the shared disappearing-messages timer of each chat.
- backup.py: creating and restoring the password-protected backup file.

Folder anvegis/gui (everything you see)

- main_window.py: the main window with the three lists, the tray icon, block and drafts.
- notifications.py: unread counters, mute, do not disturb and desktop notifications (part of the main window).
- transfer_events.py: what the main window does when a file arrives, progresses, finishes or fails.
- splash.py: the start-up screen (logo, name, three short facts, progress bar). Same size as the main window.
- icons.py: draws all icons and avatars by code.
- avatars.py: shrinks and shows profile and group photos.
- chat_style.py: the per-chat bubble colour and wallpaper.
- bridge.py: carries events from the background threads to the screen safely.
- formatting.py: formats sizes, times and dates.
- fileutils.py: opens files and folders in the system file manager.
- theme (folder): the Graphite and Paper colours, the fonts (fonts.py) and the style sheet.
- windows (folder): the chat window, the group window and their shared parts (header, search, pin bar,
  reply and edit bar, mute, timer, drafts).
- widgets (folder): the building blocks: the message area with bubbles, the contact list, the message box,
  the emoji picker and small shared widgets.
- dialogs (folder): the pop-up windows: welcome, settings, connect to IP, profile, backup, forward, starred messages,
  search, message info, image viewer, paste preview, create group and chat style.

## 14. License

Anvegis is released under the MIT License. See the LICENSE file for the full text. The packages it uses (PyQt5 and
cryptography) have their own licenses; PyQt5 is available under the GPL v3 or a commercial license, so check its terms
before you distribute a packaged copy of Anvegis.

## Scaling notes

* **Storage:** pinned keys and "verified" marks live in `Trust/<account>/trust.db`, the contact cache in
  `Profiles/<account>/peers.db` (SQLite, built into Python - nothing to install). A change writes one row instead of
  rewriting the whole file. Trust changes are committed to disk before the call returns. An old `trust.json` /
  `peers.json` (also inside an old backup) is imported once and renamed `*.migrated`.
* **Groups:** the group update is built once per change and is not re-sent before every message; sending a message
  costs about O(members), uses a small worker pool (no thread per member) and receipts are merged for the screen.
* **Discovery:** heartbeats / probes are matched through a key-hash index (no scan over all contacts).
* **Address directory (optional, off by default):** a PC that is always on can serve the addresses of the online
  people it knows to its contacts: start it with `ANVEGIS_DIRECTORY_SERVE=1` (not required in `.env`). Clients only
  probe addresses inside the networks the user added.
