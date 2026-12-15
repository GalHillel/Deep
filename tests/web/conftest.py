"""A running Deep Studio for a repository with three commits."""

import http.client
import json
import threading

import pytest

from deep.cli.main import main
from deep.web.dashboard import create_server


class Studio:
    def __init__(self, repo, server):
        self.repo, self.port = repo, server.server_address[1]

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = None if body is None else json.dumps(body)
        connection.request(method, path, payload, headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def get(self, path):
        return json.loads(self.request("GET", path)[1])

    def post(self, route, **body):
        return json.loads(self.request("POST", route, body)[1])


@pytest.fixture
def studio(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    main(["init"])
    for i in range(3):
        (repo / f"file_{i}.txt").write_bytes(b"content %d\n" % i)
        main(["add", "."])
        main(["commit", "-m", f"commit {i}"])
    with create_server(repo, port=0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield Studio(repo, server)
        server.shutdown()
