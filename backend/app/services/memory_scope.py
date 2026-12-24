"""Server-side conversation scope policy for private memory reads."""
import re


# A model may propose all_conversations, but the current user message remains
# the authority for expanding the search scope.  Keep this deliberately small
# and auditable; it is a safety boundary, not an intent classifier.
_CROSS_CONVERSATION = re.compile(
    r"(?:其他|其它|别的|不同的|所有|全部|跨)\s*(?:会话|对话|聊天|聊天记录)"
    r"|(?:other|all|every|across)\s+(?:conversation|conversations|chat|chats|threads|sessions)",
    re.IGNORECASE,
)


def explicit_cross_conversation(message: str | None) -> bool:
    """Return whether the user's current input explicitly names other chats."""
    return bool(message and _CROSS_CONVERSATION.search(message))


def enforce_scope(requested: str, message: str | None) -> tuple[str, bool]:
    """Apply the default-current-session policy and report a forced downgrade."""
    if requested == 'all_conversations' and not explicit_cross_conversation(message):
        return 'current_conversation', True
    return requested, False
