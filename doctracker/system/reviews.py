"""Team 16 review records. Only GitHub supplies the decision and actor."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from doctracker.system.storage import ANALYSIS_ID, EvidenceStore, StorageError

REVIEW_REPO = os.environ.get("REVIEW_REPO", "ParthGupta06/doc-tracker")
FINDING_ID = re.compile(r"fnd-[0-9a-f]{16}")


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment_id: int = Field(strict=True, gt=0, le=2**63 - 1)


class Actor(BaseModel):
    id: int
    login: str = Field(min_length=1)
    type: str


class Comment(BaseModel):
    id: int
    user: Actor
    author_association: str
    created_at: datetime
    updated_at: datetime
    html_url: str
    body: str


class Review(BaseModel):
    analysis_id: str
    finding_id: str
    head_commit: str
    reviewer: str
    reviewer_id: int
    decision: Literal["CONFIRMED", "DISMISSED"]
    reviewed_at: datetime
    comment_url: str


class ReviewDenied(Exception):
    pass


class ReviewUnavailable(Exception):
    pass


def review_key(analysis_id: str, finding_id: str) -> str:
    if not ANALYSIS_ID.fullmatch(analysis_id) or not FINDING_ID.fullmatch(finding_id):
        raise LookupError
    return f"review-{analysis_id}-{finding_id}"


def github_comment(comment_id: int) -> Comment:
    try:
        response = httpx.get(
            f"https://api.github.com/repos/{REVIEW_REPO}/issues/comments/{comment_id}",
            timeout=10, follow_redirects=False,
        )
        if response.status_code == 404:
            raise ReviewDenied
        response.raise_for_status()
        comment = Comment.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError) as exc:
        raise ReviewUnavailable from exc
    if (comment.id != comment_id or comment.user.type != "User"
            or comment.author_association not in {"OWNER", "COLLABORATOR"}
            or comment.created_at != comment.updated_at):
        raise ReviewDenied
    return comment


def record_review(store: EvidenceStore, analysis_id: str, finding_id: str, comment_id: int) -> Review:
    key = review_key(analysis_id, finding_id)
    result = store.load(analysis_id)
    if result is None or not any(f.get("finding_id") == finding_id for f in result.get("issues", [])):
        raise LookupError
    if result.get("analysis_id") != analysis_id or not result.get("head_commit"):
        raise StorageError("inconsistent analysis record")
    comment = github_comment(comment_id)
    head = result["head_commit"]
    prefix = f"/doctracker {analysis_id} {finding_id} {head} "
    body = comment.body.strip()
    if body == prefix + "CONFIRMED":
        decision: Literal["CONFIRMED", "DISMISSED"] = "CONFIRMED"
    elif body == prefix + "DISMISSED":
        decision = "DISMISSED"
    else:
        raise ReviewDenied
    review = Review(analysis_id=analysis_id, finding_id=finding_id, head_commit=head,
                    reviewer=comment.user.login, reviewer_id=comment.user.id, decision=decision,
                    reviewed_at=comment.created_at, comment_url=comment.html_url)
    store.save(key, review.model_dump(mode="json"))
    return review
