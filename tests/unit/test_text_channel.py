import asyncio
import io

from intake_agent.channels import EndOfInput, TextChannel, Utterance


async def test_reads_customer_lines_skips_blank_ones_and_reports_end_of_input():
    channel = TextChannel(io.StringIO("\n  \n NG-123456 \n"), io.StringIO())

    assert await channel.receive() == Utterance(text="NG-123456")
    assert await channel.receive() == EndOfInput()


async def test_replies_are_printed_for_the_customer():
    output = io.StringIO()
    channel = TextChannel(io.StringIO(""), output)

    await channel.send("What's your order number?")

    assert "What's your order number?" in output.getvalue()


class BrokenInput(io.StringIO):
    def readline(self, size=-1):
        raise OSError("input/output error")


async def test_unreadable_input_is_treated_as_the_customer_leaving():
    channel = TextChannel(BrokenInput(), io.StringIO())

    assert await asyncio.wait_for(channel.receive(), timeout=5) == EndOfInput()
