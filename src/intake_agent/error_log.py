"""Recording a failure: an `errors[]` entry in the conversation record plus a log line.

PRD contract 10: error messages can quote customer text (a raw tool call, a rejected summary), so
the warning names only the conversation, the stage and the kind; the message goes to debug level.
"""

import logging
from datetime import datetime

from intake_agent.domain.record import ConversationRecord, ErrorEntry, ErrorStage

log = logging.getLogger("intake_agent")


def record_error(
    record: ConversationRecord,
    at: datetime,
    stage: ErrorStage,
    kind: str,
    message: str,
    *,
    level: int = logging.WARNING,
) -> None:
    """`level`: WARNING for failures (vendor down, storage, channel); INFO for ordinary model
    slips the conversation recovers from (a refused submit, a malformed tool call)."""
    record.errors.append(ErrorEntry(at=at, stage=stage, kind=kind, message=message))
    log.log(
        level,
        "conversation %s: %s error %s",
        record.conversation_id,
        stage,
        kind,
        extra={"stage": str(stage), "kind": kind},
    )
    log.debug("conversation %s: %s error %s: %s", record.conversation_id, stage, kind, message)
