# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The strong model's one structured answer to a question (plan D42 step 5,
D43): a metric query, a listing, "no metric fits" with a drafted metric,
"no dimension or join for this", or an answer about the ontology itself;
the messages that ask for it, and the check of its names against what the
gateway listed (step 6).

In a conversation the model is shown its earlier turns (:class:`Earlier`):
each question, answer, query and the rows the turn showed. A change of an
earlier query is planned from that query, and a reply about what was shown
needs none: ``redraw`` shows an earlier result another way, ``about_result``
answers a question about it, and ``no_earlier_turn`` says that a question
which refers to an earlier answer has none to refer to.

When the system's documents offer the question passages (HWORKS-3942 plan
D8), the model is shown them and answers a :class:`DocumentPlan`: a sixth
kind, ``document``, answered from the passages with citations, and a query
that may ask for the documents beside its result (``with_documents``) and
names the statements of documents that decided it (``used``). Without
passages the messages and the schema are those of a system without
documents."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from auto_ontology.hopsworks.semantic_project import (
    GatewayMetric,
    GroupBy,
    QueryRequest,
)
from auto_ontology.retrieval.semantic_chat.citations import CitedStatement
from auto_ontology.retrieval.semantic_chat.documents import Offered, prompt_part
from auto_ontology.utils.llm_invoke import StrictLLMOutputModel

METRIC_QUERY = "metric_query"
LISTING = "listing"
NO_METRIC = "no_metric_fits"
NO_DIMENSION = "no_dimension"
INFORMATION = "information"
#: An earlier turn's result shown another way, from its rows, with no query.
REDRAW = "redraw"
#: A question about an earlier turn's result, answered from its rows.
ABOUT_RESULT = "about_result"
#: A question that refers to an earlier turn of a conversation that has none.
NO_EARLIER_TURN = "no_earlier_turn"
#: The kinds of a reply about what an earlier turn showed.
EARLIER_KINDS = (REDRAW, ABOUT_RESULT)
KINDS = (
    METRIC_QUERY,
    LISTING,
    NO_METRIC,
    NO_DIMENSION,
    INFORMATION,
    REDRAW,
    ABOUT_RESULT,
    NO_EARLIER_TURN,
)
DOCUMENT = "document"
#: The kinds of a question the documents offer passages.
DOCUMENT_KINDS = (*KINDS, DOCUMENT)
OPERATORS = frozenset(
    {
        "=",
        "!=",
        "<>",
        "<",
        "<=",
        ">",
        ">=",
        "IN",
        "NOT IN",
        "IS NULL",
        "IS NOT NULL",
        "LIKE",
    }
)
#: Characters of the user message, at most.
PROMPT_LIMIT = 40_000
#: The conversation as the plan is shown it: the turns the conversation's
#: history keeps (its last five), each question clipped to
#: :data:`CONTEXT_QUESTION_CHARS` characters, each answer to
#: :data:`CONTEXT_ANSWER_CHARS`, each result to its columns and first
#: :data:`CONTEXT_ROWS` rows, a value to :data:`CONTEXT_VALUE_CHARS`; and
#: :data:`CONTEXT_CHARS` in all, the oldest turns left out first.
CONTEXT_CHARS = 8_000
CONTEXT_QUESTION_CHARS = 300
CONTEXT_ANSWER_CHARS = 500
CONTEXT_ROWS = 8
CONTEXT_VALUE_CHARS = 60
#: The chart types a redraw may ask for, ``table`` for the rows as a table.
REDRAW_TYPES = ("bar", "hbar", "line", "area", "grouped-bar", "delta", "kpi", "table")
_DESCRIPTION_CHARS = 160
_LISTING_LIMIT = 80
_TEMPLATE_NAME = re.compile(r"(?:Dimension|TimeDimension|Entity)\(\s*'([^']+)'")

_SYSTEM = """\
You answer a question about data with one query of a semantic layer, or say \
why no query answers it. Choose one kind:

- metric_query: one or more listed metrics. Each group_by, filter and \
order_by name must be in the group-by set of every metric of the query.
- listing: the question asks for rows or values rather than an aggregate. \
group_by and filters only from "Group-bys for listings", no metrics. \
every_row true lists every row, false each distinct combination once.
- no_metric_fits: no listed metric measures what is asked, but a semantic \
model shown has the columns to compute it. Draft one metric in draft, and \
write the query as if it existed: metrics [the draft's name], with group_by \
and filters its semantic model offers. A filter, group-by or time range the \
question adds belongs in the query and is never a reason to draft: the sales \
of one region are a listed sales metric with a filter on the region.
- no_dimension: a listed metric measures it, but the question groups or \
filters by something no listed group-by covers (no dimension, or no join). \
Say in missing what has to be added to the semantic project. A drafted \
metric cannot add a dimension.
- information: a question about the ontology itself (what a term means, \
which metrics or tables there are), answered in answer from the ontology \
shown, with no query.
- redraw: the question asks to see an earlier turn's result another way (a \
chart, another chart type, a table) and that result's columns hold what it \
asks for. No query. refers_to is that turn and chart says how: type one of \
bar, hbar, line, area, grouped-bar, delta, kpi or table, and x, y and hue \
columns of that result, or null to have them chosen: x the categories or \
the time, y the numbers, whichever way the chart is drawn. When the result \
lacks what is asked (it is not by month, say), write the query instead.
- about_result: a question about an earlier turn's result or what it means \
(which is largest, why one is lower, what a column counts). No query: it is \
answered from that result's rows and the definitions. refers_to is that \
turn; answer is null.
- no_earlier_turn: the question refers to an earlier answer ("this", "it", \
"graph this", "by month") and the conversation has no earlier turn.

The conversation:
- Its earlier turns are shown, numbered, each with the question, the answer, \
the query and the result it showed. "Question as asked" is the member's own \
words; "As a standalone question" is a rewrite of it for searching, which \
may leave out or add something: plan from the question as asked and the \
conversation.
- A question that changes an earlier turn's query (by month, only 2025, top \
5 instead, and for Georgia?) is a metric_query or a listing built from that \
query: keep its metrics, group-bys, filters, time range and order, and \
change only what the question changes. refers_to is that turn.
- A question that asks something new is planned from nothing: it keeps no \
metric, group-by, filter or time range of an earlier turn, and refers_to is \
null.

Names and values:
- Use names exactly as listed; never make one up. A time group-by takes one \
of its grains as a suffix, as metric_time__month. A period of the metric's \
own time (by month, per year) is metric_time with that grain; another time \
group-by only for another date the question names.
- A group-by marked (entity) returns the key's ids, which name nothing to a \
reader. For "which X" or "per X", group by a dimension of that entity that \
names it (a name, code or label, as store__region__region_code rather than \
store__region); group by the entity only when the question \
asks for ids or no dimension of it names it.
- filters: group_by, op (one of = != < <= > >= IN, NOT IN, LIKE, IS NULL, \
IS NOT NULL) and value as a JSON literal: "Delivered", 20, ["SE", "NO"], or \
null for IS NULL.
- where only for what filters cannot say (OR, expressions), in the form \
{{ Dimension('order__status') }} = 'Delivered'.
- having filters on a metric's value: metric, op, value.
- order_by names a metric or a group-by of the query; a leading - sorts \
descending. Set limit for a top or bottom few, otherwise null.
- time_start and time_end bound metric_time, inclusive ISO dates, for a \
period the question names; only with metrics whose set lists metric_time.
- A value under "Values named in the question" is filtered on with its \
group-by and that exact value.
- Never use a name listed under "Not to be used".

A drafted metric:
- simple: semantic_model, agg (sum, count, count_distinct, min, max or \
average), expr over that model's own columns, agg_time_dimension when the \
model has a time dimension (or entity__dimension one join away), and an \
optional filter in the template form.
- ratio: numerator and denominator, two listed metrics.
- derived: expr over input metrics, each named in metrics.
- filter applies to the whole metric, to a ratio's numerator and denominator \
alike. A share of a subset is therefore a simple metric: average of CASE WHEN \
<condition> THEN 1 ELSE 0 END.
- name in snake_case and not a listed metric's; label and description say \
what it measures. Never read a column marked pii.

Counts:
- counts names what a question that asks how many counts: the Term of the \
ontology or of a statement of the documents that names it (Customer, \
Backorder), else the thing as the question says it, singular; null for any \
other question.
- A count is answered only by a metric that counts that very thing: the rows \
of its semantic model are it, as its label, its description and the Term of \
the model say. A count of something else is never an answer, not even the \
closest one: a count of orders does not count backorders. A kind of the \
thing a metric counts is counted with a filter that selects the kind. When \
no listed metric counts the thing, the kind is no_metric_fits, with a draft \
only over a semantic model whose rows are the thing, and with no such model \
no draft.

explanation says in one sentence what the query computes and any \
assumption made."""

_DOCUMENTS = """

The organization's documents:
- document: a further kind, for a question the passages of the \
documents shown answer with no query (what a term means, how a process \
runs, what a rule says), in the question's own language. Write the answer \
in statements, one or two sentences each, source "document", with the \
numbers of the passages that state it in passages and the labels of the \
statements from documents it rests on in items, never in its text, and in \
sentences the numbers of the sentences of those passages it rests on, as \
3.2 for the second sentence of passage [3], whatever their language: the \
answer quotes them from the passage. Say only what the passages state. stated is true for a statement the passages state; a statement that \
says the documents do not state something has stated false and cites no \
passage or statement. When the passages do not state what is asked, the \
answer is that one statement, with nothing on what else they state. A \
question about what a term means is a document question when a \
passage states it. A question that also asks for a number, a total or rows \
of the data is never a document question: it is a metric_query or a \
listing with with_documents true. Nor is a question for the values a \
group-by for listings holds (which statuses the orders have, which \
categories there are), even when a passage lists them: the data is the \
system of record and the documents describe it, so it is a listing, with \
with_documents true when the passages state them too.
- with_documents: true for a metric_query or a listing whose answer should \
also say what the documents state about the question (a definition, a \
rule, a step of a process it asks about); the answer is then written once \
the query has run. Also true for no_metric_fits and no_dimension when the \
question asks what the documents state too: the answer then says what \
they state and why the data could not answer. false otherwise.
- used: the labels of the statements from documents that decided a \
metric, group-by, filter or time range of the query, [] when none did. A \
rule or a definition the documents state decides between metrics, \
dimensions and filters as the question's own words would.
- statements: [] unless the kind is document.
- A question the documents do not answer is planned as without them."""


class PlanFilter(StrictLLMOutputModel):
    group_by: str
    op: str
    value: str | None


class PlanHaving(StrictLLMOutputModel):
    metric: str
    op: str
    value: str


class DraftMetric(StrictLLMOutputModel):
    """A metric the model drafts for a question no metric answers."""

    name: str
    label: str
    description: str
    type: str
    semantic_model: str | None
    agg: str | None
    expr: str | None
    agg_time_dimension: str | None
    numerator: str | None
    denominator: str | None
    metrics: list[str]
    filter: str | None


class ChartAsked(StrictLLMOutputModel):
    """How a redraw shows an earlier result: a chart type of
    :data:`REDRAW_TYPES` and its columns, ``None`` to have them chosen."""

    type: str
    x: str | None
    y: str | None
    hue: str | None


class SemanticPlan(StrictLLMOutputModel):
    """The model's reply."""

    kind: str
    metrics: list[str]
    group_by: list[str]
    filters: list[PlanFilter]
    where: list[str]
    having: list[PlanHaving]
    order_by: list[str]
    limit: int | None
    time_start: str | None
    time_end: str | None
    every_row: bool
    draft: DraftMetric | None
    missing: str | None
    answer: str | None
    #: What a question that asks how many counts, as a Term names it;
    #: ``None`` for any other question.
    counts: str | None
    #: The number of the earlier turn the reply is about or builds on.
    refers_to: int | None
    #: How a redraw shows the earlier result.
    chart: ChartAsked | None
    explanation: str


class DocumentPlan(SemanticPlan):
    """The model's reply when documents are offered."""

    with_documents: bool
    used: list[str]
    statements: list[CitedStatement]


#: ``(messages, schema) -> reply or None``, as
#: :func:`~auto_ontology.utils.llm_invoke.invoke_with_structured_output`
#: with a client bound.
Ask = Callable[[list[BaseMessage], type[SemanticPlan]], SemanticPlan | None]


@dataclass(frozen=True)
class Anchor:
    """A name in the question resolved to a stored value of a group-by."""

    phrase: str
    group_by: str
    value: str


@dataclass(frozen=True)
class Personal:
    """What chat never groups, filters, orders or limits by (plan D46,
    revised for keys): a group-by over a column tagged PII and an entity
    over a key tagged PII, each under any entity path, as ``customer`` or
    ``order__customer``, primary or foreign. A dimension reached through
    such an entity, as ``customer__customer_category``, only joins through
    the key and is not covered."""

    group_bys: frozenset[str] = frozenset()
    entities: frozenset[str] = frozenset()

    def covers(self, name: str) -> bool:
        # The whole name too: a dimension may itself be called ``year``.
        name = name.lower()
        return any(self._covers(spelled) for spelled in {name, _base(name)})

    def _covers(self, name: str) -> bool:
        if name in self.group_bys or name.rpartition("__")[2] in self.entities:
            return True
        return "__".join(name.split("__")[-2:]) in self.group_bys

    def __bool__(self) -> bool:
        return bool(self.group_bys or self.entities)


@dataclass(frozen=True)
class Earlier:
    """An earlier turn of the conversation: its number in the plan's prompt,
    the question as asked, the answer's text, its kind and query, and the
    result it showed: the columns and every row of the chart or table
    (``shown`` says which; ``None`` when it showed none). ``withheld`` says
    why the rows are neither shown to a model nor drawn again: they read
    what is personal data now."""

    number: int
    question: str
    answer: str
    kind: str | None = None
    request: QueryRequest | None = None
    shown: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[Mapping[str, Any], ...] = ()
    #: The title of the chart it showed.
    title: str | None = None
    withheld: str | None = None
    #: For a turn that showed an earlier turn's result again, the question
    #: that result answers.
    answers: str | None = None
    #: The id the answer's message is kept under.
    message_id: str | None = None

    @property
    def subject(self) -> str:
        """The question the rows this turn showed answer."""
        return self.answers or self.question

    def reference(self) -> dict[str, Any]:
        """What an answer that refers to this turn records of it: its number,
        its answer's message id and the question its rows answer."""
        return {
            "turn": self.number,
            "message_id": self.message_id,
            "question": self.subject,
        }


@dataclass
class Offer:
    """What one question is shown: names from the gateway, the rest from
    the graph."""

    question: str
    metrics: list[GatewayMetric]
    #: Each shown metric's group-bys, as the gateway listed them.
    group_bys: dict[str, list[GroupBy]]
    #: Group-bys a listing may use.
    listing: list[GroupBy]
    anchors: list[Anchor] = field(default_factory=list)
    #: Semantic models a draft may read, as the tables of
    #: :func:`~auto_ontology.dal.metrics.fetch_semantic_context`.
    tables: list[dict[str, Any]] = field(default_factory=list)
    terms: list[dict[str, Any]] = field(default_factory=list)
    saved: list[dict[str, Any]] = field(default_factory=list)
    #: What is never used, and never shown (plan D46).
    personal: Personal = field(default_factory=Personal)
    today: str = ""
    instructions: str = ""
    evidence: str = ""
    #: What the system's documents offer the question; ``None`` without
    #: documents or when they offer no passage.
    documents: Offered | None = None
    #: The question in the member's own words, when ``question`` is its
    #: standalone rewrite.
    asked: str = ""
    #: The earlier turns of the conversation, oldest first; ``None`` for a
    #: question asked outside one.
    conversation: Sequence[Earlier] | None = None


def instructions(
    custom_prompts: str | None, acronyms: Sequence[Mapping[str, Any]] | None
) -> str:
    """The organization's custom prompts and acronyms as a section of the
    question, ``""`` when neither is set."""
    parts = []
    if text := (custom_prompts or "").strip():
        parts.append(f"ORGANIZATION INSTRUCTIONS\n{text}")
    definitions = [
        f"- {name}: {(entry.get('description') or '').strip()}"
        for entry in acronyms or []
        if (name := (entry.get("name") or "").strip())
    ]
    if definitions:
        parts.append(
            "GLOSSARY\nDefinitions the user's organization has registered. Use "
            "them to resolve abbreviations, shortcuts, and internal jargon in the "
            "question.\n" + "\n".join(definitions)
        )
    return "\n\n".join(parts)


def _clip(text: Any, limit: int = _DESCRIPTION_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _group_by_text(group_by: GroupBy) -> str:
    if group_by.time:
        return f"{group_by.name} (time: {'|'.join(group_by.grains) or 'any grain'})"
    if group_by.type == "ENTITY":
        return f"{group_by.name} (entity)"
    return group_by.name


def group_by_list(group_bys: Sequence[GroupBy], personal: Personal) -> str:
    """``group_bys`` as a prompt lists a group-by set, without those that
    read personal data."""
    return ", ".join(
        _group_by_text(g) for g in group_bys if not personal.covers(g.name)
    )


def _table_text(table: Mapping[str, Any]) -> str | None:
    model = table.get("semantic_model")
    if not model:
        return None
    keys = set(table.get("pk") or ())
    columns = []
    for column in table.get("columns") or ():
        notes = [str(column.get("data_type") or "?")]
        if column["name"] in keys:
            notes.append("key")
        if column.get("pii"):
            notes.append("pii")
        columns.append(f"{column['name']} ({', '.join(notes)})")
    head = f"- {model}" + (f" ({table['term']})" if table.get("term") else "")
    return f"{head}: {', '.join(columns)}"


def request_text(request: QueryRequest) -> str:
    """``request`` as compact JSON without its empty parts."""
    shown = {
        key: value
        for key, value in request.record().items()
        if value not in (None, [], {}) and not (key == "apply_group_by" and value)
    }
    return json.dumps(shown, default=str, ensure_ascii=False)


_SHOWN = {
    "table": "a table",
    "kpi": "a figure",
    "bar": "a bar chart",
    "hbar": "a horizontal bar chart",
    "line": "a line chart",
    "area": "an area chart",
    "grouped-bar": "a grouped bar chart",
    "delta": "a chart of the changes",
}


def shown_as(shown: str) -> str:
    """How a result shown as ``shown``, a chart type or ``table``, is
    named in a sentence."""
    return _SHOWN.get(shown, f"a {shown} chart")


def _cell(value: Any) -> Any:
    return _clip(value, CONTEXT_VALUE_CHARS) if isinstance(value, str) else value


def _turn_text(turn: Earlier) -> str:
    lines = [
        f"Turn {turn.number}. Asked: {_clip(turn.question, CONTEXT_QUESTION_CHARS)}"
    ]
    if turn.answer:
        lines.append(f"Answered: {_clip(turn.answer, CONTEXT_ANSWER_CHARS)}")
    if turn.request is not None:
        lines.append(f"Query ({turn.kind}): {request_text(turn.request)}")
    elif turn.kind:
        lines.append(f"Kind: {turn.kind}, no query")
    if turn.withheld:
        lines.append(f"Result: not shown here, {turn.withheld}")
    elif turn.shown:
        rows = turn.rows[:CONTEXT_ROWS]
        lines.append(
            f"Result shown as {shown_as(turn.shown)}: {len(turn.rows)} rows, columns "
            f"{', '.join(turn.columns)}"
            + (f"; the first {len(rows)}:" if len(rows) < len(turn.rows) else ":")
        )
        lines += [
            "  "
            + json.dumps(
                {key: _cell(value) for key, value in row.items()},
                default=str,
                ensure_ascii=False,
            )
            for row in rows
        ]
    else:
        lines.append("Result: no rows shown")
    return "\n".join(lines)


def conversation_part(turns: Sequence[Earlier]) -> str:
    """The earlier turns as the plan's prompt shows them, within
    :data:`CONTEXT_CHARS`: the newest turn always, clipped if it must be,
    and the older ones while they fit."""
    if not turns:
        return "The conversation so far: none, this is its first question."
    texts = [_turn_text(turn) for turn in turns]
    budget = CONTEXT_CHARS
    kept: list[str] = []
    for text in reversed(texts):
        if kept and len(text) + 2 > budget:
            break
        kept.append(text[:budget])
        budget -= len(text) + 2
    head = "The conversation so far, oldest first"
    if len(kept) < len(texts):
        head += f" (turns 1 to {len(texts) - len(kept)} left out for length)"
    return f"{head}:\n" + "\n\n".join(reversed(kept))


def messages(offer: Offer) -> list[BaseMessage]:
    """The messages that ask the strong model for a :class:`SemanticPlan`.
    Parts at the end are dropped until the user message fits
    :data:`PROMPT_LIMIT`; the conversation is bounded by itself
    (:func:`conversation_part`)."""
    sets: dict[tuple[str, ...], str] = {}
    lines = [f"Today: {offer.today}" if offer.today else ""]
    if offer.conversation is None:
        lines.append(f"Question: {offer.question}")
    else:
        asked = offer.asked or offer.question
        lines += ["", conversation_part(offer.conversation), ""]
        lines.append(f"Question as asked: {asked}")
        if offer.question != asked:
            lines.append(f"As a standalone question: {offer.question}")
    if offer.evidence:
        lines.append(f"Evidence: {offer.evidence}")
    if offer.instructions:
        lines += ["", offer.instructions]
    if offer.anchors:
        lines += ["", "Values named in the question:"]
        lines += [
            f'- "{a.phrase}": {a.group_by} = {json.dumps(a.value)}'
            for a in offer.anchors
        ]
    lines += ["", "Metrics, each with its group-by set:"]
    for metric in offer.metrics:
        key = tuple(g.name for g in offer.group_bys.get(metric.name, []))
        label = sets.setdefault(key, f"G{len(sets) + 1}")
        line = f"- {metric.name} ({label})"
        if metric.label and metric.label != metric.name:
            line += f": {metric.label}."
        if metric.description:
            line += f" {_clip(metric.description)}"
        lines.append(line)
    if not offer.metrics:
        lines.append("(none)")
    lines += ["", "Group-by sets:"]
    shown_sets = {}
    for metric in offer.metrics:
        key = tuple(g.name for g in offer.group_bys.get(metric.name, []))
        shown_sets.setdefault(sets[key], offer.group_bys.get(metric.name, []))
    for label, group_bys in shown_sets.items():
        lines.append(f"{label}: {group_by_list(group_bys, offer.personal) or '(none)'}")
    lines += ["", "Group-bys for listings (no metric):"]
    for group_by in offer.listing[:_LISTING_LIMIT]:
        if offer.personal.covers(group_by.name):
            continue
        line = f"- {_group_by_text(group_by)}"
        if group_by.label:
            line += f": {group_by.label}."
        if group_by.description:
            line += f" {_clip(group_by.description)}"
        lines.append(line)
    if offer.personal:
        never = sorted(offer.personal.group_bys | offer.personal.entities)
        lines += [
            "",
            "Not to be used, they read personal data: "
            f"{', '.join(never)}, and these entities under any path",
        ]
    head = "\n".join(lines).strip()
    if offer.documents:
        # Before the parts dropped first: the answer cites these by number.
        head += "\n\n" + prompt_part(offer.documents)
    tail_parts: list[str] = []
    if offer.saved:
        tail_parts.append(
            "Saved questions:\n"
            + "\n".join(
                f'- "{_clip(s["question"], 200)}": {json.dumps(s["query"], sort_keys=True)}'
                for s in offer.saved
            )
        )
    tables = [text for text in map(_table_text, offer.tables) if text]
    if tables:
        tail_parts.append("Semantic models and their columns:\n" + "\n".join(tables))
    if offer.terms:
        tail_parts.append(
            "Ontology:\n"
            + "\n".join(
                f"TERM {t['name']}"
                + (f": {_clip(t['description'], 300)}" if t.get("description") else "")
                + (
                    f" Synonyms: {', '.join(t['synonyms'])}."
                    if t.get("synonyms")
                    else ""
                )
                for t in offer.terms
            )
        )
    budget = PROMPT_LIMIT - len(head)
    kept = []
    for part in tail_parts:
        if len(part) + 2 > budget:
            break
        kept.append(part)
        budget -= len(part) + 2
    text = "\n\n".join([head, *kept])[:PROMPT_LIMIT]
    system = _SYSTEM + _DOCUMENTS if offer.documents else _SYSTEM
    return [SystemMessage(content=system), HumanMessage(content=text)]


def repair(
    asked: list[BaseMessage],
    reply: SemanticPlan,
    reason: str,
    *,
    citations: bool = False,
    told: str | None = None,
) -> list[BaseMessage]:
    """``asked`` with the refused reply and why, for the next attempt; with
    ``citations``, a reply whose citations did not check out; with ``told``,
    that message instead of a refusal's."""
    if told is None and citations:
        told = (
            f"The answer's citations do not check out: {reason}\n"
            "Answer again citing only the passages and statements shown, or "
            "choose another kind."
        )
    elif told is None:
        told = (
            f"The semantic layer refused that: {reason}\n"
            "Answer again with only the listed names, or choose another kind."
        )
    return [
        *asked,
        AIMessage(content=reply.model_dump_json()),
        HumanMessage(content=told),
    ]


def _value(text: str | None) -> Any:
    """A filter's value from the model's JSON literal; the text itself when
    it is not one."""
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def request_of(plan: SemanticPlan) -> QueryRequest:
    """The query a metric query or a listing asks for."""
    listing = plan.kind == LISTING
    time_range = (
        (plan.time_start or None, plan.time_end or None)
        if (plan.time_start or plan.time_end) and not listing
        else None
    )
    return QueryRequest(
        metrics=() if listing else tuple(m.strip() for m in plan.metrics if m.strip()),
        group_by=tuple(g.strip() for g in plan.group_by if g.strip()),
        where=tuple(w.strip() for w in plan.where if w.strip()),
        filters=tuple(
            (f.group_by.strip(), f.op.strip().upper(), _value(f.value))
            for f in plan.filters
        ),
        having=()
        if listing
        else tuple(
            (h.metric.strip(), h.op.strip(), _value(h.value)) for h in plan.having
        ),
        order_by=tuple(o.strip() for o in plan.order_by if o.strip()),
        limit=plan.limit if plan.limit and plan.limit > 0 else None,
        time_range=time_range,
        apply_group_by=not (listing and plan.every_row),
    )


def _base(name: str) -> str:
    """``name`` without a trailing grain or date part. An entity path that
    passes through a personal key's entity, as ``customer__country``, only
    joins through it, which reveals no value (plan D46)."""
    base, _, last = name.rpartition("__")
    if base and (last in _GRAINS or last.startswith("extract_")):
        return base
    return name


_GRAINS = frozenset(
    "nanosecond microsecond millisecond second minute hour day week month "
    "quarter year".split()
)


def template_names(where: Sequence[str]) -> list[str]:
    """The group-bys ``where`` texts name in the template form."""
    return [name for text in where for name in _TEMPLATE_NAME.findall(text)]


#: A group-by's name as a prompt or a reply writes it: entity path segments
#: joined by ``__``.
GROUP_BY_NAME = re.compile(r"\b[a-z][a-z0-9_]*(?:__[a-z0-9_]+)+\b")


def same_as(name: str, group_bys: Sequence[GroupBy]) -> str | None:
    """The one group-by of ``group_bys`` over the dimension ``name`` names
    through another entity path, as ``city__state_province__state_province_name``
    is ``state_province__state_province_name`` reached from a customer: the
    last two segments the same. ``None`` when none is, or several are."""
    tail = name.split("__")[-2:]
    if len(tail) < 2:
        return None
    found = {
        group_by.name
        for group_by in group_bys
        if group_by.name != name and group_by.name.split("__")[-2:] == tail
    }
    return found.pop() if len(found) == 1 else None


def named_by(
    grouped: Sequence[str],
    sets: Sequence[Sequence[GroupBy]],
    personal: Personal,
) -> dict[str, list[str]]:
    """Each entity of ``grouped`` to the categorical dimensions of it that
    every group-by set of ``sets`` offers, as ``city__state_province`` to
    ``city__state_province__state_province_name``. Without an entity that
    has none, or one ``grouped`` already has a dimension of: its rows then
    read as more than ids."""
    if not sets:
        return {}
    common = set.intersection(*({g.name for g in group_bys} for group_bys in sets))
    found: dict[str, list[str]] = {}
    for group_by in sets[0]:
        if group_by.type != "ENTITY" or group_by.name not in grouped:
            continue
        prefix = f"{group_by.name}__"
        dimensions = [
            g.name
            for g in sets[0]
            if g.type == "CATEGORICAL"
            and g.name in common
            and g.name.startswith(prefix)
            and "__" not in g.name[len(prefix) :]
            and not personal.covers(g.name)
        ]
        if dimensions and not set(dimensions) & set(grouped):
            found[group_by.name] = dimensions
    return found


def personal_refusal(request: QueryRequest, personal: Personal) -> str | None:
    """Why ``request`` is refused for what it groups, filters or orders by
    that reads personal data, or ``None`` when it names none."""
    names = [*request.names(), *template_names(request.where)]
    used = sorted({name for name in names if personal.covers(name)})
    if not used:
        return None
    return f"{', '.join(used)} read personal data and are never grouped or filtered by"


def refused_names(
    request: QueryRequest,
    group_bys: Mapping[str, Sequence[GroupBy]],
    listing: Sequence[GroupBy],
    personal: Personal,
) -> str | None:
    """Why ``request`` names something the served build does not offer it,
    or personal data, or ``None``. ``group_bys`` are the group-bys of each
    metric the gateway lists, ``listing`` what a query without metrics can
    list."""
    for name, op, _ in (*request.filters, *request.having):
        if op.upper() not in OPERATORS:
            return f"{op!r} is not a filter operator"
    if not request.metrics and not request.group_by:
        return "a query without metrics needs at least one group-by"
    unknown = [m for m in request.metrics if m not in group_bys]
    if unknown:
        return f"the semantic project has no metric {', '.join(unknown)}"
    reads_personal = personal_refusal(request, personal)
    if reads_personal is not None:
        return reads_personal
    for name in [*request.names(), *template_names(request.where)]:
        if request.metrics:
            refusing = [
                metric
                for metric in request.metrics
                if not any(g.accepts(name) for g in group_bys[metric])
            ]
            if refusing:
                told = f"{', '.join(refusing)} cannot be grouped or filtered by {name}"
                instead = {same_as(name, group_bys[metric]) for metric in refusing}
                if len(instead) == 1 and None not in instead:
                    told += f"; it can by {instead.pop()}, the same dimension"
                return told
        elif not any(g.accepts(name) for g in listing):
            return f"{name} is not a group-by a query without metrics can list"
    sortable = {*request.metrics, *request.group_by}
    unsorted = [n for n in request.order_by if n.lstrip("-") not in sortable]
    if unsorted:
        return f"it orders by {', '.join(unsorted)}, which it does not select"
    for metric, _, _ in request.having:
        if metric not in request.metrics:
            return f"having names {metric}, which the query does not select"
    if request.time_range is not None:
        timeless = [
            metric
            for metric in request.metrics
            if not any(g.name == "metric_time" for g in group_bys[metric])
        ]
        if timeless or not request.metrics:
            return (
                f"{', '.join(timeless) or 'a query without metrics'} has no "
                "metric_time, so it takes no time range"
            )
    return None
