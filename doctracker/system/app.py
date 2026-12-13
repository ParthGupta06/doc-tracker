"""System service: pod project API plus the course testing endpoints."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from doctracker import __version__, coverage_tracker
from doctracker.system.analysis import run_analysis
from doctracker.system.classify import load_config
from doctracker.system.gitops import CommitNotFound, GitFailure, RepositoryNotFound
from doctracker.system.models import AnalysisRequest, AnalysisResult, ErrorBody, TestSetupRequest
from doctracker.system.reviews import Review, ReviewDenied, ReviewRequest, ReviewUnavailable, record_review, review_key
from doctracker.system.storage import ANALYSIS_ID, AlreadySaved, StorageError, build_store

log = logging.getLogger("doctracker.system")

app = FastAPI(title="Documentation Tracker System", version=__version__,
              description="Teams 15/16 pod project API (Phase 2, Section 5) and course testing endpoints.")
store = build_store()
sessions: dict[str, dict[str, Any]] = {}
sessions_lock = threading.Lock()
active_session: str | None = None
SESSION_TTL = 720.0

TEST_PATHS = ("/test/setup", "/test/report")


def project_error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message})


def test_error(status: int, message: str, source: str = "system") -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message, "source": source})


def describe(exc: RequestValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "invalid request"
    first = errors[0]
    loc = [str(p) for p in first.get("loc", ()) if p != "body"]
    field = ".".join(loc)
    kind = first.get("type", "")
    if kind == "extra_forbidden":
        return "unexpected field"
    if kind == "json_invalid":
        return "request body is not valid JSON"
    if kind == "missing":
        return f"{field} is required"
    if kind == "string_pattern_mismatch" and field == "repository":
        return "repository must use the format owner/name"
    if kind == "string_pattern_mismatch":
        return f"{field} must be a 7-40 character hexadecimal commit SHA"
    if kind in ("string_type", "dict_type", "model_attributes_type"):
        return f"{field or 'body'} has the wrong type"
    return f"{field or 'body'}: {first.get('msg', 'invalid value')}"


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return coverage_tracker.call(active_session or '', validation_response, request, exc)


def validation_response(request: Request, exc: RequestValidationError) -> JSONResponse:
    message = describe(exc)
    log.info("request rejected", extra={"path": request.scope["route"].path, "reason": message})
    if request.url.path.endswith(TEST_PATHS):
        return test_error(400, message)
    return project_error(400, "INVALID_REQUEST", message)


@app.get("/health", tags=["operations"])
def health() -> dict[str, Any]:
    return {"status": "ok", "tool_version": __version__, "config_version": load_config().config_version,
            "storage": store.backend, "features": ["prose_detector"], "commit": os.getenv("RENDER_GIT_COMMIT")}


@app.post("/analyze", response_model=AnalysisResult, tags=["project"],
          responses={400: {"model": ErrorBody}, 404: {"model": ErrorBody}, 500: {"model": ErrorBody}})
def analyze(req: AnalysisRequest) -> Any:
    return coverage_tracker.call(active_session or '', analyze_request, req)


def analyze_request(req: AnalysisRequest) -> Any:
    try:
        return run_analysis(req, store)
    except RepositoryNotFound:
        return project_error(404, "REPOSITORY_NOT_FOUND", f"repository {req.repository} was not found or is not public")
    except CommitNotFound as exc:
        return project_error(404, "COMMIT_NOT_FOUND", f"commit {exc} was not found in {req.repository}")
    except StorageError:
        log.error("evidence write failed")
        return project_error(500, "STORAGE_FAILED", "analysis evidence write could not be confirmed")
    except GitFailure:
        log.error("analysis failed")
        return project_error(500, "ANALYSIS_FAILED", "repository analysis failed")
    except Exception:
        log.error("unexpected analysis failure")
        return project_error(500, "ANALYSIS_FAILED", "unexpected internal error")


@app.get("/analysis/{analysis_id}", response_model=AnalysisResult, tags=["project"],
         responses={404: {"model": ErrorBody}, 500: {"model": ErrorBody}})
def get_analysis(analysis_id: str) -> Any:
    return coverage_tracker.call(active_session or '', retrieve_request, analysis_id)


def retrieve_request(analysis_id: str) -> Any:
    if not ANALYSIS_ID.match(analysis_id):
        return project_error(404, "ANALYSIS_NOT_FOUND", f"analysis {analysis_id} does not exist")
    try:
        result = store.load(analysis_id)
    except StorageError:
        log.error("evidence read failed", extra={"analysis_id": analysis_id})
        return project_error(500, "STORAGE_FAILED", "saved analysis could not be retrieved")
    if result is None:
        return project_error(404, "ANALYSIS_NOT_FOUND", f"analysis {analysis_id} does not exist")
    return JSONResponse(content=result)


REVIEW_PATH = "/analysis/{analysis_id}/reviews/{finding_id}"


@app.post(REVIEW_PATH, status_code=201, response_model=Review, tags=["Team 16 review"],
          responses={code: {"model": ErrorBody} for code in (400, 403, 404, 409, 500, 503)})
def add_review(analysis_id: str, finding_id: str, request: ReviewRequest) -> Any:
    """Import an authorized GitHub decision, preserving the original finding."""
    try:
        return record_review(store, analysis_id, finding_id, request.comment_id)
    except LookupError:
        return project_error(404, "FINDING_NOT_FOUND", "unknown analysis or finding")
    except ReviewDenied:
        return project_error(403, "REVIEW_DENIED", "comment does not authorize this review")
    except ReviewUnavailable:
        return project_error(503, "REVIEW_UNAVAILABLE", "could not verify GitHub comment")
    except AlreadySaved:
        return project_error(409, "ALREADY_REVIEWED", "a decision already exists for this finding")
    except StorageError:
        return project_error(500, "STORAGE_FAILED", "could not verify review storage")


@app.get(REVIEW_PATH, response_model=Review, tags=["Team 16 review"],
         responses={code: {"model": ErrorBody} for code in (404, 500)})
def get_review(analysis_id: str, finding_id: str) -> Any:
    try:
        review = store.load(review_key(analysis_id, finding_id))
    except LookupError:
        review = None
    except StorageError:
        return project_error(500, "STORAGE_FAILED", "could not read review")
    if review is None:
        return project_error(404, "REVIEW_NOT_FOUND", "no decision found for this finding")
    return review


@app.post("/test/setup", status_code=201, tags=["testing"])
def test_setup(req: TestSetupRequest) -> Any:
    global active_session
    with sessions_lock:
        if req.session_id in sessions:
            return test_error(409, f"session {req.session_id} already exists")
        previous = sessions.get(active_session) if active_session else None
        if previous and not previous["report_read"] and time.monotonic() - previous["started"] < SESSION_TTL:
            return test_error(409, "another test session is active")
        try:
            tracker = coverage_tracker.start()
            if previous and active_session:
                previous["frozen"] = tracker.report(active_session)
            sessions[req.session_id] = {"setup": req.setup, "started": time.monotonic(),
                                        "report_read": False, "state": "preparing", "frozen": None}
            active_session = req.session_id
        except Exception:
            return test_error(500, "could not initialize coverage measurement for the session")
    try:
        tracker.begin(req.session_id)
    except Exception:
        with sessions_lock:
            sessions[req.session_id]["state"] = "failed"
            sessions[req.session_id]["report_read"] = True
        return test_error(500, "could not initialize coverage measurement for the session")
    with sessions_lock:
        sessions[req.session_id]["state"] = "ready"
    log.info("test session ready", extra={"session_id": req.session_id})
    return {"session_id": req.session_id}


@app.get("/test/report", tags=["testing"])
def test_report(session_id: str | None = Query(default=None)) -> Any:
    if not session_id:
        return test_error(400, "session_id query parameter is required")
    with sessions_lock:
        session = sessions.get(session_id)
        if session is None:
            return test_error(404, f"session {session_id} is unknown")
        if session["state"] == "preparing":
            return test_error(409, "session preparation is in progress")
        if session["state"] == "failed":
            return test_error(500, "session preparation failed")
        try:
            code = session["frozen"] if session["frozen"] is not None else coverage_tracker.start().report(session_id)
        except Exception:
            return test_error(500, "coverage could not be read")
        session["report_read"] = True
        return {"session_id": session_id, "coverage": {"code": code}}
