import json
from pathlib import Path

from app.clients.chatgpt_web.stream_parser import ConversationStreamParser

# A real chatgpt.com reply stream, with tokens and ids removed.
FIXTURE = Path(__file__).parent / "fixtures" / "chatgpt_ndjson_v2_stream.ndjson"

EXPECTED = (
    "```python\ndef add(a, b):\n    return a + b\n```\n\n"
    "This function takes two values, `a` and `b`, and returns their sum.\n\n"
    "- Apple\n- Banana\n- Mango"
)


def _run(parser, chunks):
    deltas = []
    for chunk in chunks:
        deltas += parser.feed(chunk)
    deltas += parser.finish()
    return deltas


def _lines(*events) -> list[str]:
    return [json.dumps(e) + "\n" for e in events]


def _content(md: str) -> dict:
    return {"type": "content", "messageId": "m", "dil": {"fallbackMarkdown": md}}


def test_real_stream_whole():
    parser = ConversationStreamParser()
    deltas = _run(parser, [FIXTURE.read_text()])
    assert parser.done
    assert "".join(deltas) == EXPECTED
    assert parser.text == EXPECTED


def test_real_stream_in_tiny_chunks_streams_incrementally():
    # Network chunks split lines anywhere; the result must not change.
    raw = FIXTURE.read_text()
    parser = ConversationStreamParser()
    deltas = _run(parser, [raw[i : i + 7] for i in range(0, len(raw), 7)])
    assert "".join(deltas) == EXPECTED
    assert len(deltas) > 2  # actually streamed, not one blob at the end


def test_never_emits_text_that_is_later_rewritten():
    # Snapshot 1 shows a code fence closed early; snapshot 2 continues the code.
    parser = ConversationStreamParser()
    deltas = _run(
        parser,
        _lines(_content("```py\nx\n```"), _content("```py\nx = 1\n```\nok"), {"type": "end"}),
    )
    assert deltas[0] == "```py\nx"
    assert "".join(deltas) == "```py\nx = 1\n```\nok"


def test_keeps_blank_lines_inside_code_only():
    md = "```python\ndef a():\n    pass\n\n\ndef b():\n    pass\n```\n\n\n\nDone."
    parser = ConversationStreamParser()
    _run(parser, _lines(_content(md)))
    assert parser.text == "```python\ndef a():\n    pass\n\n\ndef b():\n    pass\n```\n\nDone."


def test_ignores_other_events_and_garbage():
    parser = ConversationStreamParser()
    assert parser.feed('not json\n[1,2]\n\n{"type":"control","detail":{}}\n') == []
    assert parser.feed(json.dumps({"type": "content", "status": "complete"}) + "\n") == []
    assert not parser.done
