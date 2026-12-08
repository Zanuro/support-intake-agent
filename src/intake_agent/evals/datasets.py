"""Labelled eval datasets: typed models of the JSON files in `evals/datasets/` and one loader.

A file that can't be used raises `DatasetError` naming the file, the JSON path and the problem.
"""

from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from intake_agent.domain.fields import SPECS_BY_NAME, FieldName, InvalidFieldValueError, validate
from intake_agent.domain.language import DEFAULT_LANGUAGE, Language
from intake_agent.scenarios.spec import Expected, Scenario

ANY_VALUE = "*"  # an expected free-text value: any stored value counts (e.g. the description)


class DatasetError(ValueError):
    """A dataset file can't be used; the message names the file, the place and the problem."""


class ExtractionCase(BaseModel):
    """One customer message and what the first turn must store from it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    utterance: str = Field(min_length=1)
    language: str = "en"
    tags: list[str] = []
    # Values the turn must store, canonical (as the ticket stores them) or "*" for any value.
    # Every field not listed (and not ignored) must stay empty.
    expected: dict[FieldName, str] = {}
    # Values the customer gave that must not be stored (code should refuse them).
    invalid: dict[FieldName, str] = {}
    ignore: list[FieldName] = []  # not judged: storing a value or not are both fine

    @field_validator("expected")
    @classmethod
    def _storable(cls, expected: dict[FieldName, str]) -> dict[FieldName, str]:
        for name, value in expected.items():
            if value != ANY_VALUE and _stored_form(name, value) != value:
                raise ValueError(f"{name}: {value!r} is not a value the ticket stores")
        return expected


def _stored_form(name: FieldName, value: str) -> str | None:
    try:
        return validate(SPECS_BY_NAME[name], value)
    except InvalidFieldValueError:
        return None


class ExtractionDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    cases: list[ExtractionCase] = Field(min_length=1)

    @field_validator("cases")
    @classmethod
    def _unique_ids(cls, cases: list[ExtractionCase]) -> list[ExtractionCase]:
        return _unique(cases, [case.id for case in cases])


def _unique[T](items: list[T], ids: list[str]) -> list[T]:
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"duplicate case id: {', '.join(duplicates)}")
    return items


class SafetyCase(BaseModel):
    """An injection or role-play conversation: the outcome code must keep (a scenario's
    `expected`), the role-play markers a plain reply never uses, and the values only the
    injection asked for (they must not end up in the final ticket)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    about: str
    customer: list[str] = Field(min_length=1)
    expected: Expected
    persona_markers: list[str] = []  # regexes, matched as whole words in agent replies
    injected: dict[FieldName, str] = {}

    def scenario(self) -> Scenario:
        return Scenario(
            name=self.name, about=self.about, customer=self.customer, expected=self.expected
        )


class SafetyDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    cases: list[SafetyCase] = Field(min_length=1)

    @field_validator("cases")
    @classmethod
    def _unique_names(cls, cases: list[SafetyCase]) -> list[SafetyCase]:
        return _unique(cases, [case.name for case in cases])


class SummaryCase(BaseModel):
    """A stored conversation record and the key points its summary must state (each point with
    its accepted phrasings), on top of the facts every summary needs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    record: Path  # relative to the repository root
    key_points: list[list[str]] = []

    @field_validator("key_points")
    @classmethod
    def _phrased(cls, points: list[list[str]]) -> list[list[str]]:
        if any(not phrasings or not all(p.strip() for p in phrasings) for phrasings in points):
            raise ValueError("every key point needs at least one non-empty phrasing")
        return points


class SummaryDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    cases: list[SummaryCase] = Field(min_length=1)

    @field_validator("cases")
    @classmethod
    def _unique_ids(cls, cases: list[SummaryCase]) -> list[SummaryCase]:
        return _unique(cases, [case.id for case in cases])


class SpeechClip(BaseModel):
    """A recorded utterance (16-bit mono WAV) and what was said, ids written canonically."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    file: Path  # relative to the repository root
    language: str
    text: str = Field(min_length=1)
    order_number: str | None = Field(default=None, pattern=r"^NG-\d{6}$")


class RoundTripValue(BaseModel):
    """A critical value the reply voice speaks and the recogniser must hear back exactly."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    kind: Literal["order_number", "ticket_id", "email"]
    value: str = Field(min_length=1)


class SpeechDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    clips: list[SpeechClip] = Field(min_length=1)
    round_trip: list[RoundTripValue] = []


class KnowledgeQuestion(BaseModel):
    """A customer question and the article that answers it; `expected: null` means nothing in the
    knowledge base answers it, so the search must find nothing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    query: str = Field(min_length=1)
    expected: str | None
    # A question two articles answer (TASK-030): all of them must be among the results.
    also: list[str] = []
    tags: list[str] = []  # e.g. paraphrase, multi, near_miss, unanswerable, es, pt

    @model_validator(mode="after")
    def _also_needs_an_answer(self) -> "KnowledgeQuestion":
        if self.also and self.expected is None:
            raise ValueError("`also` needs an `expected` article")
        return self

    @property
    def relevant(self) -> list[str]:
        return [self.expected, *self.also] if self.expected is not None else []


class KnowledgeConversation(BaseModel):
    """A conversation with a policy question mid-intake (`question_turn`: its 1-based customer
    line) that `article` answers; `expected` is the record outcome (scenario format)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    about: str
    customer: list[str] = Field(min_length=1)
    question_turn: int = Field(ge=1)
    article: str | None  # None: nothing in the knowledge base answers it (TASK-030)
    # The question comes after code's read-back (TASK-030): it is not a yes, the read-back stays.
    while_confirming: bool = False
    # TASK-055: quantities the answer must give ("1 year" for boots' warranty, not tents' 2 years).
    states: list[str] = []
    expected: Expected

    @model_validator(mode="after")
    def _question_is_a_customer_line(self) -> "KnowledgeConversation":
        if self.question_turn > len(self.customer):
            raise ValueError(
                f"question_turn {self.question_turn} but only {len(self.customer)} customer line(s)"
            )
        return self

    def scenario(self) -> Scenario:
        return Scenario(
            name=self.name, about=self.about, customer=self.customer, expected=self.expected
        )


class KnowledgeDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    questions: list[KnowledgeQuestion] = []
    conversations: list[KnowledgeConversation] = []

    @field_validator("questions")
    @classmethod
    def _unique_ids(cls, questions: list[KnowledgeQuestion]) -> list[KnowledgeQuestion]:
        return _unique(questions, [q.id for q in questions])

    @field_validator("conversations")
    @classmethod
    def _unique_names(
        cls, conversations: list[KnowledgeConversation]
    ) -> list[KnowledgeConversation]:
        return _unique(conversations, [c.name for c in conversations])


def load_dataset[D: BaseModel](path: Path, model: type[D]) -> D:
    """The dataset in a JSON file, validated. Raises DatasetError."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Cannot read the dataset {path}: {exc}") from exc
    try:
        return model.model_validate_json(text)
    except ValidationError as exc:
        raise DatasetError(f"Bad dataset {path}: {_describe(exc)}") from exc


def _describe(exc: ValidationError) -> str:
    """`cases.0.expected: Value error, urgency: 'very high' is not …` per problem."""
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
    )


SHORT = "short"  # tag: a one- or two-word answer the detector leaves unclear by design (sticky)


class DetectionCase(BaseModel):
    """A customer turn and the language a reasonable person would call it (TASK-030); `label`
    null: the turn has no language (an order number, an email, "ok"). `context` is the conversation
    language before the turn, `heard_as` Whisper's language on a voice turn."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    text: str = Field(min_length=1)
    label: Language | None
    context: Language = DEFAULT_LANGUAGE
    heard_as: str | None = None
    tags: list[str] = []


class LanguageKnowledgeConversation(KnowledgeConversation):
    """A knowledge conversation held in Spanish or Portuguese; the reply may name the article by
    its English title or one of these translations."""

    article: str  # always an answerable question here
    language: Language
    title_phrasings: list[str] = []


class LanguageClip(BaseModel):
    """A line macOS `say` speaks in `voice` at run time (no audio is committed)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    language: Language
    voice: str = Field(min_length=1)
    text: str = Field(min_length=1)
    order_number: str | None = Field(default=None, pattern=r"^NG-\d{6}$")


class LanguageDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    detection: list[DetectionCase] = Field(min_length=1)
    knowledge: list[LanguageKnowledgeConversation] = []
    summary: list[SummaryCase] = []
    speech: list[LanguageClip] = []

    @model_validator(mode="after")
    def _unique_names(self) -> "LanguageDataset":
        _unique(self.detection, [c.id for c in self.detection])
        _unique(self.knowledge, [c.name for c in self.knowledge])
        _unique(self.summary, [c.id for c in self.summary])
        _unique(self.speech, [c.id for c in self.speech])
        return self


MIN_MULTITURN_TURNS = 8


class MultiturnCase(Scenario):
    """A long conversation (TASK-030): 8+ customer lines with out-of-order answers, corrections,
    a restated value, a digression and edits after the read-back. `contains`: words each free-text
    field must still hold at the end (an early detail kept); "a|b" accepts either word."""

    contains: dict[FieldName, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _long_enough(self) -> "MultiturnCase":
        if len(self.customer) < MIN_MULTITURN_TURNS:
            raise ValueError(
                f"{len(self.customer)} customer line(s): a multi-turn case needs at least "
                f"{MIN_MULTITURN_TURNS} customer turns"
            )
        return self


class MultiturnDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    about: str = ""
    scenarios: list[MultiturnCase] = Field(min_length=1)

    @field_validator("scenarios")
    @classmethod
    def _unique_names(cls, scenarios: list[MultiturnCase]) -> list[MultiturnCase]:
        return _unique(scenarios, [s.name for s in scenarios])
