"""Warm-up before the greeting (TASK-032): the first inference of each local model is slower than
the rest (Kokoro's first synthesis, Whisper's first pass on the GPU, Ollama loading the chat model
after its keep-alive ran out), so voice pays it at startup instead of on the first turn."""

import logging
import time

from intake_agent.llm import ChatMessage, ChatModel, ChatModelError, Role
from intake_agent.speech import SpeechToText, TextToSpeech

log = logging.getLogger("intake_agent.warm_up")

WARM_UP_TEXT = "Hello."
WARM_UP_PROMPT = "Reply with one word: ready."


async def warm_up_speech(stt: SpeechToText, tts: TextToSpeech) -> None:
    """Say a short line and recognise it once. Raises `SpeechError` (a startup problem)."""
    started = time.perf_counter()
    spoken = await tts.synthesize(WARM_UP_TEXT)
    await stt.transcribe(spoken)
    log.info("speech warm-up %d ms", round((time.perf_counter() - started) * 1000))


async def warm_up_chat(chat: ChatModel) -> None:
    """One tiny request, so the chat model is in memory before the first turn. A failure is only
    logged: the startup check already passed, and a model that fails on a turn is handled there
    (retry, apology, `errors[]`)."""
    started = time.perf_counter()
    try:
        await chat.complete([ChatMessage(role=Role.USER, content=WARM_UP_PROMPT)], [])
    except ChatModelError as exc:
        log.warning("chat model warm-up failed (%s); the first turn may be slow", exc.kind)
        return
    log.info("chat model warm-up %d ms", round((time.perf_counter() - started) * 1000))
