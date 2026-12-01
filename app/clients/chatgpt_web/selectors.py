"""DOM selectors for chatgpt.com.

ChatGPT's markup changes often and differs between logged-in and logged-out pages.
When capture breaks, update this file only. Each selector is a comma-separated
list of alternatives, and Playwright matches any of them.
"""

# Prompt input: logged-out page uses a textarea, logged-in uses a ProseMirror div.
COMPOSER = ", ".join(
    [
        "#prompt-textarea:visible",
        "textarea#mobile-composer-prompt:visible",
        'textarea[aria-label*="ChatGPT"]:visible',
        '[contenteditable="true"].ProseMirror:visible',
    ]
)

# One element per assistant reply in the transcript.
ASSISTANT_MESSAGE = ", ".join(
    [
        'li[data-message-role="assistant"]',
        '[data-message-author-role="assistant"]',
    ]
)

# Inside an assistant message: the rendered answer text (excludes buttons/labels).
ASSISTANT_CONTENT = "[data-assistant-markdown-root], .markdown"

# Attribute set on an assistant message once it has finished streaming.
MESSAGE_COMPLETE_ATTR = "data-message-complete"
