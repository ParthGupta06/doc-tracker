"""Tester service: /test/setup, /test/run, /test/report (course cross-team testing interface)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from jsonschema import ValidationError
from pydantic import BaseModel, Field, StrictStr

from doctracker import __version__
from doctracker.tester.contract import validate
from doctracker.tester.suite import ACCEPTANCE_CRITERIA, COMPONENTS, TESTS, Ctx, Fail, SystemError_

log = logging.getLogger("doctracker.tester")

FIXTURE_REPO = os.environ.get("FIXTURE_REPO", "ParthGupta06/doc-tracker-fixtures")
OWN_SYSTEM = "https://doc-tracker-team16.onrender.com/system"
POD_SYSTEM = "https://documentationmodeldrifter-production.up.railway.app/system"
SETUP_TIMEOUT = min(float(os.environ.get("TESTER_SETUP_TIMEOUT", "110")), 110.0)
CALL_TIMEOUT = min(float(os.environ.get("TESTER_CALL_TIMEOUT", "90")), 90.0)
RUN_LIMIT = 570.0
REPORT_TIMEOUT = 15.0
HEALTH_TIMEOUT = 90.0

app = FastAPI(title="Documentation Tracker Tester", version=__version__,
              description="Team 16 automated suite for the Teams 15/16 pod project API.")

sessions: dict[str, dict[str, Any]] = {}
lock = asyncio.Lock()


class SetupBody(BaseModel):
    target_url: StrictStr


class RunBody(BaseModel):
    session_id: StrictStr = Field(min_length=1)


def err(status: int, message: str, source: str = "tester") -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message, "source": source})


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
    return err(400, f"invalid request: {field or 'body'} {first.get('msg', '')}".strip())


def normalized_url(url: str) -> str:
    if not re.fullmatch(r"https?://[^\s?#@\\]+", url) or re.search(r"%(?![0-9a-fA-F]{2})", url):
        raise ValueError
    parts = urlsplit(url)
    if not parts.hostname or parts.port == 0:
        raise ValueError
    parsed = httpx.URL(url)
    if not parsed.host or parsed.path.rstrip("/").endswith("/test"):
        raise ValueError
    return str(parsed).rstrip("/")


def own_system(target: str) -> bool:
    url = normalized_url(target)
    parts = urlsplit(url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"} and parts.path == "/system"
    return url == OWN_SYSTEM or (local and not os.getenv("RENDER"))


@app.get("/health", tags=["operations"])
def health() -> dict[str, Any]:
    return {"status": "ok", "tool_version": __version__, "fixture_repo": FIXTURE_REPO, "tests": len(TESTS),
            "commit": os.getenv("RENDER_GIT_COMMIT")}


@app.post("/test/setup", status_code=201, tags=["testing"])
async def setup(body: SetupBody) -> Any:
    try:
        normalized = normalized_url(body.target_url)
    except (ValueError, httpx.InvalidURL):
        return err(400, "target_url must be an HTTP(S) system base without credentials, query, fragment or /test")
    if os.getenv("RENDER") and normalized not in {OWN_SYSTEM, POD_SYSTEM}:
        return err(400, "use a registered Pod 15/16 system URL")
    target = body.target_url.rstrip("/")
    session_id = str(uuid.uuid4())
    try:
        async with httpx.AsyncClient(timeout=SETUP_TIMEOUT) as client:
            resp = await asyncio.wait_for(
                client.post(f"{target}/test/setup", json={"session_id": session_id, "setup": {}}), SETUP_TIMEOUT)
    except (httpx.HTTPError, TimeoutError) as exc:
        log.warning("system setup unreachable", extra={"target_url": target, "error": type(exc).__name__})
        return err(500, f"system setup could not be reached: {type(exc).__name__}", "communication")
    except Exception:
        return err(500, "tester could not prepare the session")
    if resp.status_code != 201:
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        message = payload.get("message") if isinstance(payload, dict) else None
        source = payload.get("source") if isinstance(payload, dict) else None
        if not isinstance(message, str) or not message.strip():
            message = f"system setup returned HTTP {resp.status_code}"
        if source not in ("tester", "system", "communication", "unknown"):
            source = "system"
        return err(resp.status_code if resp.status_code >= 400 else 500, message, source)
    try:
        returned = resp.json().get("session_id")
    except (ValueError, AttributeError):
        returned = None
    if returned != session_id:
        return err(500, "system setup did not return the supplied session_id", "system")
    sessions[session_id] = {"target_url": target, "state": "ready", "report": None}
    log.info("tester session ready", extra={"session_id": session_id, "target_url": target})
    return {"session_id": session_id}


def coverage_block(executed: list[Any], code: dict[str, Any] | None,
                   judged: list[Any] | None = None) -> dict[str, Any]:
    """Contract v2.5.0 section 5: components from tests the target answered (pass, fail or a
    system error); criteria only from tests that ended pass or fail."""
    comps = sorted({c for t in executed for c in t.components})
    acs = sorted({a for t in (executed if judged is None else judged) for a in t.criteria})
    return {
        "code": code or {"covered": None, "total": None,
                         "basis": "Source lines; target instrumentation unavailable"},
        "component": {"covered": len(comps), "total": len(COMPONENTS),
                      "basis": "Components C1-C7 listed in the pod specification exercised by at least one "
                               "executed test: " + (", ".join(comps) or "none")},
        "system": {"covered": len(acs), "total": len(ACCEPTANCE_CRITERIA),
                   "basis": "Acceptance criteria AC-01 to AC-10 (pod-contract.md v2.5.0 section 5), each counted "
                            "once, from tests that ended pass or fail: " + (", ".join(acs) or "none")},
    }


# Each design assertion requires every listed case to reach a verdict. Local-only
# review and restart checks stay in the denominator even on a clean pod run.
DESIGN_TESTS = {
    "D1": {"T-01", "T-06", "T-07"},
    "D2": {"T-02", "T-03", "T-04", "T-05"},
    "D3": {"T-18", "T-19", "T-20"},
    "D4": {"T-21"},
    "D5": {"T-14", "T-15", "T-16"},
    "D6": {"T-08", "T-09", "T-10", "T-11", "T-12", "T-13"},
    "D7": {"T-17"},
    "D8": {"T-23"},
    "D9": set(),
    "D10": set(),
}


def model_coverage(judged: list[Any]) -> dict[str, Any]:
    ids = {case.test_id for case in judged}
    covered = [name for name, cases in DESIGN_TESTS.items() if cases and cases <= ids]
    return {"covered": len(covered), "total": len(DESIGN_TESTS),
            "basis": f"Team 16 design v{__version__}, all mapped cases judged: {', '.join(covered) or 'none'}. "
                     f"https://github.com/ParthGupta06/doc-tracker/blob/v{__version__}/docs/SYSTEM.md#design-coverage"}


def valid_code_coverage(value: Any) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("basis"), str) or not value["basis"]:
        return False
    cov, tot = value.get("covered"), value.get("total")
    if cov is None and tot is None:
        return True
    return type(cov) is int and type(tot) is int and 0 <= cov <= tot


def unavailable_coverage(reason: str) -> dict[str, Any]:
    return {"covered": None, "total": None, "basis": "Source lines unavailable: " + reason}


async def fetch_code_coverage(client: httpx.AsyncClient, target: str, session_id: str) -> dict[str, Any]:
    try:
        resp = await asyncio.wait_for(client.get(f"{target}/test/report", params={"session_id": session_id},
                                                timeout=REPORT_TIMEOUT), REPORT_TIMEOUT)
        if resp.status_code != 200:
            return unavailable_coverage(f"system report returned HTTP {resp.status_code}")
        code = resp.json().get("coverage", {}).get("code")
    except (httpx.HTTPError, TimeoutError) as exc:
        return unavailable_coverage(type(exc).__name__ + " reading system report")
    except (ValueError, AttributeError):
        return unavailable_coverage("invalid system report body")
    return code if valid_code_coverage(code) else unavailable_coverage("invalid code coverage shape")


async def target_features(client: httpx.AsyncClient, target: str) -> tuple[set[str] | None, str | None]:
    try:
        response = await asyncio.wait_for(client.get(f'{target}/health', timeout=HEALTH_TIMEOUT), HEALTH_TIMEOUT)
    except (httpx.HTTPError, TimeoutError):
        return None, 'communication'
    try:
        if response.status_code != 200:
            return None, 'system'
        body = response.json()
        validate(body, 'Health')
        return set(body.get('features', ['prose_detector'])), None
    except (ValueError, ValidationError):
        return None, 'system'


@app.post("/test/run", tags=["testing"])
async def run(body: RunBody) -> Any:
    async with lock:
        session = sessions.get(body.session_id)
        if session is None:
            return err(404, f"session {body.session_id} is unknown")
        if session["state"] != "ready":
            return err(409, f"session {body.session_id} has already run or is running")
        session["state"] = "running"
    target = session["target_url"]
    results: list[dict[str, Any]] = []
    covered: list[Any] = []
    judged: list[Any] = []
    current: str | None = None
    aborted: str | None = None
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT) as client:
        ctx = Ctx(client=client, target=target, fixture_repo=FIXTURE_REPO)

        async def execute() -> None:
            nonlocal current
            features, health_error = await target_features(client, target)
            for case in TESTS:
                current = case.test_id
                if case.fn is None:
                    results.append({'test_id': current, 'outcome': 'skip', 'message': case.skip_reason})
                    current = None
                    continue
                if case.feature and features is None:
                    results.append({'test_id': current, 'outcome': 'error', 'source': health_error,
                                    'message': 'target features unknown because /health failed'})
                    current = None
                    continue
                fn = case.fn
                if case.feature and case.feature not in (features or set()):
                    if case.fallback and (case.fallback[0] is None or case.fallback[0] in (features or set())):
                        fn = case.fallback[1]
                    else:
                        results.append({'test_id': current, 'outcome': 'skip',
                                        'message': f'target does not implement {case.feature}'})
                        current = None
                        continue
                ctx.answered = False
                try:
                    message = await fn(ctx)
                    result = {'test_id': current, 'outcome': 'pass', 'message': message}
                except Fail as exc:
                    result = {'test_id': current, 'outcome': 'fail', 'message': str(exc)}
                except SystemError_ as exc:
                    result = {'test_id': current, 'outcome': 'error', 'source': 'system', 'message': str(exc)}
                except (httpx.HTTPError, TimeoutError) as exc:
                    result = {'test_id': current, 'outcome': 'error', 'source': 'communication',
                              'message': type(exc).__name__ + ' contacting the system'}
                results.append(result)
                if ctx.answered and (result['outcome'] in ('pass', 'fail') or result.get('source') == 'system'):
                    covered.append(case)
                if result['outcome'] in ('pass', 'fail'):
                    judged.append(case)
                current = None
        try:
            await asyncio.wait_for(execute(), timeout=RUN_LIMIT)
        except TimeoutError:
            aborted = 'tester run limit reached'
        except Exception as exc:
            log.exception('tester aborted')
            aborted = f'tester aborted ({type(exc).__name__})'
        if aborted:
            done = {r['test_id'] for r in results}
            for case in TESTS:
                if case.test_id not in done:
                    r = {'test_id': case.test_id, 'outcome': 'error' if case.test_id == current else 'skip',
                         'message': aborted}
                    if case.test_id == current:
                        r['source'] = 'tester'
                    results.append(r)
        code = await fetch_code_coverage(client, target, body.session_id)
    coverage = coverage_block(covered, code, judged)
    if own_system(target):
        coverage["model"] = model_coverage(judged)
    report = {'session_id': body.session_id, 'target_url': target, 'results': results, 'coverage': coverage}
    session['report'] = report
    session['state'] = 'aborted' if aborted else 'done'
    if aborted:
        return err(500, aborted)
    return report


@app.get("/test/report", tags=["testing"])
def report(session_id: str | None = Query(default=None)) -> Any:
    if not session_id:
        return err(400, "session_id query parameter is required")
    session = sessions.get(session_id)
    if session is None:
        return err(404, f"session {session_id} is unknown")
    if session["report"] is None:
        return err(409, "the suite has not ended; retry the lookup later")
    return session["report"]
