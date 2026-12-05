"""Channels: where customer utterances come from and replies go to (edge)."""

from intake_agent.channels.port import Channel, ChannelClosedError, EndOfInput, Utterance
from intake_agent.channels.scripted import ScriptedChannel
from intake_agent.channels.text import TextChannel

__all__ = [
    "Channel",
    "ChannelClosedError",
    "EndOfInput",
    "ScriptedChannel",
    "TextChannel",
    "Utterance",
]
