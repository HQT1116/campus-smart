"""Replaceable input-budget counter; estimates are not provider billing usage."""
from typing import Protocol


class TokenCounter(Protocol):
    method: str
    estimated: bool

    def count_text(self, text: str) -> int: ...
    def count_messages(self, messages: list[dict]) -> int: ...


class Utf8TokenCounter:
    method = "utf8_bytes"
    estimated = True

    def count_text(self, text: str) -> int:
        return len(text.encode("utf-8"))

    def count_messages(self, messages: list[dict]) -> int:
        return sum(self.count_text(m["content"]) + 16 for m in messages) + 16
