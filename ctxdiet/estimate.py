"""Heuristic token estimation.

ctxdiet deliberately does not ship a real tokenizer: the point is a fast,
offline, zero-dependency estimate of how much context your agent config
eats before you type anything. The heuristic is intentionally simple and
documented so users can judge the error bars themselves:

- CJK characters (Han, Hiragana, Katakana, Hangul) count as ~0.7 tokens
  each. Most modern BPE tokenizers encode common CJK characters in one
  token or less.
- Everything else counts as ~1 token per 4 characters, the usual rule of
  thumb for English prose and code.

Expect roughly +/-20% versus a real tokenizer depending on content.
Code with lots of punctuation tends to run higher; plain English prose
tends to run lower.
"""

from __future__ import annotations

import math
import unicodedata

CJK_TOKENS_PER_CHAR = 0.7
OTHER_CHARS_PER_TOKEN = 4.0


def _is_cjk(char: str) -> bool:
    """Return True for Han / Hiragana / Katakana / Hangul characters."""
    if ord(char) < 0x2E80:
        return False
    name = unicodedata.name(char, "")
    return any(
        marker in name
        for marker in ("CJK", "HIRAGANA", "KATAKANA", "HANGUL", "IDEOGRAPH")
    )


def estimate_tokens(text: str) -> int:
    """Estimate the token count of *text*. Empty text is 0."""
    if not text:
        return 0
    cjk = sum(1 for char in text if _is_cjk(char))
    other = len(text) - cjk
    estimate = cjk * CJK_TOKENS_PER_CHAR + other / OTHER_CHARS_PER_TOKEN
    return math.ceil(estimate)
