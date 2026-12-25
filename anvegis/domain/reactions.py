"""The reactions you can put on a message (a fixed set, so nothing odd can arrive from the network)."""

REACTIONS = ("\U0001f44d", "\u2764\ufe0f", "\U0001f602", "\U0001f62e", "\U0001f622", "\U0001f64f")  # 👍 ❤️ 😂 😮 😢 🙏


def is_reaction(emoji: str) -> bool:
    return emoji in REACTIONS
