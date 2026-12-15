"""Deep Studio: the HTTP API, and who may use it."""

from concurrent.futures import ThreadPoolExecutor

import pytest


def test_page_and_headers(studio):
    response, body = studio.request("GET", "/")
    assert response.status == 200 and b"Deep Studio" in body
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Access-Control-Allow-Origin"] is None
    assert studio.request("GET", "/app.js")[0].status == 200
    assert studio.request("GET", "/../services.py")[0].status == 404


@pytest.mark.parametrize("headers", [
    {"Host": "attacker.example"},  # DNS rebinding
    {"Origin": "https://attacker.example"},
    {"Origin": "null"},
])
def test_other_web_sites_are_refused(studio, headers):
    for method, path in (("GET", "/api/tree"), ("POST", "/api/item/delete")):
        response, _ = studio.request(method, path, {"path": "file_0.txt"}, headers)
        assert response.status == 403
    assert (studio.repo / "file_0.txt").exists()


def test_same_origin_is_accepted(studio):
    response, _ = studio.request("POST", "/api/item/create", {"path": "n.txt", "type": "file"},
                                 {"Origin": f"http://127.0.0.1:{studio.port}"})
    assert response.status == 200 and (studio.repo / "n.txt").exists()


@pytest.mark.parametrize("path", ["../outside.txt", "../repo-other/x", ".deep/config", "a/../.DEEP/hooks/x", "", "/"])
def test_paths_stay_inside_the_working_directory(studio, path):
    (studio.repo.parent / "repo-other").mkdir()
    (studio.repo.parent / "outside.txt").write_text("secret")
    assert studio.get(f"/api/file?path={path}")["success"] is False
    for route in ("/api/file/save", "/api/item/create", "/api/item/delete", "/api/item/rename"):
        assert studio.post(route, path=path, content="x", type="file", new_name="y")["success"] is False
    assert (studio.repo.parent / "outside.txt").read_text() == "secret"
    assert list((studio.repo.parent / "repo-other").iterdir()) == []


def test_edit_stage_commit(studio):
    assert studio.post("/api/file/save", filepath="file_0.txt", content="new\nlines\n")["success"]
    assert studio.get("/api/status")["data"]["modified"] == ["file_0.txt"]
    assert studio.post("/api/stage", filepath="file_0.txt")["success"]
    assert studio.get("/api/status")["data"]["staged"] == ["file_0.txt"]
    assert studio.post("/api/unstage", filepath="file_0.txt")["success"]
    status = studio.get("/api/status")["data"]
    assert (status["staged"], status["modified"]) == ([], ["file_0.txt"])
    assert "+new" in studio.get("/api/diff")["data"]["diff"]
    studio.post("/api/stage", filepath="file_0.txt")
    assert studio.post("/api/commit", message="  ")["success"] is False
    sha = studio.post("/api/commit", message="feat: edit")["data"]["sha"]
    details = studio.get(f"/api/commit/details?sha={sha}")["data"]
    assert details["files"] == [{"path": "file_0.txt", "added": 2, "deleted": 1, "type": "modified"}]
    assert studio.get("/api/graph")["data"]["refs"]["branch:main"] == sha
    assert len(studio.get("/api/graph")["data"]["commits"]) == 4
    assert studio.get("/api/status")["data"]["modified"] == []


def test_saving_keeps_line_endings_and_refuses_binary(studio):
    (studio.repo / "dos.txt").write_bytes(b"a\r\nb\r\n")
    (studio.repo / "data.bin").write_bytes(b"\xff\x00\x01")
    studio.post("/api/file/save", filepath="dos.txt", content="a\nc\n")
    assert (studio.repo / "dos.txt").read_bytes() == b"a\r\nc\r\n"
    assert studio.get("/api/file?path=data.bin")["data"]["isBinary"]
    assert studio.post("/api/file/save", filepath="data.bin", content="x")["success"] is False
    assert (studio.repo / "data.bin").read_bytes() == b"\xff\x00\x01"


def test_checkout_does_not_lose_local_changes(studio):
    assert studio.post("/api/branch/create", name="other")["success"]
    assert studio.post("/api/branch/checkout", name="other")["success"]
    studio.post("/api/commit", message="x", filepath="file_0.txt", content="other\n")
    (studio.repo / "file_0.txt").write_bytes(b"precious\n")
    result = studio.post("/api/branch/checkout", name="main")
    assert result["success"] is False and "file_0.txt" in result["error"]
    assert (studio.repo / "file_0.txt").read_bytes() == b"precious\n"
    assert studio.post("/api/discard", filepath="file_0.txt")["success"]
    assert (studio.repo / "file_0.txt").read_bytes() == b"other\n"
    assert studio.post("/api/branch/checkout", name="main")["success"]
    assert studio.post("/api/merge", branch="other")["success"]
    assert (studio.repo / "file_0.txt").read_bytes() == b"other\n"


def test_discard_all_stash_and_reset(studio):
    (studio.repo / "file_0.txt").write_bytes(b"x\n")
    assert studio.post("/api/stash/push", message="later")["success"]
    assert (studio.repo / "file_0.txt").read_bytes() == b"content 0\n"
    assert studio.post("/api/stash/push")["success"] is False
    assert studio.post("/api/stash/pop")["success"]
    (studio.repo / "untracked.txt").write_bytes(b"u")
    assert studio.post("/api/discard_all")["success"]
    assert not (studio.repo / "untracked.txt").exists()
    assert (studio.repo / "file_0.txt").read_bytes() == b"content 0\n"
    first = studio.get("/api/graph")["data"]["commits"][-1]["sha"]
    assert studio.post("/api/reset", sha=first, hard=True)["success"]
    assert not (studio.repo / "file_2.txt").exists()


def test_pull_request_rules_apply(studio):
    studio.post("/api/branch/create", name="topic")
    studio.post("/api/branch/checkout", name="topic")
    studio.post("/api/commit", message="work", filepath="topic.txt", content="t\n")
    studio.post("/api/branch/checkout", name="main")
    assert studio.post("/api/pr/create", head="topic", base="nope")["success"] is False
    pr = studio.post("/api/pr/create", head="topic", base="main", title="<b>T</b>")["data"]["id"]
    result = studio.post("/api/pr/merge", pr_id=pr)
    assert result["success"] is False and "Approvals: 0/1" in result["error"]
    assert studio.post("/api/pr/review", pr_id=pr, state="APPROVED")["success"]
    assert studio.get("/api/prs/local")["data"]["prs"][0]["isApproved"]
    assert studio.post("/api/pr/merge", pr_id=pr)["success"]
    assert (studio.repo / "topic.txt").exists()


def test_issues(studio):
    issue = studio.post("/api/issue/create", title="Bug", type="bug")["data"]["id"]
    assert studio.post("/api/issue/manage", issue_id=issue, action="close")["success"]
    assert studio.get("/api/issues/local")["data"]["issues"][0]["state"] == "CLOSED"
    assert studio.post("/api/issue/manage", issue_id=issue, action="explode")["success"] is False


def test_bad_requests(studio):
    assert studio.request("POST", "/api/commit", headers={"Content-Length": "99999999999"})[0].status == 413
    assert studio.request("GET", "/api/nothing")[0].status == 404
    assert studio.get("/api/commit/details?sha=zzz")["success"] is False
    assert studio.post("/api/language/analyze", code="def (", language="python")["data"]["diagnostics"]


def test_parallel_requests(studio):
    paths = ["/api/graph", "/api/tree", "/api/status", "/api/diff"] * 10
    with ThreadPoolExecutor(10) as pool:
        assert all(result["success"] for result in pool.map(studio.get, paths))
