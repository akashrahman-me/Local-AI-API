"""Everything that ties the client to chatgpt.com's current page.

Verified against chatgpt.com used logged out. When ChatGPT changes, update this file
(and `stream_parser.py` if the wire format changed).
"""

# POST whose streamed (NDJSON) response is the assistant reply.
# Must NOT match helpers such as /unauth-mweb/conversation/prepare.
STREAM_URL_PATTERN = r"/unauth-mweb/conversation/updates(?:\?|$)"

# The prompt input.
COMPOSER = "textarea#mobile-composer-prompt:visible"

# Shown while a reply is still being generated; the composer doesn't send until it's gone.
STOP_BUTTON = 'button[aria-label="Stop generating"]'
