"""Deterministic document policy shared by retrieval, inventory and generation."""
from __future__ import annotations

import json

from config import ROLES_CONFIG, get_allowed_authorities

POLICY_VERSION = "authority-roles-v1"
CONFIGURATION_VERSION = "governed-rag-operation-05-v1"


def permits(role: str, authority: object, allowed_roles: object) -> bool:
    return (
        role in ROLES_CONFIG["roles"]
        and isinstance(authority, str)
        and authority in get_allowed_authorities(role)
        and isinstance(allowed_roles, list)
        and all(isinstance(item, str) and item in ROLES_CONFIG["roles"] for item in allowed_roles)
        and role in allowed_roles
    )


def permits_stored(role: str, chunk_id: str, metadata: object) -> bool:
    if (
        not isinstance(metadata, dict)
        or not isinstance(chunk_id, str)
        or not chunk_id
        or metadata.get("chunk_id") != chunk_id
        or not isinstance(metadata.get("doc_id"), str)
        or not metadata["doc_id"].strip()
        or not isinstance(metadata.get("allowed_roles"), str)
    ):
        return False
    try:
        allowed_roles = json.loads(metadata["allowed_roles"])
    except (ValueError, RecursionError):
        return False
    return permits(role, metadata.get("authority"), allowed_roles)


def display_name(value: str) -> str:
    """Return a display label without local or remote location information."""
    name = value.split("?", 1)[0].split("#", 1)[0].replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(character for character in name if character.isprintable()) or "Document"
