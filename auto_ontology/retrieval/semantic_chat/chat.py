# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""One question answered through the system's semantic project, as chat
events (plan D42; the steps are in the package's docstring).

Events, as the chat worker streams them: ``step`` (``start`` and ``end`` per
node, the end with a ``thought``), ``sql`` once the gateway planned the
query, then ``result`` with the ``answer``, or ``error``. An answer carries
``response``, ``sql_code`` (the SQL the gateway planned, which is what
Trino ran), ``sql_columns``, ``sql_response_from_db`` (the rows, as one JSON
text in a list, the form the chart step and the UI read), ``semantic_query``
(:meth:`SemanticChat.record`) and, for a drafted metric, ``draft`` and
``state`` ``pending_confirmation``.

With the system's documents (HWORKS-3942 plan D8), retrieval also offers
passages and statements of documents (:mod:`.documents`) to the plan, which
may answer from them alone (``document``) or ask for them beside a query's
result (``with_documents``); such an answer carries ``passages``, the
passages it cites as the sources record them (:mod:`.citations`). A reply
whose citations do not check out is repaired as a refused name is; after
the repairs a ``document`` reply is refused, and a query's answer is given
without the documents. A question that asked for the documents and whose
data half is refused (no metric fits, no dimension, a drafted metric or a
query refused after the repairs) is answered with what they state and
which part the data could not answer, and why.

In a conversation the plan is shown its earlier turns (:mod:`.earlier`),
and a reply about what one of them showed runs no query: a ``redraw``
answer carries the turn's rows and ``redrawn``, the chart the router keeps
as its chart message, or none for a table; an ``about_result`` answer is
written from the turn's rows and the served definitions by the model that
words answers, each figure it states checked against them; a question
that refers to an earlier turn of a conversation that has none is told
so (``no_earlier_turn``). Such an answer's ``semantic_query`` carries the
earlier turn's request and ``refers_to``, which names that turn, as does
a query's that the plan built from an earlier one.

A question that asks how many is answered only by a count metric, or a
drafted one, whose semantic model's rows are what the plan says it counts
(``counts``): a count of something else is refused and repaired as a
refused name is, so that it ends without a figure rather than with another
thing's count; when the last reply then finds that no metric counts it, the
answer ends with that reply's reason, not with how an earlier draft or
query was repaired.
"""

from __future__ import annotations

import datetime
import json
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from typing import Any

import yaml

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from auto_ontology.hopsworks.semantic_bridge import semantic_name
from auto_ontology.hopsworks.semantic_mirror import personal_entities
from auto_ontology.hopsworks.semantic_project import (
    Execution,
    Project,
    QueryRequest,
)
from auto_ontology.retrieval.semantic_chat import citations, drafts, earlier, plan
from auto_ontology.retrieval.semantic_chat.documents import (
    DocumentRetriever,
    Offered,
    OfferedItem,
    prompt_part,
)
from auto_ontology.retrieval.semantic_chat.gateway import ServedNames
from auto_ontology.retrieval.semantic_chat.retrieve import Retrieved, Retriever
from auto_ontology.store.context import GraphContextError

logger = logging.getLogger(__name__)

RETRIEVE = "semantic_retrieve"
PLAN = "semantic_plan"
QUERY = "semantic_query"
EXPLAIN = "semantic_explain"
#: Labels of the steps, for the UI.
NODE_LABELS = {
    RETRIEVE: "Finding metrics and dimensions",
    PLAN: "Writing the semantic query",
    QUERY: "Running the semantic query",
    EXPLAIN: "Answering from the result shown",
}
#: Repairs of a refused reply, at most (plan D42 step 6, D43 step 1).
REPAIRS = 3
#: Rows an answer keeps, at most (plan D50).
MAX_ROWS = 1000
#: Rows the answer's text is written from, at most.
TEXT_ROWS = 30
#: Metrics of the earlier queries of a conversation offered to the plan
#: beside those retrieval found, at most: a change of a query is planned
#: from it.
EARLIER_METRICS = 4
PENDING = "pending_confirmation"

#: ``prompt -> text``: the model that writes an answer's text.
Write = Callable[[str], str]
#: ``(messages, schema) -> answer or None``: the model that writes an answer
#: that composes a query's result and the documents.
Cite = Callable[
    [list[BaseMessage], type[citations.CitedAnswer]], citations.CitedAnswer | None
]


@dataclass
class Question:
    """One question as the chat worker hands it over: the asked text, the
    standalone one the follow-up rewrite made of it, the entity phase's
    anchors (``tbl``, ``col``, ``stored_value``, ``phrase``), the custom
    prompts and acronyms as one section, and who asked in which
    conversation, which a drafted metric records.

    ``history`` is the conversation's earlier turns, oldest first, as the
    router hands them over (:func:`~.earlier.turns` reads them); ``None``
    for a question asked outside a conversation."""

    question: str
    processing_question: str = ""
    evidence: str = ""
    anchors: Sequence[Mapping[str, Any]] = ()
    instructions: str = ""
    asker: str | None = None
    conversation_id: str | None = None
    history: Sequence[Mapping[str, Any]] | None = None

    @property
    def text(self) -> str:
        return (self.processing_question or self.question).strip()


def _step(node: str, phase: str, thought: str | None = None) -> dict[str, Any]:
    return {"type": "step", "phase": phase, "node": node, "thought": thought}


def _today() -> str:
    return datetime.date.today().isoformat()


def _default_ask(
    messages: list[BaseMessage], schema: type[plan.SemanticPlan]
) -> plan.SemanticPlan | None:
    from auto_ontology.utils.llm_invoke import (
        get_llm_client,
        invoke_with_structured_output,
    )

    return invoke_with_structured_output(get_llm_client(), messages, schema)


def _default_write(prompt: str) -> str:
    from auto_ontology.utils.llm_invoke import (
        get_non_reasoning_llm_client,
        safe_invoke_text,
    )

    return safe_invoke_text(get_non_reasoning_llm_client(max_tokens=1024), prompt)


def _default_cite(
    messages: list[BaseMessage], schema: type[citations.CitedAnswer]
) -> citations.CitedAnswer | None:
    from auto_ontology.utils.llm_invoke import (
        get_non_reasoning_llm_client,
        invoke_with_structured_output,
    )

    return invoke_with_structured_output(
        get_non_reasoning_llm_client(max_tokens=2048), messages, schema
    )


def _default_lease() -> AbstractContextManager[Any]:
    from auto_ontology.store import lease

    return lease.held(drafts.LEASE, wait_seconds=drafts.VALIDATE_WAIT_SECONDS)


def _default_personal() -> set[str]:
    from auto_ontology.dal.metrics import fetch_personal_group_bys

    return fetch_personal_group_bys()


def _default_tagged() -> set[tuple[int, str]]:
    from auto_ontology.dal.metrics import fetch_pii_feature_columns

    return fetch_pii_feature_columns()


def _default_dimensions(
    columns: Sequence[tuple[str | None, str, str]],
) -> dict[tuple[str | None, str, str], str]:
    from auto_ontology.dal.metrics import fetch_column_dimensions

    return fetch_column_dimensions(columns)


def _default_store(**draft: Any) -> dict[str, Any]:
    from auto_ontology.dal.metric_drafts import insert_draft

    return insert_draft(**draft)


def _default_drafted() -> set[str]:
    from auto_ontology.dal.metric_drafts import drafted_names

    return drafted_names()


def _default_counting(counted: str, models: Sequence[str]) -> dict[str, Any]:
    from auto_ontology.dal.metrics import fetch_counting

    return fetch_counting(counted, models)


#: The aggregations of a metric that counts the rows of its semantic model.
_COUNTING = frozenset({"count", "count_distinct"})


def _anchor_column(anchor: Mapping[str, Any]) -> tuple[str | None, str, str]:
    schema, _, table = str(anchor.get("tbl") or "").rpartition(".")
    return (schema or None, table, str(anchor.get("col") or ""))


class _Stop(Exception):
    """Ends a question with an error event."""


class QueryRefused(Exception):
    """The build the semantic project serves does not accept a stored
    request: its text says why, worded to end a sentence."""


class PersonalDataRefused(QueryRefused):
    """A stored request groups, filters or orders by what reads personal
    data now: what it returned before is not to be shown either."""


class QueryFailed(Exception):
    """A stored request could not be run, for a reason that is not the
    request's: no semantic project or served build, or the semantic layer
    failed. Its text says why, worded to end a sentence."""


#: Why a stored request that names an entity is neither run nor shown while
#: the served build's definition cannot be read.
UNSURE_OF_PERSONAL = (
    "the served build's definition cannot be read, so it cannot be told whether "
    "the query reads personal data"
)


@dataclass
class _Turn:
    """What one question has gathered by the time it is planned."""

    project: Project
    build: int
    offer: plan.Offer
    listed: set[str]
    retrieved: Retrieved
    #: What the documents offer the question; ``None`` without documents.
    offered: Offered | None = None
    #: The conversation's earlier turns; ``None`` outside a conversation.
    conversation: list[plan.Earlier] | None = None


@dataclass
class SemanticChat:
    """The chat of one system. Every collaborator is replaceable for a test:
    ``open_project`` gives the semantic project of ``ontology.yaml`` as the
    app's login (``None`` before it exists), ``ask`` is the strong model's
    structured call, ``write`` the model that words an answer (``None``
    words it plainly), ``documents`` retrieves the system's documents
    (``None`` without them), ``cite`` writes an answer from a query's
    result and the documents (``None`` gives the query's answer alone), and
    the rest read the graph and RonDB."""

    open_project: Callable[[], Project | None]
    ask: plan.Ask = _default_ask
    write: Write | None = _default_write
    retriever: Retriever = field(default_factory=Retriever)
    names: ServedNames = field(default_factory=ServedNames)
    clock: drafts.Clock = field(default_factory=drafts.Clock)
    today: Callable[[], str] = _today
    personal: Callable[[], set[str]] = _default_personal
    tagged: Callable[[], set[tuple[int, str]]] = _default_tagged
    dimensions_of: Callable[
        [Sequence[tuple[str | None, str, str]]],
        dict[tuple[str | None, str, str], str],
    ] = _default_dimensions
    store_draft: Callable[..., dict[str, Any]] = _default_store
    drafted: Callable[[], set[str]] = _default_drafted
    counting: Callable[[str, Sequence[str]], dict[str, Any]] = _default_counting
    draft_turn: Callable[[], AbstractContextManager[Any]] = _default_lease
    documents: DocumentRetriever | None = None
    cite: Cite | None = _default_cite
    _project: Project | None = field(default=None, init=False, repr=False)

    # -- the question -------------------------------------------------------

    def stream(self, question: Question) -> Iterator[dict[str, Any]]:
        """The events of one question, as the module says. Never raises for
        a failure of the semantic layer or the model: it ends in an
        ``error`` event. A graph that is not bound raises."""
        try:
            yield _step(RETRIEVE, "start")
            turn = self._gather(question)
            found = (
                f"{len(turn.offer.metrics)} candidate metrics and "
                f"{len(turn.offer.listing)} group-bys for listings from build "
                f"{turn.build} of {turn.project.name}"
            )
            if turn.offered is not None:
                found += (
                    f"; {len(turn.offered.passages)} passages and "
                    f"{len(turn.offered.items)} statements of documents"
                )
                if turn.offered.skipped:
                    found += f" ({'; '.join(turn.offered.skipped)})"
            yield _step(RETRIEVE, "end", found)
            yield _step(PLAN, "start")
            yield from self._answer(question, turn)
        except GraphContextError:
            raise
        except _Stop as stop:
            yield {"type": "error", "message": str(stop)}
        except Exception as error:
            logger.exception("The semantic chat failed")
            yield {
                "type": "error",
                "message": f"The question could not be answered: {error}",
                "error_type": type(error).__name__,
            }

    def project(self) -> Project:
        if self._project is None:
            self._project = self.open_project()
        if self._project is None:
            raise _Stop(
                "The system has no semantic project yet: run the compile job, which "
                "publishes it."
            )
        return self._project

    def _gather(self, question: Question) -> _Turn:
        project = self.project()
        try:
            build = project.serving_build()
        except Exception as error:
            self._project = None
            raise _Stop(f"The semantic layer does not answer: {error}") from error
        if build is None:
            raise _Stop(
                "The semantic project serves no build yet: run the compile job, or "
                "promote a valid build in Hopsworks."
            )
        metrics = self.names.metrics(project, build)
        anchors = self._anchors(question.anchors)
        retrieved = self.retriever.retrieve(
            question.text, metrics, [anchor.group_by for anchor in anchors]
        )
        by_name = {metric.name: metric for metric in metrics}
        union = self.names.group_bys(project, build, None)
        personal = self._personal(project, build, union)
        conversation = (
            earlier.turns(question.history, personal)
            if question.history is not None
            else None
        )
        named = list(retrieved.metrics)
        wanted = set(retrieved.dimensions)
        added = 0
        for before in reversed(conversation or []):
            if before.request is None or before.withheld:
                continue
            wanted |= set(before.request.group_by)
            for name in before.request.metrics:
                if name in by_name and name not in named and added < EARLIER_METRICS:
                    named.append(name)
                    added += 1
        shown = [by_name[name] for name in named]
        group_bys = {
            metric.name: self.names.group_bys(project, build, metric.name)
            for metric in shown
        }
        listing = [g for g in union if g.name in wanted] or union
        offered = (
            self.documents.retrieve(
                question.text, [str(t["id"]) for t in retrieved.terms if t.get("id")]
            )
            if self.documents is not None
            else None
        )
        offer = plan.Offer(
            question=question.text,
            metrics=shown,
            group_bys=group_bys,
            listing=listing,
            anchors=anchors,
            tables=retrieved.tables,
            terms=retrieved.terms,
            saved=retrieved.saved,
            personal=personal,
            today=self.today(),
            instructions=question.instructions,
            evidence=question.evidence,
            documents=offered or None,
            asked=question.question.strip(),
            conversation=conversation,
        )
        return _Turn(
            project, build, offer, set(by_name), retrieved, offered, conversation
        )

    def _personal(
        self, project: Project, build: int, union: Sequence[Any]
    ) -> plan.Personal:
        """What the question may not group or filter by: the group-bys the
        graph records over PII columns, and the entities over keys tagged
        PII now, read from the build's artifact. When the artifact cannot be
        read, every entity is withheld rather than none."""
        known, unsure = self._personal_split(project, build, union)
        return plan.Personal(known.group_bys, known.entities | unsure.entities)

    def _personal_split(
        self, project: Project, build: int, union: Sequence[Any]
    ) -> tuple[plan.Personal, plan.Personal]:
        """What reads personal data in ``build``, and what may: first the
        group-bys the graph records over PII columns, and the dimensions and
        the entities over columns tagged PII now, read from the build's
        artifact; second, when the artifact cannot be read, every entity of
        ``union``, any of which may be over such a key."""
        unsure: set[str] = set()
        dimensions: set[str] = set()
        try:
            tagged = self.tagged()
            entities = personal_entities(self.names.entities(project, build), tagged)
            dimensions = personal_entities(
                self.names.dimensions(project, build), tagged
            )
        except GraphContextError:
            raise
        except Exception:
            logger.warning(
                "Cannot tell the entities over personal data; withholding every entity",
                exc_info=True,
            )
            entities = set()
            unsure = {g.name.rpartition("__")[2] for g in union if g.type == "ENTITY"}
        return (
            plan.Personal(frozenset(self.personal()) | dimensions, frozenset(entities)),
            plan.Personal(frozenset(), frozenset(unsure)),
        )

    def _anchors(self, anchors: Sequence[Mapping[str, Any]]) -> list[plan.Anchor]:
        """Each anchor whose column the served build groups by, as that
        group-by and the stored value (plan D42 step 2)."""
        if not anchors:
            return []
        found = self.dimensions_of([_anchor_column(a) for a in anchors])
        made = []
        for anchor in anchors:
            column = _anchor_column(anchor)
            group_by = found.get(column) or found.get((None, column[1], column[2]))
            if group_by is not None:
                made.append(
                    plan.Anchor(
                        str(anchor.get("phrase") or ""),
                        group_by,
                        str(anchor.get("stored_value") or ""),
                    )
                )
        return list(dict.fromkeys(made))

    # -- the model's answer --------------------------------------------------

    def _answer(self, question: Question, turn: _Turn) -> Iterator[dict[str, Any]]:
        asked = plan.messages(turn.offer)
        offered = turn.offer.documents
        schema = plan.DocumentPlan if offered else plan.SemanticPlan
        kinds = plan.DOCUMENT_KINDS if offered else plan.KINDS
        reason = None
        reply = None
        # Why the last drafted metric was refused, as the asker is told it
        # and as the repair was: a repair that then gives neither a query
        # nor a draft ends the question with it.
        refused_draft: str | None = None
        draft_reason: str | None = None
        # What the count check found of this attempt, in the asker's words:
        # a counting question that ends on it is answered with that.
        miscounted: str | None = None
        # Why the last answer from the documents was refused, which a
        # question that ends unanswered is told.
        uncited: str | None = None
        # Whether a reply asked for the documents beside the data, or said
        # the question counts something: a data half refused at the end is
        # then answered with what the documents state of it.
        with_documents = False
        # Whether a no_dimension reply was shown the full group-by sets of
        # its metrics, which one is before it may stand.
        sets_shown = False
        # Whether a query grouped by an entity alone was shown the dimensions
        # that name it, which one is before it may run.
        names_shown = False
        # Whether a reply said the question counts something.
        counting = False
        for attempt in range(REPAIRS + 1):
            reply = self.ask(asked, schema)
            if reply is None:
                raise _Stop("The model gave no answer to the question.")
            with_documents |= bool(getattr(reply, "with_documents", False))
            with_documents |= bool((reply.counts or "").strip())
            counting |= bool((reply.counts or "").strip())
            citing = False
            told: str | None = None
            miscounted = None
            if reply.kind not in kinds:
                reason = f"{reply.kind!r} is not one of {', '.join(kinds)}"
            elif refused_draft is not None and _gives_up(reply):
                break
            elif (
                reply.kind in (*plan.EARLIER_KINDS, plan.NO_EARLIER_TURN)
                and not turn.conversation
            ):
                yield _step(PLAN, "end", "the conversation has no earlier turn")
                yield self._result(
                    turn,
                    reply,
                    kind=plan.NO_EARLIER_TURN,
                    response=earlier.NOTHING_EARLIER,
                )
                return
            elif reply.kind == plan.NO_EARLIER_TURN:
                assert turn.conversation is not None
                told = (
                    f"The conversation has {len(turn.conversation)} earlier turns, "
                    "so no_earlier_turn does not answer it. Answer again: about "
                    "one of them, or a query."
                )
                reason = "the conversation has earlier turns"
            elif reply.kind in plan.EARLIER_KINDS and (
                (told := self._unreferred(turn, reply)) is not None
            ):
                reason = told
            elif reply.kind in plan.EARLIER_KINDS:
                assert turn.conversation is not None and reply.refers_to is not None
                before = turn.conversation[reply.refers_to - 1]
                if before.withheld:
                    yield _step(PLAN, "end", f"turn {before.number} {before.withheld}")
                    yield self._about_earlier(
                        turn, reply, before, "refused", earlier.refused(before)
                    )
                    return
                if reply.kind == plan.ABOUT_RESULT:
                    yield _step(
                        PLAN, "end", f"about the result of turn {before.number}"
                    )
                    yield from self._about(question, turn, reply, before)
                    return
                drawn = self._redraw(turn, reply, before)
                if isinstance(drawn, dict):
                    yield _step(
                        PLAN,
                        "end",
                        f"drawn again from the rows of turn {before.number}",
                    )
                    yield drawn
                    return
                told = (
                    f"Turn {before.number}'s result cannot be shown as asked: {drawn}.\n"
                    "Answer again: a redraw with columns that result has, or a "
                    f"metric_query built from turn {before.number}'s query that gives "
                    "what is asked."
                )
                reason = drawn
            elif offered and reply.kind == plan.DOCUMENT:
                assert isinstance(reply, plan.DocumentPlan)
                reason = citations.check(reply.statements, offered, data=False)
                if reason is None and citations.states_nothing(reply.statements):
                    yield _step(PLAN, "end", "the documents do not state it")
                    composed = citations.compose(reply.statements, offered)
                    yield self._result(
                        turn,
                        reply,
                        kind=plan.INFORMATION,
                        response=composed.response,
                    )
                    return
                if reason is None:
                    yield _step(PLAN, "end", "answered from the documents")
                    composed = citations.compose(reply.statements, offered)
                    result = self._result(turn, reply, response=composed.response)
                    result["answer"]["passages"] = composed.passages
                    yield result
                    return
                citing = True
                uncited = reason
            elif reply.kind == plan.INFORMATION:
                yield _step(PLAN, "end", "answered from the ontology")
                yield self._result(turn, reply, response=reply.answer or "")
                return
            elif reply.kind == plan.NO_DIMENSION and (
                (reason := self._dimension_offered(turn, reply)) is not None
            ):
                # A metric of the reply offers what it calls missing: repaired
                # below like a refused name, never answered as missing.
                pass
            elif (
                reply.kind == plan.NO_DIMENSION
                and not sets_shown
                and attempt < REPAIRS
                and (told := self._group_by_sets(turn, reply)) is not None
            ):
                sets_shown = True
                reason = "it was shown the full group-by sets"
            elif reply.kind == plan.NO_DIMENSION:
                yield _step(PLAN, "end", "no dimension or join answers it")
                missing = (reply.missing or "a dimension or join").rstrip(" .")
                yield self._refused_data(
                    question,
                    turn,
                    reply,
                    with_documents,
                    response=(
                        "No dimension or join of the semantic project answers this, "
                        f"and a drafted metric cannot add one: {missing}. Compile or "
                        "a person in Hopsworks has to add it."
                    ),
                )
                return
            elif reply.kind == plan.NO_METRIC:
                if reply.draft is None:
                    yield _step(PLAN, "end", "no metric fits")
                    yield self._refused_data(
                        question,
                        turn,
                        reply,
                        with_documents,
                        response=(
                            "No metric of the semantic project measures this, and "
                            "none could be drafted from the semantic models shown."
                        ),
                    )
                    return
                outcome = self._draft(question, turn, reply, reply.draft)
                if isinstance(outcome, dict):
                    yield _step(PLAN, "end", "no metric fits: a metric is drafted")
                    yield outcome
                    return
                if isinstance(outcome, _Miscount):
                    miscounted = outcome.found
                refused_draft = miscounted or str(outcome)
                reason = draft_reason = _draft_refused(str(outcome))
            else:
                request = plan.request_of(reply)
                if request.apply_group_by is False and request.limit is None:
                    # Every row of a table: the answer keeps MAX_ROWS, and
                    # one more tells it that it was cut.
                    request = replace(request, limit=MAX_ROWS + 1)
                refusal = self._refused(turn, request, (reply.counts or "").strip())
                if isinstance(refusal, _Miscount):
                    miscounted = refusal.found
                reason = None if refusal is None else str(refusal)
                if (
                    reason is None
                    and not names_shown
                    and attempt < REPAIRS
                    and (told := self._entity_names(turn, request)) is not None
                ):
                    names_shown = True
                    reason = "it groups by an entity, which returns its key's ids"
                elif reason is None:
                    try:
                        planned = turn.project.plan(request)
                    except Exception as error:
                        reason = str(error) or type(error).__name__
                    else:
                        yield _step(PLAN, "end", reply.explanation or None)
                        yield from self._run(question, turn, reply, request, planned)
                        return
            if attempt < REPAIRS:
                logger.info("Semantic chat repair %d: %s", attempt + 1, reason)
                asked = plan.repair(
                    asked, reply, reason or "", citations=citing, told=told
                )
        found = (reply.explanation or "").strip() if reply is not None else ""
        if counting and found and refused_draft is not None and _gives_up(reply):
            yield _step(PLAN, "end", f"no metric counts it: {found}")
            yield self._refused_data(
                question,
                turn,
                reply,
                with_documents,
                response=(
                    "No metric of the semantic project counts this: "
                    f"{found.rstrip(' .')}."
                ),
                kind="refused",
            )
            return
        if counting and miscounted is not None:
            yield _step(PLAN, "end", f"no metric counts it: {miscounted}")
            yield self._refused_data(
                question,
                turn,
                reply,
                with_documents,
                response=(
                    f"No metric of the semantic project counts this: {miscounted}."
                ),
                kind="refused",
            )
            return
        unqueried = (
            "I could not write a query the semantic layer accepts for this question: "
            f"{reason}"
        )
        if uncited is not None and reason == uncited:
            yield _step(PLAN, "end", f"refused after {REPAIRS} repairs: {reason}")
            yield self._result(
                turn,
                reply,
                kind="refused",
                response=(
                    "The documents hold passages about this, but I could not write "
                    f"an answer whose citations check out: {reason}"
                ),
            )
            return
        if refused_draft is None:
            yield _step(PLAN, "end", f"refused after {REPAIRS} repairs: {reason}")
            response = unqueried
        else:
            yield _step(PLAN, "end", _draft_refused(refused_draft))
            why = refused_draft.rstrip(" .")
            if counting:
                # The listed metric counts more than the question asks for:
                # queried as advised, it would answer with that count.
                repeats = f" {drafts.ALREADY}: {drafts.QUERY_IT}"
                if why.endswith(repeats):
                    why = (
                        why.removesuffix(repeats).replace(
                            "the listed metric", "the draft repeats the listed metric"
                        )
                        + ", which does not answer the question by itself"
                    )
            response = f"No metric could be drafted for this question: {why}."
            if reason != draft_reason:
                response = f"{unqueried.rstrip(' .')}. {response}"
        yield self._refused_data(
            question, turn, reply, with_documents, response=response, kind="refused"
        )

    # -- a reply about an earlier turn ---------------------------------------

    def _unreferred(self, turn: _Turn, reply: plan.SemanticPlan) -> str | None:
        """What a reply about an earlier turn is told when it names none of
        the conversation's turns, or asks to draw again one that showed no
        rows; ``None`` when it names one it may be about."""
        count = len(turn.conversation or ())
        number = reply.refers_to
        if number is None or not 1 <= number <= count:
            return (
                f"refers_to is {number}, and the conversation's turns are 1 to "
                f"{count}. Answer again with the turn the question is about."
            )
        before = (turn.conversation or [])[number - 1]
        if reply.kind == plan.REDRAW and not before.rows and not before.withheld:
            return (
                f"Turn {number} showed no rows to draw again. Answer again: a query "
                "for what is asked, or another kind."
            )
        return None

    def _reference(
        self, turn: _Turn, reply: plan.SemanticPlan
    ) -> dict[str, Any] | None:
        """What an answer records of the earlier turn ``reply`` builds on."""
        number = reply.refers_to
        if not turn.conversation or number is None:
            return None
        if not 1 <= number <= len(turn.conversation):
            return None
        return turn.conversation[number - 1].reference()

    def _about_earlier(
        self,
        turn: _Turn,
        reply: plan.SemanticPlan,
        before: plan.Earlier,
        kind: str,
        response: str,
    ) -> dict[str, Any]:
        """The result of a reply about ``before``: its query is ``before``'s,
        and nothing ran."""
        result = self._result(turn, reply, kind=kind, response=response)
        record = result["answer"]["semantic_query"]
        record["request"] = before.request.record() if before.request else None
        record["refers_to"] = before.reference()
        return result

    def _redraw(
        self, turn: _Turn, reply: plan.SemanticPlan, before: plan.Earlier
    ) -> dict[str, Any] | str:
        """The result that shows ``before``'s rows as ``reply`` asks, with no
        query: its chart, or the rows as a table, which the router keeps as
        the answer's chart message (``redrawn``). Otherwise why not, worded
        to end a sentence."""
        asked = reply.chart or plan.ChartAsked(type="bar", x=None, y=None, hue=None)
        shown = asked.type.strip().lower()
        if shown not in plan.REDRAW_TYPES:
            return f"{asked.type} is none of {', '.join(plan.REDRAW_TYPES)}"
        charts = None
        if shown != "table":
            spec = earlier.chart(before, asked.model_copy(update={"type": shown}))
            if isinstance(spec, str):
                return spec
            charts = [spec]
            shown = str(spec.get("type") or "kpi")
        result = self._about_earlier(
            turn, reply, before, plan.REDRAW, earlier.drawn(before, shown)
        )
        answer = result["answer"]
        answer["semantic_query"]["rows"] = len(before.rows)
        answer["sql_columns"] = list(before.columns)
        answer["sql_response_from_db"] = [
            json.dumps([dict(row) for row in before.rows], default=str)
        ]
        answer["redrawn"] = {"charts": charts}
        return result

    def _about(
        self,
        question: Question,
        turn: _Turn,
        reply: plan.SemanticPlan,
        before: plan.Earlier,
    ) -> Iterator[dict[str, Any]]:
        """The answer to a question about ``before``'s result, from its rows
        and the served definitions of what it names, written by the model
        that words answers. Every figure it states is checked against them
        (:func:`~.earlier.unstated`); one that is not there is repaired at
        most :data:`REPAIRS` times, and then the answer is refused."""
        yield _step(EXPLAIN, "start")
        if self.write is None:
            yield _step(EXPLAIN, "end", "no model words answers here")
            yield self._about_earlier(
                turn,
                reply,
                before,
                "refused",
                "I cannot answer this from the result shown: no model words answers here.",
            )
            return
        defined = earlier.definitions(
            before.request,
            before.columns,
            self.names.metrics(turn.project, turn.build),
            self.names.group_bys(turn.project, turn.build, None),
        )
        prompt = earlier.explanation_prompt(
            question.question,
            question.text,
            before,
            defined,
            turn.conversation or [],
        )
        allowed = [
            *defined,
            before.answer,
            question.question,
            question.text,
            *(t.question for t in turn.conversation or []),
            plan.request_text(before.request) if before.request else "",
        ]
        asked = prompt
        reason = "the model gave no answer"
        for attempt in range(REPAIRS + 1):
            try:
                text = self.write(asked).strip()
            except Exception as error:
                logger.warning("Could not answer from the result shown", exc_info=True)
                reason = f"the model failed: {error}"
                break
            if not text:
                continue
            missing = earlier.unstated(text, before.rows, allowed)
            if not missing:
                yield _step(EXPLAIN, "end", f"from the {len(before.rows)} rows shown")
                yield self._about_earlier(turn, reply, before, plan.ABOUT_RESULT, text)
                return
            reason = (
                f"it states {', '.join(missing)}, which neither the rows nor the "
                "definitions hold"
            )
            if attempt < REPAIRS:
                logger.info(
                    "Answer from the result shown, repair %d: %s", attempt + 1, reason
                )
                asked = (
                    f"{prompt}\n\nYour answer was:\n{text}\n\nIt states figures that "
                    f"neither the rows nor the definitions hold: {', '.join(missing)}. "
                    "Answer again, stating only figures they hold."
                )
        yield _step(EXPLAIN, "end", f"refused: {reason}")
        yield self._about_earlier(
            turn,
            reply,
            before,
            "refused",
            f"I could not answer this from the result shown: {reason}.",
        )

    def _refused(
        self, turn: _Turn, request: QueryRequest, counted: str | None
    ) -> str | _Miscount | None:
        group_bys = dict(turn.offer.group_bys)
        for metric in request.metrics:
            if metric not in group_bys and metric in turn.listed:
                group_bys[metric] = self.names.group_bys(
                    turn.project, turn.build, metric
                )
        listing = self.names.group_bys(turn.project, turn.build, None)
        refused = plan.refused_names(request, group_bys, listing, turn.offer.personal)
        if refused is not None or not counted:
            return refused
        try:
            computed = self.names.computed(turn.project, turn.build)
        except Exception:
            logger.warning("Cannot read what the served metrics compute", exc_info=True)
            return None
        counters = {
            name: model
            for (model, aggregation, _), name in computed.items()
            if name in request.metrics and aggregation in _COUNTING
        }
        return self._miscounted(
            counted, counters, bool(request.filters or request.where)
        )

    def _group_by_sets(self, turn: _Turn, reply: plan.SemanticPlan) -> str | None:
        """What a ``no_dimension`` reply is told before it may stand: the
        full group-by set the gateway serves for each metric it names, or for
        each candidate metric when it names none, without what reads
        personal data, and to answer with one of them if one answers.
        ``None`` when there is no such metric."""
        named = [m for m in dict.fromkeys(reply.metrics) if m in turn.listed]
        metrics = named or [metric.name for metric in turn.offer.metrics]
        sets: dict[str, list[str]] = {}
        for metric in metrics:
            group_bys = turn.offer.group_bys.get(metric) or self.names.group_bys(
                turn.project, turn.build, metric
            )
            listed = plan.group_by_list(group_bys, turn.offer.personal)
            sets.setdefault(listed, []).append(metric)
        if not sets:
            return None
        whose = "the metric you named" if named else "each candidate metric"
        return (
            "Before answering no_dimension, read the full group-by set the "
            f"semantic layer serves for {whose}:\n"
            + "\n".join(
                f"- {', '.join(names)}: {listed or '(none)'}"
                for listed, names in sets.items()
            )
            + "\nIf one of these group-bys answers the question, through any "
            "entity path (a name, code or label of what is asked for), answer "
            "the metric_query with it. Answer no_dimension again only if none "
            "does."
        )

    def _entity_names(self, turn: _Turn, request: QueryRequest) -> str | None:
        """What a query grouped by an entity alone is told before it may run:
        the dimensions of that entity its metrics can be grouped by, and to
        group by the one that names it unless the ids are asked for. ``None``
        when no entity it groups by has such a dimension (:func:`~.plan.named_by`)."""
        if request.metrics:
            sets = [
                turn.offer.group_bys.get(metric)
                or self.names.group_bys(turn.project, turn.build, metric)
                for metric in request.metrics
            ]
        else:
            sets = [self.names.group_bys(turn.project, turn.build, None)]
        named = plan.named_by(request.group_by, sets, turn.offer.personal)
        if not named:
            return None
        return (
            "\n".join(
                f"{entity} is an entity: grouped by it, the answer shows its "
                f"key's ids, which name nothing to a reader. The same query can "
                f"be grouped by these dimensions of it: {', '.join(dimensions)}."
                for entity, dimensions in named.items()
            )
            + "\nIf the question asks which, who or per what, answer again "
            "grouped by the dimension that names it instead. Answer the same "
            "query again only if the question asks for the ids."
        )

    def _dimension_offered(self, turn: _Turn, reply: plan.SemanticPlan) -> str | None:
        """Why a ``no_dimension`` reply cannot stand, worded to end a
        sentence: a metric it names can be grouped by every group-by its
        ``missing`` names, as the gateway lists that metric's group-bys,
        under that name or as the same dimension through another entity
        path (:func:`~.plan.same_as`). ``None`` when one of them is missing
        indeed, or ``missing`` names no group-by."""
        named = list(dict.fromkeys(plan.GROUP_BY_NAME.findall(reply.missing or "")))
        for metric in dict.fromkeys(reply.metrics):
            if not named or metric not in turn.listed:
                continue
            group_bys = [
                g
                for g in turn.offer.group_bys.get(metric)
                or self.names.group_bys(turn.project, turn.build, metric)
                if not turn.offer.personal.covers(g.name)
            ]
            names = {g.name for g in group_bys}
            found = [
                name if name in names else plan.same_as(name, group_bys)
                for name in named
            ]
            if None not in found:
                offered = ", ".join(dict.fromkeys(str(name) for name in found))
                return (
                    f"{metric} can be grouped and filtered by {offered}, which is "
                    f"what is said to be missing: query {metric} with it"
                )
        return None

    def _miscounted(
        self, counted: str, counters: Mapping[str, str], filtered: bool
    ) -> _Miscount | None:
        """Why a count metric of ``counters`` (its name, with its semantic
        model) counts something else than ``counted``, what the plan says
        the question counts; ``None`` when each counts it, or when that
        cannot be told.

        A metric counts the rows of its semantic model: the Terms its table
        represents. It counts ``counted`` when that names one of them (by
        name or synonym, singular aside); a Term that is a kind of one of
        them (``IS_A``) only with a filter; and otherwise when the last word
        of ``counted`` is the last word of one of their names or synonyms,
        as orders of Sales Order. A model whose table represents no Term
        cannot be told."""
        from auto_ontology.dal.metrics import name_forms

        if not counters:
            return None
        found = self.counting(counted, sorted(set(counters.values())))
        named = {term["id"] for term in found["terms"]}

        def head(name: str) -> set[str]:
            words = str(name).split()
            return name_forms(words[-1]) if words else set()

        for metric, model in counters.items():
            represented = found["models"].get(model) or []
            ids = {term["id"] for term in represented}
            if not represented or named & ids:
                continue
            what = " and ".join(sorted({str(term["name"]) for term in represented}))
            if named and found["broader"] & ids:
                if filtered:
                    continue
                return _Miscount(
                    f"{metric} counts every {what}, and {counted} is a kind of {what}",
                    f"filter it to {counted}, or answer no_metric_fits",
                )
            heads = {
                form
                for term in represented
                for name in [term["name"], *term["synonyms"]]
                for form in head(name)
            }
            if head(counted) & heads:
                continue
            return _Miscount(
                f"{metric} counts {what} (semantic model {model}), not {counted}",
                f"a count of {counted} is a metric over a semantic model whose "
                f"rows are {counted}; when no listed metric is one, answer "
                "no_metric_fits, with a draft only over such a model",
            )
        return None

    # -- a query ------------------------------------------------------------

    def _run(
        self,
        question: Question,
        turn: _Turn,
        reply: plan.SemanticPlan,
        request: QueryRequest,
        planned: str,
    ) -> Iterator[dict[str, Any]]:
        record = self.record(turn.project, turn.build, reply.kind, request, planned)
        record["explanation"] = reply.explanation or None
        record["refers_to"] = self._reference(turn, reply)
        offered = turn.offer.documents
        used: list[OfferedItem] = []
        if offered and isinstance(reply, plan.DocumentPlan):
            used = [
                item
                for label in dict.fromkeys(reply.used)
                if (item := offered.item(label)) is not None
            ]
            record["with_documents"] = reply.with_documents
            record["document_items"] = [_item_record(item) for item in used]
        yield {"type": "sql", "node": QUERY, "sql": planned, "semantic_query": record}
        yield _step(QUERY, "start")
        try:
            execution = turn.project.execute(request)
        except Exception as error:
            raise _Stop(
                f"The semantic layer could not run the query: {error}"
            ) from error
        merged = None
        if offered and isinstance(reply, plan.DocumentPlan) and reply.with_documents:
            rows = execution.rows[:TEXT_ROWS]
            merged = self._merged(
                question.text,
                offered,
                f"Query: {json.dumps(request.record(), default=str)}\n"
                f"Rows ({len(rows)} of {len(execution.rows)}, the first "
                f"{TEXT_ROWS} shown): {json.dumps(rows, default=str)[:6000]}",
            )
        if isinstance(merged, list) and offered:
            composed = citations.compose(merged, offered, used)
            answer = self.answer_of(None, request, execution, record)
            answer["response"] = composed.response
            answer["passages"] = composed.passages
        else:
            if isinstance(merged, str):
                record["documents_left_out"] = merged
            answer = self.answer_of(question.text, request, execution, record)
            if used and offered:
                answer["passages"] = citations.compose([], offered, used).passages
        yield _step(
            QUERY, "end", f"{len(execution.rows)} rows from build {execution.build_id}"
        )
        yield {"type": "result", "answer": answer}

    def _refused_data(
        self,
        question: Question,
        turn: _Turn,
        reply: plan.SemanticPlan,
        with_documents: bool,
        *,
        response: str,
        kind: str | None = None,
    ) -> dict[str, Any]:
        """The result of a question whose data half is refused with
        ``response``. When a reply asked for the documents beside the data,
        it is one answer: what the documents state, cited, and which part
        the data could not answer and why, with ``response`` kept in the
        record as ``refusal``; ``response`` alone when the documents' part
        does not check out, which ``documents_left_out`` says."""
        result = self._result(turn, reply, response=response, kind=kind)
        offered = turn.offer.documents
        if not (with_documents and offered):
            return result
        answer = result["answer"]
        record = answer["semantic_query"]
        record["with_documents"] = True
        merged = self._merged(
            question.text,
            offered,
            f"What the data could not answer, and why: {response}",
            refused=True,
        )
        if isinstance(merged, list):
            composed = citations.compose(merged, offered)
            answer["response"] = composed.response
            answer["passages"] = composed.passages
            record["refusal"] = response
        elif isinstance(merged, str):
            record["documents_left_out"] = merged
        return result

    def _merged(
        self,
        question: str,
        offered: Offered,
        data: str,
        *,
        refused: bool = False,
    ) -> list[citations.CitedStatement] | str | None:
        """The statements of one answer from ``data``, the query's result or,
        when ``refused``, why the data could not answer, and the documents,
        their citations checked and repaired at most :data:`REPAIRS` times;
        otherwise why they were refused, or ``None`` without a writer."""
        if self.cite is None:
            return None
        asked: list[BaseMessage] = [
            SystemMessage(content=_REFUSED if refused else _MERGED),
            HumanMessage(
                content=f"Question: {question}\n{data}\n\n" + prompt_part(offered)
            ),
        ]
        reason = "the model gave no answer"
        for attempt in range(REPAIRS + 1):
            try:
                answer = self.cite(asked, citations.CitedAnswer)
            except Exception as error:
                logger.warning(
                    "Could not write the answer with the documents", exc_info=True
                )
                return f"the model failed: {error}"
            if answer is None:
                return reason
            reason = (
                citations.check(answer.statements, offered, data=True, refused=refused)
                or ""
            )
            if not reason:
                return list(answer.statements)
            if attempt < REPAIRS:
                logger.info("Merged answer repair %d: %s", attempt + 1, reason)
                asked = [
                    *asked,
                    AIMessage(content=answer.model_dump_json()),
                    HumanMessage(
                        content=(
                            f"The answer's citations do not check out: {reason}\n"
                            "Answer again citing only the passages and statements shown."
                        )
                    ),
                ]
        return reason

    def record(
        self,
        project: Project,
        build: int | None,
        kind: str,
        request: QueryRequest | None,
        planned: str | None,
    ) -> dict[str, Any]:
        """The ``semantic_query`` of an answer: the request, the project and
        build, and once it ran what the gateway said about the run."""
        return {
            "kind": kind,
            "project": project.name,
            "build": build,
            "saved_query": None,
            "request": request.record() if request is not None else None,
            "sql": planned,
            "truncated": None,
            "cache": None,
            "served_from": None,
            "stale": None,
            "rows": None,
            "cut": None,
            "missing": None,
            "explanation": None,
            "draft": None,
            "refers_to": None,
        }

    def answer_of(
        self,
        question: str | None,
        request: QueryRequest,
        execution: Execution,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        """The answer to ``question`` from ``execution``, its record filled
        with what the gateway said; without a question its text is plain."""
        rows = execution.rows[:MAX_ROWS]
        record = {
            **record,
            "build": execution.build_id
            if execution.build_id is not None
            else record["build"],
            "sql": execution.sql or record["sql"],
            "truncated": execution.truncated,
            "cache": execution.cache,
            "served_from": execution.served_from,
            "stale": execution.stale,
            "rows": len(execution.rows),
            "cut": len(execution.rows) > MAX_ROWS,
        }
        return {
            "response": (
                self._words(question, request, rows, record)
                if question
                else _plain(rows, record)
            ),
            "sql_code": record["sql"] or "",
            "sql_columns": execution.columns or list(request.columns()),
            "sql_response_from_db": [json.dumps(rows, default=str)],
            "semantic_query": record,
        }

    def _words(
        self,
        question: str,
        request: QueryRequest,
        rows: list[dict[str, Any]],
        record: Mapping[str, Any],
    ) -> str:
        plain = _plain(rows, record)
        if self.write is None:
            return plain
        prompt = (
            "Answer the question in at most three sentences from the result of a "
            "query of the semantic layer, in the question's own words: say what a "
            "value counts or measures, never a column or metric name such as "
            "total_amount. Name the values the result holds and nothing it "
            "does not hold, with no unit or currency that neither the question "
            "nor the result names.\n\n"
            f"Question: {question}\n"
            f"Query: {json.dumps(request.record(), default=str)}\n"
            f"Rows ({len(rows)} of {record['rows']}, the first {TEXT_ROWS} shown): "
            f"{json.dumps(rows[:TEXT_ROWS], default=str)[:6000]}"
        )
        try:
            return self.write(prompt).strip() or plain
        except Exception:
            logger.warning("Could not word the answer", exc_info=True)
            return plain

    def _result(
        self,
        turn: _Turn,
        reply: plan.SemanticPlan,
        *,
        response: str,
        kind: str | None = None,
    ) -> dict[str, Any]:
        record = self.record(turn.project, turn.build, kind or reply.kind, None, None)
        record["missing"] = reply.missing if reply.kind == plan.NO_DIMENSION else None
        record["explanation"] = reply.explanation or None
        return {
            "type": "result",
            "answer": {
                "response": response,
                "sql_code": "",
                "sql_columns": [],
                "sql_response_from_db": None,
                "semantic_query": record,
            },
        }

    # -- a drafted metric ----------------------------------------------------

    def _draft(
        self,
        question: Question,
        turn: _Turn,
        reply: plan.SemanticPlan,
        draft: plan.DraftMetric,
    ) -> dict[str, Any] | str | _Miscount:
        """The result event that offers ``draft``, the draft of ``reply``, or
        why it is refused, worded to end a sentence: of personal data it
        names the column, never a value."""
        if question.asker is None:
            return "a metric is drafted only for a signed-in member"
        request = plan.request_of(reply)
        waiting = self.drafted()
        if draft.name in waiting:
            # Another asker's draft waits under this name; this one is offered
            # under the next free one, and its query follows.
            renamed = semantic_name(draft.name, turn.listed | waiting)
            request = replace(
                request,
                metrics=tuple(
                    renamed if m == draft.name else m for m in request.metrics
                ),
                order_by=tuple(
                    o.replace(draft.name, renamed) if o.lstrip("-") == draft.name else o
                    for o in request.order_by
                ),
            )
            draft = draft.model_copy(update={"name": renamed})
        try:
            computed = self.names.computed(turn.project, turn.build)
        except Exception:
            logger.warning("Cannot read what the served metrics compute", exc_info=True)
            computed = {}
        counted = (reply.counts or "").strip()
        counting = str(draft.agg or "").lower() in _COUNTING and draft.semantic_model
        refused = None
        # Before drafts.refusal: a count draft equal to a listed metric is
        # refused there with "query the listed metric instead", which is wrong
        # when that metric counts something else than the question does.
        if counted and counting:
            refused = self._miscounted(
                counted,
                {draft.name: str(draft.semantic_model).lower()},
                bool(draft.filter or request.filters or request.where),
            )
        if refused is None:
            try:
                served = self.names.group_bys(turn.project, turn.build, None)
            except Exception:
                logger.warning("Cannot read the group-bys served", exc_info=True)
                served = None
            refused = drafts.refusal(
                draft,
                tables=turn.retrieved.tables,
                metrics=turn.listed,
                personal=turn.offer.personal,
                computed=computed,
                served=served,
            )
        if refused is not None:
            return refused
        from auto_ontology.store.errors import LeaseHeldError

        text = drafts.render(draft)
        try:
            with self.draft_turn():
                checked = drafts.validate(turn.project, draft.name, text, self.clock)
        except LeaseHeldError:
            return "another drafted metric is being checked or added; ask again in a moment"
        except GraphContextError:
            raise
        except Exception as error:
            logger.warning("The draft could not be validated", exc_info=True)
            return f"the semantic layer could not check it: {error}"
        refused = drafts.layer_refusal(checked, draft.name)
        if refused is not None:
            return f"the semantic layer refuses it: {refused}"
        stored = self.store_draft(
            asker=question.asker,
            conversation_id=question.conversation_id,
            name=draft.name,
            definition=text,
            definition_hash=drafts.digest(text),
            words=drafts.words(draft),
            question=question.text,
            query=request.record(),
        )
        record = self.record(turn.project, turn.build, "draft", request, None)
        record["explanation"] = reply.explanation or None
        # The stored turn keeps the draft with its query, so a conversation
        # read back later can show it and ask where its confirmation stands.
        record["draft"] = draft_view(stored)
        return {
            "type": "result",
            "answer": {
                "response": (
                    "No metric of the semantic project measures this. I drafted one: "
                    f"{stored['words']} Confirm it to add it to the semantic layer, "
                    "and the question is answered with it."
                ),
                "sql_code": "",
                "sql_columns": [],
                "sql_response_from_db": None,
                "semantic_query": record,
                "draft": record["draft"],
                "state": PENDING,
            },
        }

    # -- a confirmed draft's question ----------------------------------------

    def run_record(
        self, project: Project, request_record: Mapping[str, Any]
    ) -> dict[str, Any]:
        """The answer to a stored request on the build ``project`` serves:
        what a confirmed draft answers with. Raises what the client raises."""
        request = QueryRequest.from_record(request_record)
        planned = project.plan(request)
        build = project.serving_build()
        record = self.record(project, build, plan.METRIC_QUERY, request, planned)
        return self.answer_of(None, request, project.execute(request), record)

    # -- a saved answer's query ------------------------------------------------

    def _served(self) -> tuple[Project, int]:
        """The system's semantic project and the build it serves now. Raises
        :class:`QueryFailed` when there is no project or no served build, or
        Hopsworks or the semantic layer does not answer."""
        try:
            project = self.project()
        except _Stop as stop:
            raise QueryFailed(str(stop)) from stop
        except Exception as error:
            raise QueryFailed(
                f"the semantic project cannot be opened: {error}"
            ) from error
        try:
            build = project.serving_build()
        except Exception as error:
            self._project = None
            raise QueryFailed(f"the semantic layer does not answer: {error}") from error
        if build is None:
            raise QueryFailed("the semantic project serves no build")
        return project, build

    def personal_now(self) -> tuple[plan.Personal, plan.Personal]:
        """What reads personal data in the build the system's semantic
        project serves now, and what may but cannot be told because that
        build's definition could not be read: for checking stored requests
        with :func:`~.plan.personal_refusal`, with no query and no model
        call.

        Raises :class:`QueryFailed` when there is no served build to ask or
        it does not list what a query can name. A graph that is not bound
        raises.
        """
        project, build = self._served()
        try:
            listing = self.names.group_bys(project, build, None)
        except Exception as error:
            raise QueryFailed(
                f"the semantic layer does not list its names: {error}"
            ) from error
        return self._personal_split(project, build, listing)

    def rerun(
        self, request_record: Mapping[str, Any], kind: str = plan.METRIC_QUERY
    ) -> dict[str, Any]:
        """The answer to a stored request, ``kind`` a metric query or a
        listing, on the build the system's semantic project serves now, with
        no model call: what refreshes a saved answer. The request is checked
        as a question's query is, against the metrics and group-bys that
        build offers and against personal data, then planned and run by the
        semantic layer as this process's login. The answer's text is plain.

        Raises :class:`QueryRefused` when the names or the plan are refused,
        as :class:`PersonalDataRefused` when the request names what reads
        personal data, and :class:`QueryFailed` when there is no served
        build to ask, when it cannot be told whether the request reads
        personal data, or when the semantic layer fails. A graph that is not
        bound raises.
        """
        project, build = self._served()
        request = QueryRequest.from_record(request_record)
        try:
            listed = {metric.name for metric in self.names.metrics(project, build)}
            group_bys = {
                metric: self.names.group_bys(project, build, metric)
                for metric in request.metrics
                if metric in listed
            }
            listing = self.names.group_bys(project, build, None)
        except Exception as error:
            raise QueryFailed(
                f"the semantic layer does not list its names: {error}"
            ) from error
        personal, unsure = self._personal_split(project, build, listing)
        reads_personal = plan.personal_refusal(request, personal)
        if reads_personal is not None:
            raise PersonalDataRefused(reads_personal)
        # Not a refusal for personal data: a caller drops what it kept on one.
        if plan.personal_refusal(request, unsure) is not None:
            raise QueryFailed(UNSURE_OF_PERSONAL)
        refused = plan.refused_names(request, group_bys, listing, personal)
        if refused is not None:
            raise QueryRefused(refused)
        try:
            planned = project.plan(request)
        except Exception as error:
            raise QueryRefused(str(error) or type(error).__name__) from error
        record = self.record(project, build, kind, request, planned)
        try:
            execution = project.execute(request)
        except Exception as error:
            raise QueryFailed(
                f"the semantic layer could not run the query: {error}"
            ) from error
        return self.answer_of(None, request, execution, record)


_DOCUMENT_STATEMENT = """\
- A statement from the documents (source "document") says what the \
passages state about the question: a definition, a rule, a step of a \
process. Give the numbers of the passages that state it in passages and \
the labels of the statements from documents it rests on in items, never \
in its text, and in sentences the numbers of the sentences of those \
passages it rests on, as 3.2 for the second sentence of passage [3], \
whatever their language: the answer quotes them from the passage.
- stated is true for a statement the passages state. A statement that says \
the documents do not state something has stated false and cites no passage \
or statement."""

_MERGED = f"""\
You answer a question in its own language from the result of a query of \
the semantic layer and passages of the organization's documents, in at \
most five statements of one or two sentences each.
- A statement from the data (source "data") says what the result holds: \
name the values it holds and nothing it does not, in the question's own \
words, never a column or metric name, with no unit or currency that \
neither the question nor the result names. It cites nothing.
{_DOCUMENT_STATEMENT}
- Say what the result is first, then what the documents add. Leave out a \
passage that adds nothing to the question."""

_REFUSED = f"""\
You answer a question in its own language from passages of the \
organization's documents, in at most five statements of one or two \
sentences each. The question also asks for data, which the semantic layer \
could not answer, for the reason given.
{_DOCUMENT_STATEMENT}
- Last, one statement from the data (source "data") that says which part \
of the question the data could not answer and gives the reason given, in \
the question's own language. It cites nothing.
- Leave out a passage that adds nothing to the question."""


def _item_record(item: OfferedItem) -> dict[str, Any]:
    """What an answer's record keeps of a statement of a document."""
    return {"kind": item.kind, "id": item.id, "name": item.name, "state": item.state}


@dataclass(frozen=True)
class _Miscount:
    """A count metric that counts something else than the question does:
    ``found`` is what the asker is told of it, and with ``repair``, what to
    do about it, what the model is told."""

    found: str
    repair: str

    def __str__(self) -> str:
        return f"{self.found}: {self.repair}"


def _gives_up(reply: plan.SemanticPlan) -> bool:
    """Whether ``reply`` answers with neither a query nor a draft."""
    return reply.kind in (plan.INFORMATION, plan.NO_DIMENSION) or (
        reply.kind == plan.NO_METRIC and reply.draft is None
    )


def _draft_refused(why: str) -> str:
    """The repair's reason for a draft refused because ``why``."""
    return f"the drafted metric is refused: {why}"


def draft_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """What the asker is shown of a stored draft."""
    return {
        "id": row["id"],
        "name": row["name"],
        "label": _label(row["definition"]) or row["name"],
        "hash": row["definition_hash"],
        "words": row["words"],
        "definition": row["definition"],
        "state": row["state"],
        "message": row.get("message"),
        "build_id": row.get("build_id"),
    }


def _label(definition: str) -> str | None:
    try:
        found = yaml.safe_load(definition) or {}
    except yaml.YAMLError:
        return None
    metrics = found.get("metrics") if isinstance(found, dict) else None
    return (metrics[0] or {}).get("label") if metrics else None


def _plain(rows: Sequence[Mapping[str, Any]], record: Mapping[str, Any]) -> str:
    """An answer's text without a model."""
    if not rows:
        return "The query returned no rows."
    if len(rows) == 1 and len(rows[0]) == 1:
        [(column, value)] = rows[0].items()
        return f"{column}: {value}."
    shown = f"{len(rows)} rows"
    if record.get("cut"):
        shown = f"the first {len(rows)} of {record['rows']} rows"
    return f"Here is the result, {shown}."


def configured() -> SemanticChat:
    """The chat of the system ``ontology.yaml`` names, as the process's
    Hopsworks login; nothing is opened until a question needs it."""
    from auto_ontology.hopsworks.semantic_publish import system_project
    from auto_ontology.retrieval.semantic_chat import documents

    return SemanticChat(open_project=system_project, documents=documents.configured())


__all__ = [
    "MAX_ROWS",
    "NODE_LABELS",
    "PersonalDataRefused",
    "QueryFailed",
    "QueryRefused",
    "Question",
    "SemanticChat",
    "UNSURE_OF_PERSONAL",
    "configured",
    "draft_view",
]
