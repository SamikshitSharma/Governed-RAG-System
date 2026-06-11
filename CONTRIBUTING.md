# Contributing

This repository is maintained as a governed RAG reference implementation and portfolio project. Contributions should keep the system safe to publish, reproducible, and useful for future development.

## Development Principles

- Keep private corpora, generated vector stores, embeddings, logs, and credentials out of Git.
- Prefer small, reviewable changes with clear motivation.
- Document behavior that affects governance, RBAC, refusal logic, retrieval scoring, or evaluation metrics.
- Preserve local fallback behavior so the project can run without paid model APIs.
- Do not weaken access-control, trust, or faithfulness checks without explaining the tradeoff.

## Local Setup

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
py -3.11 -m pip install -r requirements.txt
npm install
Copy-Item .env.example .env
```

## Checks Before Committing

Run the checks that match your change:

```powershell
npm run build
py -3.11 main.py ingest --replace-existing
py -3.11 main.py query --question "What is the company mission?" --user-id demo --user-role public
```

If the backend is running locally:

```powershell
py -3.11 runtime_http_verify.py
```

## Data Safety

Before opening a pull request, verify that the diff does not include:

- `.env` files or real API keys
- NDA/private documents
- `vector_db/` contents
- `logs/` contents
- `.next/`, `.venv/`, `node_modules/`, or build caches
- Screenshots that reveal private data

## License

By contributing, you agree that your contribution is licensed under the GNU Affero General Public License v3.0 or later.
