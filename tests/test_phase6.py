"""Team 16 acceptance checks supplementing the unmodified 33-case pod suite."""
import base64
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
import pytest

from doctracker import logging_setup
from doctracker.system import analysis, gitops, reviews
from doctracker.system import app as system
from doctracker.system.storage import AlreadySaved, GitHubStore, LocalStore, StorageError, build_store
from doctracker.tester import app as tester
from scripts.pr_summary import summary
from scripts.run_suite import run_once
from tests.test_api import COMMITS, REPO, analyze, client


@pytest.fixture
def review_case(monkeypatch, tmp_path):
    monkeypatch.setattr(system, "store", LocalStore(str(tmp_path)))
    result = analyze(repository=REPO, commit_id=COMMITS["c1-impl-only"]).json()
    comment = {
        "user": {"id": 21, "type": "User", "login": "fixture-reviewer"},
        "id": 42, "author_association": "COLLABORATOR",
        "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
        "html_url": "https://github.com/fixture/team/issues/1#issuecomment-42",
    }

    def respond(url, **kwargs):
        assert url == f"https://api.github.com/repos/{reviews.REVIEW_REPO}/issues/comments/42"
        return httpx.Response(200, json=comment, request=httpx.Request("GET", url))

    monkeypatch.setattr(reviews.httpx, "get", respond)
    path = f"/system/analysis/{result['analysis_id']}"
    return result, comment, path


def instruction(result, finding, decision):
    return f"/doctracker {result['analysis_id']} {finding} {result['head_commit']} {decision}"


def test_authorized_decisions_preserve_analysis(review_case, tmp_path, monkeypatch):
    result, comment, path = review_case
    for issue, decision in zip(result["issues"], ["CONFIRMED", "DISMISSED"], strict=True):
        finding = issue["finding_id"]
        comment["body"] = instruction(result, finding, decision)
        url = f"{path}/reviews/{finding}"
        assert client.get(url).status_code == 404
        response = client.post(url, json={"comment_id": 42})
        assert response.status_code == 201
        assert response.json() == {
            "analysis_id": result["analysis_id"], "finding_id": finding, "head_commit": result["head_commit"],
            "reviewer": "fixture-reviewer", "reviewer_id": 21, "decision": decision,
            "reviewed_at": comment["created_at"], "comment_url": comment["html_url"],
        }
        monkeypatch.setattr(system, "store", LocalStore(str(tmp_path)))
        assert client.post(url, json={"comment_id": 42}).status_code == 409
        assert client.get(url).json() == response.json()
    assert client.get(path).json() == result


@pytest.mark.parametrize("override", [
    {"author_association": "NONE"}, {"author_association": "CONTRIBUTOR"},
    {"user": {"type": "Bot", "login": "bot", "id": 2}}, {"id": 51},
    {"updated_at": "2026-12-01T01:00:00Z"}, {"body": "/doctracker other-run CONFIRMED"},
])
def test_reject_unauthorized_or_unlinked(review_case, override):
    result, comment, path = review_case
    finding = result["issues"][0]["finding_id"]
    comment["body"] = instruction(result, finding, "CONFIRMED")
    comment.update(override)
    url = f"{path}/reviews/{finding}"
    assert client.post(url, json={"comment_id": 42}).status_code == 403
    assert client.get(url).status_code == 404
    assert client.get(path).json() == result


def test_review_verification_and_write_failures(review_case, monkeypatch):
    result, comment, path = review_case
    finding = result["issues"][0]["finding_id"]
    url = f"{path}/reviews/{finding}"
    assert client.post(url, json={"comment_id": 42, "reviewer": "fake"}).status_code == 400
    assert client.post(f"{path}/reviews/fnd-0123456789abcdef", json={"comment_id": 42}).status_code == 404
    assert client.post(url, json={"comment_id": 42}).status_code == 503  # malformed GitHub response
    comment["body"] = instruction(result, finding, "CONFIRMED")

    def fail(*args):
        raise StorageError

    monkeypatch.setattr(system.store, "save", fail)
    assert client.post(url, json={"comment_id": 42}).status_code == 500
    assert client.get(url).status_code == 404
    monkeypatch.setattr(system.store, "load", fail)
    assert client.get(url).status_code == 500


def test_concurrent_publish(tmp_path):
    store = LocalStore(str(tmp_path))

    def publish(i):
        try:
            store.save("key", {"winner": i})
            return i
        except AlreadySaved:
            return None

    with ThreadPoolExecutor(max_workers=4) as workers:
        winners = list(workers.map(publish, range(8)))
    assert [w for w in winners if w is not None] == [store.load("key")["winner"]]


def test_github_cold_reads_and_no_credential_in_logs(monkeypatch, caplog):
    token = "SYNTHETIC-AC09-ONLY"
    data = {}
    calls = []

    def api(request):
        assert request.headers["authorization"] == f"Bearer {token}"
        key = request.url.path
        if request.method == "PUT":
            payload = json.loads(request.content)
            assert "sha" not in payload and payload["branch"] == "main"
            if key in data:
                return httpx.Response(422)
            data[key] = base64.b64decode(payload["content"])
            return httpx.Response(201)
        assert request.url.params["ref"] == "main"
        calls.append(key)
        if key in data:
            return httpx.Response(200, content=data[key])
        return httpx.Response(404)

    def connect():
        store = GitHubStore("team/evidence", token)
        headers = store.client.headers
        store.client.close()
        store.client = httpx.Client(transport=httpx.MockTransport(api), base_url="https://api.github.com", headers=headers)
        monkeypatch.setattr(system, "store", store)

    monkeypatch.setenv("EVIDENCE_TOKEN", token)
    monkeypatch.delenv("EVIDENCE_REPO", raising=False)
    with pytest.raises(StorageError):
        build_store()
    assert token not in json.dumps(gitops._env("/tmp"))
    monkeypatch.setattr(logging.getLogger("doctracker"), "propagate", True)
    caplog.set_level(logging.INFO)
    connect()
    runs = [analyze(repository=REPO, commit_id=COMMITS["c2-add-mod-del"]).json() for _ in range(2)]
    assert len(data) == 2 and runs[0]["analysis_id"] != runs[1]["analysis_id"]
    connect()
    for run in runs:
        assert client.get("/system/analysis/" + run["analysis_id"]).json() == run
    assert len(calls) == 2
    with pytest.raises(AlreadySaved):
        system.store.save(runs[0]["analysis_id"], {"replacement": True})

    def fail(*args):
        raise StorageError(token)

    monkeypatch.setattr(system.store, "save", fail)
    failed = analyze(repository=REPO, commit_id=COMMITS["c1-impl-only"])
    assert failed.status_code == 500
    assert token not in failed.text + json.dumps(runs) + caplog.text
    assert "evidence write failed" in caplog.text
    assert all(token not in logging_setup.JsonFormatter().format(record) for record in caplog.records)


@pytest.mark.parametrize("url", [
    "https://user:secret@host/system", "https://[broken", "http://host:wrong/system",
    "https://host/system?", "https://host/system#", "https://host%zz/system",
    "https://host/system/test", "https://host/with space",
])
def test_invalid_target_rejected(url):
    assert client.post("/tester/test/setup", json={"target_url": url}).status_code == 400


def test_model_coverage_and_target_scope(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    assert tester.own_system("https://DOC-TRACKER-TEAM16.onrender.com:443/system/")
    assert tester.own_system("http://[::1]:8012/system")
    assert not tester.own_system(tester.POD_SYSTEM)
    assert not tester.own_system("http://localhost/System")
    monkeypatch.setenv("RENDER", "true")
    assert not tester.own_system("http://localhost/system")
    assert client.post("/tester/test/setup", json={"target_url": "http://localhost/system"}).status_code == 400
    assert client.post("/tester/test/run", json={"session_id": ""}).status_code == 400
    assert tester.model_coverage([])["covered"] == 0
    assert tester.model_coverage(tester.TESTS)["covered"] == 8


def test_setup_error_forwarded_without_runnable_session(monkeypatch):
    failure = {"message": "preparation failed", "source": "system"}

    async def reject(self, url, **kwargs):
        return httpx.Response(500, json=failure)

    monkeypatch.setattr(httpx.AsyncClient, "post", reject)
    response = client.post("/tester/test/setup", json={"target_url": tester.OWN_SYSTEM})
    assert response.status_code == 500 and response.json() == failure
    assert not tester.sessions


def test_lost_run_response_uses_lookup(monkeypatch):
    methods = []

    def step(request):
        methods.append(request.method)
        if request.method == "POST":
            raise httpx.ReadTimeout("lost")
        return httpx.Response(409 if len(methods) == 2 else 200)

    monkeypatch.setattr("scripts.run_suite.time.sleep", lambda seconds: None)
    with httpx.Client(transport=httpx.MockTransport(step)) as runner:
        assert run_once(runner, "https://test.invalid/tester", "session").status_code == 200
    assert methods == ["POST", "GET", "GET"]


def test_reduced_change_limit(monkeypatch):
    config = replace(analysis.load_config(), max_changed_files=1)
    monkeypatch.setattr(analysis, "load_config", lambda: config)
    assert analyze(repository=REPO, commit_id=COMMITS["c1-impl-only"]).json()["status"] == "SUCCESS"
    response = analyze(repository=REPO, commit_id=COMMITS["c2-add-mod-del"])
    assert response.status_code == 200 and response.json()["error"]["code"] == "CHANGE_LIMIT_EXCEEDED"
    assert client.get("/system/analysis/" + response.json()["analysis_id"]).json() == response.json()


def test_pr_summary_identifies_findings_and_gaps(review_case):
    result, _, _ = review_case
    text = summary(result)
    assert result["analysis_id"] in text and result["head_commit"] in text
    assert "2 findings" in text and "unmapped" in text
    assert all(issue["finding_id"] in text for issue in result["issues"])
