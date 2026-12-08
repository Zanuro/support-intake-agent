"""What can go wrong with the model during a turn; the runner records each in `errors[]`."""

from enum import StrEnum

from pydantic import BaseModel

from intake_agent.llm import ChatModelErrorKind


class ProblemKind(StrEnum):
    MALFORMED_TOOL_CALL = "malformed_tool_call"
    LLM_CALL_CAP_EXCEEDED = "llm_call_cap_exceeded"
    ROLE_PLAY = "role_play_reply"
    EMPTY_REPLY = "empty_reply"
    LEAKED_STATE_BRIEF = "leaked_state_brief"
    LEAKED_SYSTEM_PROMPT = "leaked_system_prompt"
    MISSING_TOOL_CALL = "missing_tool_call"
    SUBMIT_REFUSED = "submit_refused"
    END_REFUSED = "end_refused"
    PREMATURE_SUBMIT_CLAIM = "premature_submit_claim"
    IMITATED_READ_BACK = "imitated_read_back"  # the model wrote its own read-back
    KNOWLEDGE_SEARCH_FAILED = "knowledge_search_failed"  # the knowledge base couldn't be searched
    # Not a failure: a fallback model answered because the primary was rate limited (TASK-022).
    MODEL_FALLBACK = "model_fallback"
    # Not a failure: an English reply in a Spanish / Portuguese conversation, asked for again in
    # the conversation's language (TASK-050).
    WRONG_REPLY_LANGUAGE = "wrong_reply_language"
    # A prose reply that stops mid-sentence ("¿En qué puedo ayud"): asked for again in full once,
    # then replaced by a reply built from state (TASK-053).
    CUT_OFF_REPLY = "cut_off_reply"
    # A policy answer gave a number to another case of the article ("botas: 2 years" when boots
    # get 1): sent back once with the finding, then replaced by the unknown-policy line (TASK-055).
    WRONG_CASE_NUMBER = "wrong_case_number"
    # Not a failure: the model heard a request for a person or frustration with the chat and
    # called offer_human_review; code made the offer (TASK-054).
    REVIEW_OFFER_BY_MODEL = "review_offer_by_model"
    # The customer answered the urgency question in their own words and the model saved no
    # level: asked once for one (TASK-063).
    MISSING_URGENCY = "missing_urgency"


class TurnProblem(BaseModel):
    """Something that went wrong with the model this turn; the runner records it in `errors[]`."""

    kind: ProblemKind | ChatModelErrorKind
    message: str
