from types import SimpleNamespace

from doctracker.tester.app import model_coverage, own_system, valid_code_coverage


def test_model_nodes_count_once_and_exclude_unimplemented_review():
    cases = [SimpleNamespace(components=["C1", "C2", "C7"]), SimpleNamespace(components=["C1"])]
    result = model_coverage(cases)
    assert (result["covered"], result["total"]) == (2, 6)
    assert model_coverage([])["covered"] == 0
    assert "lifecycle" in result["basis"]


def test_model_only_for_own_normalized_url(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    assert own_system("https://DOC-TRACKER-TEAM16.onrender.com:443/system/")
    assert own_system("http://[::1]:8000/system")
    assert not own_system("https://peer.example/system")
    assert not own_system("https://doc-tracker-team16.onrender.com/System")
    monkeypatch.setenv("RENDER", "true")
    assert not own_system("http://localhost:8000/system")


def test_code_coverage_rejects_booleans():
    assert not valid_code_coverage({"covered": True, "total": 2, "basis": "invalid"})
    assert not valid_code_coverage({"covered": 1, "total": True, "basis": "invalid"})
    assert valid_code_coverage({"covered": None, "total": None, "basis": "unavailable"})
