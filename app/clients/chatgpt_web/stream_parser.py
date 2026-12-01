"""Turn chatgpt.com's reply stream into text deltas.

Wire format (`application/vnd.openai.conversation-source+ndjson`, one JSON object per line):
- `{"type": "content", "messageId": ..., "dil": {"fallbackMarkdown": "<reply so far>"}}`
  carries a full snapshot of the reply so far. Events without `fallbackMarkdown`
  (status updates) are skipped.
- `{"type": "end"}` closes the stream.
- Other types (`control`, `shared`, `state`) carry nothing we need.

While streaming, a snapshot's tail can still be rewritten (e.g. a code fence is shown
closed before the code is finished). So only text that two consecutive snapshots agree on
is emitted, and `finish()` flushes the rest.
"""

import json
import logging
import os
import re

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"(^```.*?(?:^```|\Z))", re.MULTILINE | re.DOTALL)


class ConversationStreamParser:
    def __init__(self) -> None:
        self.done = False
        self._buffer = ""
        self._snapshot = ""  # latest reply snapshot, tidied
        self._emitted = ""  # text already handed out as deltas

    @property
    def text(self) -> str:
        """The full reply so far, trimmed."""
        return self._snapshot.strip()

    def feed(self, chunk: str) -> list[str]:
        self._buffer += chunk
        *lines, self._buffer = self._buffer.split("\n")
        deltas: list[str] = []
        for line in lines:
            deltas += self._handle_line(line)
        return deltas

    def finish(self) -> list[str]:
        deltas = self._handle_line(self._buffer)
        self._buffer = ""
        final = self.text
        if final.startswith(self._emitted):
            rest = final[len(self._emitted) :]
            if rest:
                self._emitted = final
                deltas.append(rest)
        elif final != self._emitted.rstrip():
            logger.warning("Final reply diverged from the streamed text; kept the streamed text")
        return deltas

    def _handle_line(self, line: str) -> list[str]:
        event = _loads(line)
        if event is None:
            return []
        if event.get("type") == "end":
            self.done = True
            return []
        if event.get("type") != "content":
            return []
        snapshot = (event.get("dil") or {}).get("fallbackMarkdown")
        if not isinstance(snapshot, str):
            return []
        return self._advance(_tidy_markdown(snapshot).lstrip())

    def _advance(self, snapshot: str) -> list[str]:
        stable_len = len(os.path.commonprefix([self._snapshot, snapshot]))
        self._snapshot = snapshot
        if stable_len > len(self._emitted) and snapshot.startswith(self._emitted):
            delta = snapshot[len(self._emitted) : stable_len]
            self._emitted += delta
            return [delta]
        return []


def _tidy_markdown(text: str) -> str:
    """Collapse the extra blank lines fallbackMarkdown puts between blocks.

    Only outside code fences, so code keeps its own blank lines.
    """
    parts = _FENCE.split(text)
    return "".join(
        part if part.startswith("```") else re.sub(r"\n{3,}", "\n\n", part) for part in parts
    )


def _loads(raw: str) -> dict | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        logger.debug("Skipping non-JSON stream line: %.80s", raw)
        return None
    return value if isinstance(value, dict) else None
