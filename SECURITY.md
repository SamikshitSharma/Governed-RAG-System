# Security Policy

## Sensitive Assets

Do not publish or attach:

- OpenAI, Anthropic, Azure, GitHub, or other service credentials
- `.env` or backup environment files
- Private NDA corpora or enterprise documents
- Generated embeddings, vector stores, Chroma databases, or retrieval caches
- Audit logs containing prompts, retrieved evidence, source traces, local paths, or user identifiers

The public sample corpus in `data/raw_documents/` is synthetic and intended for demonstration only.

## Reporting Issues

If you find a security issue in this project, do not open a public issue with exploit details or secrets. Contact the repository owner privately, then rotate any exposed credentials immediately.

## Maintainer Checklist

Before publishing a release or pushing a cleanup commit:

- Run a secret scan over tracked files.
- Confirm `.env`, logs, vector databases, and build artifacts are ignored.
- Review screenshots and demo artifacts for private information.
- Confirm Azure deployment scripts do not hard-code secrets.
- Rotate any credential that may have been exposed in local files or logs.
