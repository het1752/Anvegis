"""Identifier helpers."""

import re
import uuid

ID_LENGTH = 16  # hex chars of a message / file id
GROUP_ID_LENGTH = 12
GROUP_HISTORY_PREFIX = "#group:"  # conversation key prefix that separates group chats from 1:1 chats


def new_id() -> str:
    """Short random id for messages / files."""
    return uuid.uuid4().hex[:ID_LENGTH]


def new_group_id() -> str:
    return uuid.uuid4().hex[:GROUP_ID_LENGTH]


def group_history_key(group_id: str) -> str:
    """Conversation key under which a group's history is stored."""
    return f"{GROUP_HISTORY_PREFIX}{group_id}"


_GROUP_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def is_valid_group_id(group_id) -> bool:
    """A group id from the network must be a short plain token (it becomes part of a file name)."""
    return isinstance(group_id, str) and _GROUP_ID_RE.fullmatch(group_id) is not None
