"""Warm-up before the greeting (TASK-032): each model's first use is slower than the rest, so voice
pays it at startup instead of on the customer's first turn."""

import logging

from intake_agent.llm import ChatModelUnavailableError, ModelResponse
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech
from intake_agent.warm_up import WARM_UP_TEXT, warm_up_chat, warm_up_speech


async def test_speech_warm_up_synthesises_a_short_line_and_recognises_it():
    stt, tts = FakeSpeechToText(), FakeTextToSpeech()

    await warm_up_speech(stt, tts)

    assert tts.spoken == [(WARM_UP_TEXT, None)]
    assert len(stt.heard) == 1  # what the voice said, heard back once


class RecordingChat:
    model_id = "recording"

    def __init__(self, error=None):
        self.calls = []
        self._error = error

    async def complete(self, messages, tools):
        self.calls.append((list(messages), list(tools)))
        if self._error is not None:
            raise self._error
        return ModelResponse(text="ready")


async def test_chat_warm_up_sends_one_tiny_request_without_tools(caplog):
    caplog.set_level(logging.INFO, logger="intake_agent")
    chat = RecordingChat()

    await warm_up_chat(chat)

    [(messages, tools)] = chat.calls
    assert len(messages) == 1 and len(messages[0].content) < 60
    assert tools == []
    assert "warm-up" in caplog.text


async def test_a_chat_warm_up_that_fails_is_logged_and_startup_goes_on(caplog):
    chat = RecordingChat(error=ChatModelUnavailableError("Ollama is not reachable"))

    await warm_up_chat(chat)  # does not raise: the first turn handles a model that is down

    [record] = caplog.records
    assert record.levelno == logging.WARNING and "unavailable" in record.getMessage()
