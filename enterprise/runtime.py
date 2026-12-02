"""Operation 08 query runtime. Hosted mode never reads benchmark labels."""
from answer_generator import AnswerGenerator
from query import run_query

from enterprise.catalog import Catalog, LOCAL_MODEL
from enterprise.hosting import MAX_QUESTION_BYTES, ResearchProvider, enabled
from enterprise.retrieval import ActiveIndex, LocalView
from modern_rag.pipeline import run
from modern_rag.providers import EMBED, GENERATE, VERIFY, Unavailable


class DeferredAudit:
    def log_rag_response(self, response):
        pass  # Release is authorized and audited by the HTTP responder.


def execute(question, actor, observe=None, synthetic_confirmed=False):
    view = ActiveIndex(Catalog(), actor)

    def local(reason=None, usage=(), hosted=None):
        response = run_query(question, actor.subject, actor.role, store=LocalView(view),
                             generator=AnswerGenerator(governed=True), audit=DeferredAudit())
        release = response.pipeline_stages["release"]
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

    admitted = enabled() and actor.research and synthetic_confirmed and 1 <= len(question.encode()) <= MAX_QUESTION_BYTES
    # Withhold hosted operation for this view if even one visible active record
    # lacks curated provenance/vectors. Local extraction retains its coverage.
    if not admitted:
        return local("hosted-request-not-admitted" if enabled() else None), view.generation
    if not view.learned or view.learned.keys() != view.chunks.keys():
        return local("active-view-includes-local-only-evidence"), view.generation
    try:
        provider = ResearchProvider(actor, view.generation)
    except (Unavailable, OSError):
        return local("hosted-provider-unavailable"), view.generation
    result = run(question, actor.subject, actor.role, view, provider, local, audit=DeferredAudit(), observe=observe)
    result.pipeline_stages["release"].update(configuration_version="op08-operational-v1",
                                              corpus=view.manifest["corpus"], catalog_generation=view.generation)
    return result, view.generation


def system(actor):
    with Catalog().transaction() as db:
        state = db.execute("SELECT corpus,generation,dense_model FROM catalog_state WHERE id=1").fetchone()
    hosted = enabled() and actor.research and state["dense_model"] == EMBED
    inspect = actor.role in {"admin", "auditor"}
    return {"profile": "operation08", "configured_vector_store": "sqlite-catalog",
            "vector_store": "sqlite-catalog", "corpus": state["corpus"], "catalog_generation": state["generation"],
            "learned_index": state["dense_model"], "local_fallback": LOCAL_MODEL,
            "provider_status": "configured" if hosted else "disabled",
            "embedding_model": EMBED if hosted else LOCAL_MODEL,
            "configured_inference": GENERATE if hosted else "local-extractive",
            "verification_backend": VERIFY if hosted else "local-exact",
            "admin": actor.role == "admin", "mutation_audit_access": inspect,
            "history_access": inspect, "inspect_details": inspect,
            "catalog": True, "research_access": inspect, "hosted_research": hosted}
