from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.web import mount_web


def _dist(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("nope")
    return tmp_path


def test_not_mounted_without_build(tmp_path: Path) -> None:
    app = FastAPI()
    assert mount_web(app, tmp_path) is False
    assert TestClient(app).get("/ui/").status_code == 404


def test_serves_assets_and_falls_back_to_index(tmp_path: Path) -> None:
    app = FastAPI()
    assert mount_web(app, _dist(tmp_path))
    client = TestClient(app)
    home = client.get("/", follow_redirects=False)
    assert (home.status_code, home.headers["location"]) == (307, "/ui/")
    asset = client.get("/ui/assets/app.js")
    assert asset.text == "console.log(1)"
    assert "immutable" in asset.headers["cache-control"]
    for path in ("/ui/", "/ui/agent/runs/123", "/ui/%2e%2e/secret.txt"):
        response = client.get(path)
        assert response.text == "<html>app</html>", path
        assert response.headers["cache-control"] == "no-cache"
    assert "nope" not in client.get("/ui/../secret.txt").text
