"""App factories for the browser tests that `make web` has no switch for (uvicorn --factory).

The page and API are the real ones, built by the web composition root from the environment; only
the speech recogniser is swapped through the `WebServices` seam, because the offline Fake hears
nothing when unscripted.
"""

import dataclasses

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from intake_agent.config import Settings
from intake_agent.speech import RecordedAudio, Transcript
from intake_agent.web import create_app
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
