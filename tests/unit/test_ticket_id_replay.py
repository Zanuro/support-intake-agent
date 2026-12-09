"""A replayed confirmation files the same ticket (TASK-074).

The web keeps no session state: the conversation travels in a signed token. Sending the confirming
"yes" twice with the same token (a double-click, a browser retry) closed the conversation twice
and gave the second close a new random ticket id, so the stored record could name a different
ticket from the one the customer was told. The ticket id now derives from the conversation id,
like the human-review reference: a conversation has exactly one ticket id."""

import random

from fastapi.testclient import TestClient

from intake_agent.clock import SPEAKABLE_ALPHABET, TICKET_ID_PREFIX, SpeakableTicketIds


def test_a_conversation_always_gets_the_same_speakable_ticket_id():
    ids = SpeakableTicketIds()

    first = ids.ticket_id("9c002eefe9cb4aada60e1e375feaa39b")

    assert first == SpeakableTicketIds().ticket_id("9c002eefe9cb4aada60e1e375feaa39b")
    assert first.startswith(TICKET_ID_PREFIX) and len(first) == len(TICKET_ID_PREFIX) + 6
    assert set(first.removeprefix(TICKET_ID_PREFIX)) <= set(SPEAKABLE_ALPHABET)


def test_different_conversations_get_different_ticket_ids():
    ids = SpeakableTicketIds()
    rng = random.Random(7)
    conversations = [f"{rng.getrandbits(128):032x}" for _ in range(2000)]

    assert len({ids.ticket_id(c) for c in conversations}) == len(conversations)


def test_a_replayed_yes_on_the_web_files_the_same_ticket(monkeypatch):
    monkeypatch.setenv("INTAKE_USE_FAKES", "true")
    monkeypatch.setenv("INTAKE_SESSION_SECRET", "0" * 64)
    from intake_agent.web.composition import local_app

    client = TestClient(local_app())
    token = client.post("/api/start", json={"language": "en"}).json()["token"]
    for message in [
        "NG-123456",
        "My tent pole snapped on the first night",
        "damaged item",
        "medium",
    ]:
        token = client.post("/api/turn", json={"token": token, "text": message}).json()["token"]

    first = client.post("/api/turn", json={"token": token, "text": "yes"}).json()["record"]
    again = client.post("/api/turn", json={"token": token, "text": "yes"}).json()["record"]

    assert first["ticket"]["ticket_id"] == again["ticket"]["ticket_id"]
    assert first["ticket"]["ticket_id"] in " ".join(t["text"] for t in again["turns"])
