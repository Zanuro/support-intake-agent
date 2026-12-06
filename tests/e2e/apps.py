"""App factories for the browser tests that `make web` has no switch for (uvicorn --factory).

The page and API are the real ones, built by the web composition root from the environment; only
the speech recogniser (the offline Fake hears nothing when unscripted) or the Turnstile verifier's
network (no call leaves 127.0.0.1) is swapped through the `WebServices` seam.
"""

import dataclasses
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from intake_agent.config import Settings
from intake_agent.speech import RecordedAudio, Transcript
from intake_agent.web import create_app
from intake_agent.web.bot_check import TurnstileCheck
from intake_agent.web.composition import PUBLIC_DIR, services_from_settings

HEARD = "NG-123456"
EBML_MAGIC = b"\x1a\x45\xdf\xa3"  # every WebM file starts with it
HEARD_S = 1.0


class HearsWebmRecordings:
    """Hears `HEARD` in any WebM recording the page uploads, nothing in anything else: proof that
    the browser recorded and uploaded real audio, without decoding it."""

    model_id = "e2e-stt"

    def __init__(self) -> None:
        self.uploads = 0

    async def transcribe_file(self, recording: RecordedAudio) -> Transcript:
        self.uploads += 1
        is_webm = recording.content_type.startswith("audio/webm")
        if not (is_webm and recording.data.startswith(EBML_MAGIC)):
            return Transcript.empty(HEARD_S)
        return Transcript(
            text=HEARD, language="en", duration_s=HEARD_S, confidence=0.95, low_confidence=False
        )


def voice_app() -> FastAPI:
    """The offline demo whose microphone hears an order number in every real recording."""
    services = services_from_settings(Settings())
    app = create_app(dataclasses.replace(services, recogniser=HearsWebmRecordings()))
    app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="page")
    return app


PASSING_TOKEN = "e2e-pass-token"  # what the stubbed widget hands the page by default


class Siteverify:
    """Cloudflare's siteverify in process: only `PASSING_TOKEN` passes."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        success = form.get("response") == [PASSING_TOKEN]
        codes = [] if success else ["invalid-input-response"]
        return httpx.Response(200, json={"success": success, "error-codes": codes})


def turnstile_app() -> FastAPI:
    """The offline demo with bot protection on (both Turnstile keys in the environment), whose
    siteverify call is answered in process; the page's widget is stubbed by the test."""
    settings = Settings()
    services = services_from_settings(settings)
    assert settings.turnstile_site_key is not None and settings.turnstile_secret is not None
    check = TurnstileCheck(
        settings.turnstile_site_key,
        settings.turnstile_secret,
        transport=httpx.MockTransport(Siteverify().handle),
    )
    app = create_app(dataclasses.replace(services, bot_check=check))
    app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="page")
    return app
