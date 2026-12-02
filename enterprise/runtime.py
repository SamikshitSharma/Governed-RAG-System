"""Operation 08 local runtime. Hosted mode is an explicit separate research path."""
from answer_generator import AnswerGenerator
from query import run_query

from enterprise.catalog import Catalog, LOCAL_MODEL
from enterprise.retrieval import ActiveIndex, LocalView


class DeferredAudit:
    def log_rag_response(self, response):
        pass  # Release is authorized and audited by the HTTP responder.


def execute(question, actor, observe=None, synthetic_confirmed=False):
    catalog = Catalog()
    view = ActiveIndex(catalog, actor)
    response = run_query(question, actor.subject, actor.role, store=LocalView(view),
                         generator=AnswerGenerator(governed=True), audit=DeferredAudit())
    release = response.pipeline_stages["release"]
    release.update(configuration_version="op08-operational-v1", embedding_model=LOCAL_MODEL,
                   verification_backend="local-exact" if response.generated_answer else None)
    return response, view.generation

def system(actor):
    with Catalog().transaction() as db:
        state = db.execute("SELECT corpus,generation FROM catalog_state WHERE id=1").fetchone()
    return {"vector_store": "sqlite-catalog", "corpus": state["corpus"], "catalog_generation": state["generation"],
            "configured_inference": "local-extractive", "verification_backend": "local-exact",
            "admin": actor.role == "admin", "mutation_audit_access": actor.role in {"admin","auditor"},
            "catalog": True, "research_access": False}
