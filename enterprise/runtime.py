"""Operation 08 query runtime. Hosted mode never reads benchmark labels."""
import sqlite3
from answer_generator import AnswerGenerator
from query import run_query

from enterprise.catalog import Catalog, LOCAL_MODEL, Rejected
from enterprise.hosting import PILOT_CASES, ResearchProvider, enabled, pilot_case
from enterprise.public_answering import OMISSION_MESSAGES, PARTIAL_MESSAGE, PublicCorpusAssessor
from enterprise.public_corpus import PUBLIC_CORPUS_ID
from enterprise.retrieval import ActiveIndex, LocalView
from models import DecisionType, RetrievedDocument
from modern_rag.pipeline import run
from modern_rag.providers import EMBED, GENERATE, VERIFY, Unavailable


class DeferredAudit:
    def log_rag_response(self, response):
        pass  # Release is authorized and audited by the HTTP responder.


def execute(question, actor, observe=None, synthetic_confirmed=False):
    case = pilot_case(actor.role, question)
    approved = enabled()
    admitted = approved and actor.research and synthetic_confirmed and case
    # Only an admitted hosted request reads learned vectors. Every other query never touches them.
    view = ActiveIndex(Catalog(), actor, learned=bool(admitted))

    def local(reason=None, usage=(), hosted=None):
        assessor = public_assessor(view, actor)
        store = PublicView(view, assessor) if assessor else LocalView(view)
        response = run_query(question, actor.subject, actor.role, store=store,
                             generator=AnswerGenerator(governed=True), audit=DeferredAudit(), assessor=assessor)
        release = response.pipeline_stages["release"]
        if assessor:
            # Explanations for the authentic public corpus only. Release itself is still decided by query.py.
            release.update(applicability=assessor.applicability, clarification=assessor.clarification)
        release.update(completeness=completeness(response, assessor))
        release.update(configuration_version="op08-operational-v1", embedding_model=LOCAL_MODEL,
                       verification_backend="local-exact" if response.generated_answer else None,
                       fallback_reason=reason, provider_usage=list(usage),
                       corpus=view.manifest["corpus"], catalog_generation=view.generation)
        if hosted:
            total = round(hosted["hosted_elapsed_ms"] + response.total_latency_ms, 2)
            release["timings_ms"].update(fallback_ms=response.total_latency_ms, total=total)
            release.update(hosted)
            response.total_latency_ms = total
        return response

    # Withhold hosted operation for this view if even one visible active record
    # lacks curated provenance/vectors. Local extraction retains its coverage.
    if not admitted:
        return local("hosted-request-not-admitted" if approved else None), view.generation
    from enterprise.corpus import CORPUS_SHA
    if view.manifest["snapshot_sha"] != CORPUS_SHA:
        return local("synthetic-snapshot-not-approved"), view.generation
    if not view.learned or view.learned.keys() != view.chunks.keys():
        return local("active-view-includes-local-only-evidence"), view.generation
    try:
        provider = ResearchProvider(actor, view.generation, case)
    except (Unavailable, OSError, sqlite3.Error):
        return local("hosted-provider-unavailable"), view.generation
    result = run(question, actor.subject, actor.role, view, provider, local, audit=DeferredAudit(), observe=observe)
    result.pipeline_stages["release"].update(configuration_version="op08-operational-v1",
                                              corpus=view.manifest["corpus"], catalog_generation=view.generation)
    result.pipeline_stages["release"].setdefault("completeness", completeness(result, None))
    return result, view.generation


def completeness(response, assessor) -> dict:
    """The machine-readable answer scope of a final decision, set by trusted code after release.

    ``complete`` and ``partial`` come only from the public-corpus assessor's comparison of the released passages
    with the matched section. Other corpora make no completeness claim (``not_assessed``). Withheld responses
    say whether the user can resolve them by rephrasing (``clarification_required``), whether review is needed
    (``review_required``), or that nothing was released (``refused``). Nothing here changes the decision.
    """
    release = response.pipeline_stages["release"]
    empty = {"basis": None, "message": None, "omissions": [], "sources": [], "more_sources": 0}
    if response.final_decision == DecisionType.REFUSE:
        return empty | {"status": "refused"}
    if response.final_decision == DecisionType.FLAG:
        resolvable = bool(release.get("clarification") or release.get("applicability"))
        return empty | {"status": "clarification_required" if resolvable else "review_required"}
    coverage = assessor.coverage if assessor else None
    if coverage is None:
        return empty | {"status": "not_assessed"}
    result = {**coverage, "omissions": list(coverage["omissions"]), "sources": list(coverage["sources"])}
    released = [line[2:line.rindex(" [Document")] for line in response.response_text.splitlines()
                if line.startswith("- ") and " [Document" in line]
    if set(released) != set(assessor.released):
        # Defensive: repair may drop statements after assessment. The answer is then never described as complete.
        result["omissions"].append({"facet": None, "section": None, "reason": "claims_removed_by_verification",
                                    "message": OMISSION_MESSAGES["claims_removed_by_verification"]})
        result.update(status="partial", message=PARTIAL_MESSAGE)
    return result


def public_assessor(view, actor):
    """The public-corpus evidence interpretation, or None so every other corpus keeps the research assessor."""
    if view.manifest["corpus"] != PUBLIC_CORPUS_ID:
        return None
    authorized = [RetrievedDocument(key, chunk.text, 0, chunk.metadata) for key, chunk in view.chunks.items()
                  if view.allowed(chunk, actor.role)]
    return PublicCorpusAssessor(authorized)


class PublicView(LocalView):
    """Local retrieval plus the uniquely heading-matched section, for the public corpus only."""

    def __init__(self, view, assessor):
        super().__init__(view)
        self.assessor = assessor
        self.question = None

    def retrieve(self, query, role, top_k):
        self.question = query
        return super().retrieve(query, role, top_k)

    def evidence_context(self, documents, role):
        context = super().evidence_context(documents, role)
        view = self.view
        if self.question is None or role != view.actor.role:
            return context
        present = {document.chunk_id for document in context}
        located = [key for key in (document.chunk_id for document in self.assessor.locate(self.question))
                   if key not in present and key in view.chunks and view.allowed(view.chunks[key], role)]
        return context + [RetrievedDocument(key, view.chunks[key].text, 0, view.chunks[key].metadata) for key in located]


def system(actor):
    with Catalog().transaction() as db:
        state = db.execute("SELECT corpus,generation,dense_model FROM catalog_state WHERE id=1").fetchone()
    if state is None:
        raise Rejected(503, "catalog-state-unavailable")
    hosted = (enabled() and actor.research and any(role == actor.role for role, _ in PILOT_CASES)
              and state["dense_model"] == EMBED)
    inspect = actor.role in {"admin", "auditor"}
    return {"profile": "operation08", "configured_vector_store": "sqlite-catalog",
            "vector_store": "sqlite-catalog", "corpus": state["corpus"], "catalog_generation": state["generation"],
            # Only what a question can reach: stored learned vectors are unused unless hosted research is available.
            "learned_index": state["dense_model"] if hosted else None, "local_fallback": LOCAL_MODEL,
            "provider_status": "configured" if hosted else "disabled",
            "embedding_model": EMBED if hosted else LOCAL_MODEL,
            "configured_inference": GENERATE if hosted else "local-extractive",
            "verification_backend": VERIFY if hosted else "local-exact",
            "admin": actor.role == "admin", "mutation_audit_access": inspect,
            "history_access": inspect, "inspect_details": inspect,
            "catalog": True, "research_access": inspect, "hosted_research": hosted}
