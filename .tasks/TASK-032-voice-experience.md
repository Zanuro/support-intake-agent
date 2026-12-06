# Voice experience: emails by voice, lower latency, hands-free

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Three voice improvements (README Potential improvements 6 and 10, plus hands-free), each test-first:
1. **Emails by voice**: spoken en/es/pt forms ("at"/"arroba", "dot"/"punto"/"ponto",
   "underscore"/"guion bajo", "dash"/"guion"/"hífen", spelled letters, digit words) normalised by code
   before validation; the voice read-back spells the address like ticket ids. Measure the speech
   eval's email round trip before and after.
2. **Lower voice latency**: measure stage by stage; sentence-pipelined TTS; warm-up (Whisper, Kokoro,
   one tiny Ollama request) before the greeting; barge-in in the terminal recorded in the record;
   Whisper on `mps` with automatic cpu fallback. Before/after p50/p95 per stage with N.
3. **Hands-free end-of-speech detection**: terminal `make voice HANDS_FREE=1` /
   `INTAKE_VOICE_MODE=hands_free` (silence ~0.8 s, max length kept, pure testable VAD); web
   "Hands-free" toggle with `AnalyserNode` RMS, failures as the existing paths.

## Acceptance criteria
- [x] `spoken_email()` in `domain/fields.py` (email part only): symbol words, spelled letters, digit words en/es/pt; a typed address with `@` taken as is; two plain words never glued (refused instead)
- [x] `speakable(text, language)` spells emails ("D, A, N, A; dot; …; at; …; dot; com", symbols per language); screen text unchanged
- [x] Speech eval email round trip: 10/12 (emails 0/2) → 12/12 (emails 2/2); separator probe 15/16
- [x] Replies spoken sentence by sentence, next sentence synthesised during playback; first-audio logged
- [x] Warm-up: Kokoro + Whisper in the voice startup checks; one Ollama request before the greeting (`make voice`), failure only logged
- [x] Barge-in: Enter / a typed line while the agent speaks stops playback (121–135 ms, N=5) and starts the turn; INFO `errors[]` `audio` / `reply_interrupted` (choice explained in README Key design decisions)
- [x] `INTAKE_STT_DEVICE=auto` (mps on macOS arm64); load or recognition failure on mps → cpu, `errors[]` `stt` / `device_fallback`
- [x] Latency before/after, N=24 per stage, STT and TTS separately, contention described (README Evaluation results)
- [x] `audio/vad.py`: stdlib-only detector (energy over adaptive noise floor + zero crossings), outcomes ended / no_speech / max_length, crop with margins; 13 unit tests on synthetic arrays
- [x] Terminal hands-free: `HANDS_FREE=1` / `INTAKE_VOICE_MODE`, `INTAKE_VOICE_SILENCE_S`, `INTAKE_VOICE_NO_SPEECH_S`; two misses pause it; INFO `audio` / `no_speech`
- [x] Web: "Hands-free" toggle; denied mic unticks + disables it; no speech → note, nothing uploaded; network error → existing note, mic not reopened; 5 Playwright tests with a run-time WAV (silence + voice-like tone / silence)
- [x] README: Progress, Key design decisions, Error handling, Evaluation results, Setup, Known issues, Potential improvements updated
- [x] `make check && make test` green, `make test-e2e` green, `make docker-test` green; `make test-integration` run once

## Not done (see README Known issues / improvements)
- Web `speechSynthesis` read-back still says emails as written
- Spanish / Portuguese spelled letter names ("be", "ele") are not parsed
- Natural customer-side spoken emails: Whisper merges "at" into the next word (1/9 in a `say` probe)
- Barge-in by voice (needs echo cancellation); neural VAD; streaming STT / LLM tokens
