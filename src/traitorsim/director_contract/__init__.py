"""Opt-in offline normalized authority/disclosure contract candidate."""

from .models import Artifact
from .projection import ContractError, canonical_json, project, validate_artifact

__all__ = [
    "Artifact",
    "ContractError",
    "canonical_json",
    "project",
    "validate_artifact",
]
