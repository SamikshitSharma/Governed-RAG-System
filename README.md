# Governed RAG

Governed RAG is a dissertation research application for role-scoped access to synthetic enterprise records. The local workbench presents a released answer beside its authorized evidence and the decision record. The API can answer, refuse, or flag a material conflict. The default release runs offline on loopback.

## System architecture

- The Next.js workbench forwards authenticated requests to FastAPI. The server derives the principal and role from the session. Admin is a catalog-management role subject to server policy.
- Authorization constrains candidate retrieval. Evidence assessment checks coverage, applicability, precedence and material conflict before generation. The governed path checks material claims and can apply one bounded repair before its terminal decision.
- The catalog stores versioned documents, policy-assigned authority, active-version references and transactional audit. A catalog mutation invalidates stale release data. Citation reads recheck the active version and the current principal.
- The Linux release uses a loopback-only Nginx edge, private Next.js and FastAPI listeners, digest-reviewed images, and a separate release state volume. The application ships with hosted inference disabled in this profile.

| Path | Purpose |
| --- | --- |
| `app/` | Workbench, authenticated views and same-origin API proxy |
| `api/`, `enterprise/`, `modern_rag/` | Identity, catalog, query delivery and governed retrieval |
| `secure_release/` | Linux image definitions, Compose, offline state and recovery |
| `infra/student-pilot/` | One-disk Azure student pilot: templates, guest setup, limits and removal, refused without a new approval |
| `infra/private-pilot/` | Earlier two-disk private Azure mode, which costs money, with its host checks and backup |
| `experiments/` | Offline evaluation and blinded review tooling |
| `tests/` | Governance, authorization, catalog, identity, research and regression checks |

## Run locally

Use the [local Linux release runbook](docs/local-release.md) with a verified synthetic seed and separate operator-issued credentials. The normal browser entry is [127.0.0.1:3010](http://127.0.0.1:3010). Follow the [operator authentication runbook](docs/operator-authentication.md) for secure token handling. The [workbench design specification](docs/provenance-workbench.md) describes evidence navigation, theme and keyboard behavior.

For the frozen historical demonstration, use its archived checkout and [Demo runbook](docs/demo-runbook.md). Its data profile and credentials are separate from the current application.

## Evidence and limitations

- The original synthetic pilot and v1.1 development comparison provide descriptive results under provisional labels. The development correction used the same cases for diagnosis and comparison. [Experimental protocol](docs/enterprise-study-v1.md) · [Development amendment](docs/enterprise-study-v1.1.md)
- Hosted semantic integration was a separate, bounded engineering exercise with distinct reference cases and accounting. [Hosted integration runbook](docs/operation07-runbook.md)
- The Azure exercise used a temporary, SSH-restricted synthetic pilot. Two documented exceptions were the unexpected tenant-wide OpenID Connect grant, subsequently revoked and verified absent, and a disk/IP retention breach. The pilot resources and temporary identity were retired. The accepted dependency disposition applies to its scoped private environment.
- The historical 85 candidate-held-out questions are public in the preserved dataset. Independent confirmation requires a separately sourced and sealed replacement, adjudicated labels, and explicit operator approval from the [immutable research checkpoint](docs/local-release.md#immutable-research-checkpoint). [Evaluation contract](docs/confirmatory-replacement.md)

Use synthetic data for this release candidate. The private pilot evidence and known dependency limitations do not establish security for public deployment.

## License

The repository uses AGPL-3.0-or-later. Locally served font notices are in [public/font-licenses](public/font-licenses).
