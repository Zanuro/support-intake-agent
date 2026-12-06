"""Hosted speech-to-text on an OpenAI-compatible `/audio/transcriptions` endpoint (Groq Whisper
by default): request mapping, transcript building and error translation, against an in-process
`httpx.MockTransport` (no network)."""

import math

import httpx
import pytest
from pydantic import SecretStr

from intake_agent.speech import (
    Audio,
    InvalidAudioError,
    RecordedAudio,
    SpeechModelUnavailableError,
    TranscriptionFailedError,
)
from intake_agent.speech.hosted_stt import OpenAICompatibleSpeechToText

MODEL = "whisper-large-v3-turbo"
BASE_URL = "https://stt.test/openai/v1"
KEY = "gsk_test_secret_key_456"
WEBM = RecordedAudio(
    data=b"\x1aE\xdf\xa3fake-webm", content_type="audio/webm", filename="turn.webm"
)


def verbose(text=" My order number is NG482913.", language="English", segments=None):
    """A verbose_json transcription as Groq returns it."""
    if segments is None:
        segments = [
            {"start": 0, "end": 2.76, "text": text, "avg_logprob": -0.16, "no_speech_prob": 0.0}
        ]
    return {
        "task": "transcribe",
        "language": language,
        "duration": 3.2,
        "text": text,
        "segments": segments,
    }


class StubServer:
    """Answers each request with the next scripted reply (dict → JSON 200, httpx.Response as is,
    exception → raised) and keeps every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)


def stt(server, min_confidence=0.4):
    client = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(server.handle))
    return OpenAICompatibleSpeechToText(
        client, MODEL, api_key=SecretStr(KEY), min_confidence=min_confidence
    )


async def test_a_recording_is_posted_as_is_and_comes_back_as_a_transcript():
    server = StubServer(verbose())

    transcript = await stt(server).transcribe_file(WEBM)

    assert transcript.text == "My order number is NG482913."
    assert transcript.language == "en"  # Whisper names the language; the record keeps the code
    assert transcript.duration_s == pytest.approx(3.2)
    assert transcript.confidence == pytest.approx(math.exp(-0.16))
    assert not transcript.low_confidence
    request = server.requests[0]
    assert request.url == f"{BASE_URL}/audio/transcriptions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = request.read()
    assert b'name="model"\r\n\r\nwhisper-large-v3-turbo' in body
    assert b'name="response_format"\r\n\r\nverbose_json' in body
    assert b'filename="turn.webm"' in body and b"Content-Type: audio/webm" in body
    assert WEBM.data in body


async def test_a_rejected_key_is_model_unavailable_naming_the_setting_never_the_key():
    server = StubServer(httpx.Response(401, json={"error": {"message": f"Invalid API Key {KEY}"}}))

    with pytest.raises(SpeechModelUnavailableError) as raised:
        await stt(server).transcribe_file(WEBM)

    assert "INTAKE_LLM_API_KEY" in str(raised.value) and KEY not in str(raised.value)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, InvalidAudioError),  # e.g. "could not process file - is it a valid media file?"
        (413, InvalidAudioError),
        (415, InvalidAudioError),
        (404, SpeechModelUnavailableError),  # model not served
        (429, TranscriptionFailedError),  # rate limited: this utterance failed, try again
        (500, TranscriptionFailedError),
        (503, TranscriptionFailedError),
    ],
)
async def test_vendor_statuses_become_speech_error_kinds_without_the_key(status, error):
    said = f"something went wrong for org_01fakefakefake with key {KEY}"
    server = StubServer(httpx.Response(status, json={"error": {"message": said}}))

    with pytest.raises(error) as raised:
        await stt(server).transcribe_file(WEBM)

    assert f"HTTP {status}" in str(raised.value)
    assert KEY not in str(raised.value) and "org_01fakefakefake" not in str(raised.value)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError(f"connection refused for {KEY}"),
        httpx.Response(200, text="<html>gateway</html>"),  # not a transcription
    ],
    ids=["timeout", "unreachable", "unreadable"],
)
async def test_no_usable_answer_is_a_failed_transcription(reply):
    server = StubServer(reply)

    with pytest.raises(TranscriptionFailedError) as raised:
        await stt(server).transcribe_file(WEBM)

    assert KEY not in str(raised.value)


async def test_silence_is_an_empty_transcript_not_an_error():
    server = StubServer(verbose(text="", segments=[]))

    transcript = await stt(server).transcribe_file(WEBM)

    assert transcript.is_empty and not transcript.low_confidence


async def test_unsure_words_are_flagged_low_confidence():
    mumbled = [{"start": 0, "end": 1, "text": " uh", "avg_logprob": -1.5, "no_speech_prob": 0.6}]
    server = StubServer(verbose(text=" uh", segments=mumbled))

    transcript = await stt(server).transcribe_file(WEBM)

    assert transcript.text == "uh" and transcript.low_confidence


async def test_text_without_segments_is_kept_and_counted_as_confident():
    """An endpoint that returns verbose_json without segments gives no confidence signal."""
    server = StubServer(verbose(text=" hello", segments=[]))

    transcript = await stt(server).transcribe_file(WEBM)

    assert (transcript.text, transcript.confidence, transcript.low_confidence) == (
        "hello",
        1.0,
        False,
    )


async def test_pcm_audio_from_the_speech_port_is_sent_as_a_wav_file():
    """The adapter also serves the `SpeechToText` port (e.g. the voice channel)."""
    server = StubServer(verbose())
    audio = Audio(pcm=b"\x10\x00" * 16_000, sample_rate=16_000)

    transcript = await stt(server).transcribe(audio)

    assert transcript.text == "My order number is NG482913."
    body = server.requests[0].read()
    assert b'filename="speech.wav"' in body and b"Content-Type: audio/wav" in body
    assert b"RIFF" in body and audio.pcm in body


async def test_ready_when_the_endpoint_serves_the_model():
    server = StubServer({"data": [{"id": "whisper-large-v3"}, {"id": MODEL}]})

    await stt(server).check_ready()

    assert server.requests[0].url == f"{BASE_URL}/models"


async def test_not_ready_when_the_model_is_not_served():
    server = StubServer({"data": [{"id": "whisper-large-v3"}]})

    with pytest.raises(SpeechModelUnavailableError, match="whisper-large-v3"):
        await stt(server).check_ready()
