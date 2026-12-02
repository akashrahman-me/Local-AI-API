import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends

from app.clients.base import Conversation, LLMClient
from app.core.dependencies import get_conversation_store, get_llm_client
from app.core.exceptions import AppError, ConversationNotFoundError
from app.schemas.openai import (
    AssistantMessage,
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    Choice,
    ChunkChoice,
    Delta,
    ToolCall,
    ToolCallDelta,
    Usage,
    new_completion_id,
)
from app.services.conversation_store import ConversationStore, Turn
from app.services.prompt_builder import build_follow_up, build_prompt, to_turns
from app.services.tool_calls import (
    ParsedToolCalls,
    ToolCallSplitter,
    assistant_text,
    call_named_prompt,
    correction_prompt,
    named_command,
    parse_tool_calls,
    tool_instructions,
)

logger = logging.getLogger(__name__)


@dataclass
class _Reply:
    """A reply that has started: its first delta, the rest, and where it belongs."""

    first: str | None
    rest: AsyncIterator[str]
    conversation: Conversation
    history: list[Turn]  # session key turns of the request (tools marker + messages)
    tool_names: set[str]

    def splitter(self) -> ToolCallSplitter | None:
        return ToolCallSplitter(self.tool_names) if self.tool_names else None


class ChatCompletionService:
    """OpenAI Chat Completions on top of any LLMClient, with sessions and tool calling.

    Sessions: if the history up to the last assistant turn matches a reply this service
    gave, only the newer user/tool messages are sent into that same provider chat.
    Otherwise a new chat starts with the whole history (and tool protocol) in one prompt.

    Tools: when the request has `tools`, the model is taught a ```tool_call block format
    (see tool_calls.py), and those blocks come back as OpenAI `tool_calls`.
    """

    def __init__(self, client: LLMClient, store: ConversationStore) -> None:
        self._client = client
        self._store = store

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        reply = await self._start(request)
        text = (reply.first or "") + "".join([delta async for delta in reply.rest])
        splitter = reply.splitter()
        calls: list[ToolCall] = []
        if splitter is not None:
            before = splitter.feed(text)
            parsed = await self._corrected(reply, splitter.finish(), text)
            text, calls = before + parsed.text, parsed.calls
        content = text.strip()
        self._remember(reply, content, calls)
        message = AssistantMessage(content=content or None, tool_calls=calls or None)
        return ChatCompletionResponse(
            model=request.model,
            choices=[Choice(message=message, finish_reason="tool_calls" if calls else "stop")],
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[str]:
        """Return Server-Sent Events lines.

        The first delta is awaited before returning, so errors raised before the reply
        starts (needs attention, timeout, ...) become a normal HTTP error response.
        """
        reply = await self._start(request)
        return self._sse(request, reply)

    # --- session handling ---

    async def _start(self, request: ChatCompletionRequest) -> _Reply:
        tools = request.active_tools()
        tools_section = tool_instructions(tools, request.tool_choice) if tools else None
        turns = to_turns(request.messages)
        prompt = build_prompt(turns, tools_section)  # also validates the request

        # Tools are part of the chat's instructions, so they are part of the session key.
        marker: list[Turn] = []
        if tools_section:
            marker = [("tools", hashlib.sha256(tools_section.encode()).hexdigest())]
        history = marker + turns
        tool_names = {t.function.name for t in tools}

        earlier, new = _split_at_last_assistant(turns)
        conversation = self._store.get(marker + earlier) if earlier else None
        if conversation is not None:
            try:
                follow_up = build_follow_up(new, with_tools=bool(tools))
                logger.info("Continuing chat %s with %d new message(s)", conversation.ref, len(new))
                return await self._begin(follow_up, conversation, history, tool_names)
            except ConversationNotFoundError:
                logger.info("Conversation's chat is gone; starting a new one with the history")
        logger.info("Starting a new chat (%d messages of history)", len(turns))
        return await self._begin(prompt, Conversation(), history, tool_names)

    async def _begin(
        self, prompt: str, conversation: Conversation, history: list[Turn], tool_names: set[str]
    ) -> _Reply:
        deltas = aiter(self._client.stream(prompt, conversation))
        try:
            first = await anext(deltas, None)
        except BaseException:
            await deltas.aclose()
            raise
        return _Reply(first, deltas, conversation, history, tool_names)

    async def _corrected(
        self, reply: _Reply, parsed: ParsedToolCalls, full_text: str
    ) -> ParsedToolCalls:
        """Ask the model once, in the same chat, to fix a reply's tool calls.

        - Invalid tool_call blocks: resend them. On success they are replaced by the
          corrected calls; otherwise they stay visible as text.
        - No block at all, but the last line names a command (`done`): send its block.
          On success the call is added; the reply text is kept as it is.
        """
        if reply.conversation.ref is None:
            return parsed
        if parsed.invalid:
            logger.info("Asking the model to resend %d invalid tool call(s)", len(parsed.invalid))
            prompt = correction_prompt(parsed.invalid)
        elif not parsed.calls and (name := named_command(full_text, reply.tool_names)):
            logger.info("Reply named `%s` without calling it; asking for its tool call", name)
            prompt = call_named_prompt(name)
        else:
            return parsed
        try:
            retry = "".join([d async for d in self._client.stream(prompt, reply.conversation)])
        except AppError as exc:
            logger.warning("Tool call correction failed: %s", exc.message)
            return parsed
        fixed = parse_tool_calls(retry, reply.tool_names)
        if not fixed.calls or fixed.invalid:
            logger.warning("Model did not send valid tool calls when asked")
            return parsed
        return ParsedToolCalls(text=parsed.without_invalid(), calls=parsed.calls + fixed.calls)

    def _remember(self, reply: _Reply, content: str, calls: list[ToolCall]) -> None:
        answer = assistant_text(content, calls)
        if reply.conversation.ref is None or not answer:
            return
        reply.conversation.version += 1
        self._store.put([*reply.history, ("assistant", answer)], reply.conversation)

    # --- streaming ---

    async def _sse(self, request: ChatCompletionRequest, reply: _Reply) -> AsyncIterator[str]:
        completion_id, created = new_completion_id(), int(time.time())

        def chunk(delta: Delta, finish: str | None = None) -> str:
            body = ChatCompletionChunk(
                id=completion_id,
                created=created,
                model=request.model,
                choices=[ChunkChoice(delta=delta, finish_reason=finish)],
            )
            return _event(body.model_dump(exclude_none=True))

        splitter = reply.splitter()
        parts: list[str] = []

        def visible(delta: str) -> str:
            text = splitter.feed(delta) if splitter else delta
            parts.append(text)
            return text

        try:
            yield chunk(Delta(role="assistant", content=""))
            if reply.first and (text := visible(reply.first)):
                yield chunk(Delta(content=text))
            async for delta in reply.rest:
                if delta and (text := visible(delta)):
                    yield chunk(Delta(content=text))

            calls: list[ToolCall] = []
            if splitter is not None:
                parsed = await self._corrected(reply, splitter.finish(), "".join(parts))
                calls = parsed.calls
                if parsed.text:
                    parts.append(parsed.text)
                    yield chunk(Delta(content=parsed.text))
            if calls:
                yield chunk(
                    Delta(
                        tool_calls=[
                            ToolCallDelta(index=i, **call.model_dump())
                            for i, call in enumerate(calls)
                        ]
                    )
                )
            self._remember(reply, "".join(parts).strip(), calls)
            yield chunk(Delta(), finish="tool_calls" if calls else "stop")

            if request.stream_options and request.stream_options.include_usage:
                usage = ChatCompletionChunk(
                    id=completion_id,
                    created=created,
                    model=request.model,
                    choices=[],
                    usage=Usage(),
                )
                yield _event(usage.model_dump(exclude_none=True))
        except AppError as exc:
            # Headers are already sent: report the error in-band, like OpenAI does.
            logger.warning("Stream failed: %s", exc.message)
            yield _event(exc.to_payload())
        finally:
            await reply.rest.aclose()
        yield "data: [DONE]\n\n"


def _split_at_last_assistant(turns: list[Turn]) -> tuple[list[Turn], list[Turn]]:
    """(history up to and including the last assistant turn, the newer user/tool turns).

    Returns ([], turns) when there is no earlier assistant turn to continue from.
    """
    for i in range(len(turns) - 1, -1, -1):
        if turns[i][0] == "assistant":
            new = turns[i + 1 :]
            if new and all(role in ("user", "tool") for role, _ in new):
                return turns[: i + 1], new
            break
    return [], turns


def _event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def get_completion_service(
    client: Annotated[LLMClient, Depends(get_llm_client)],
    store: Annotated[ConversationStore, Depends(get_conversation_store)],
) -> ChatCompletionService:
    return ChatCompletionService(client, store)
