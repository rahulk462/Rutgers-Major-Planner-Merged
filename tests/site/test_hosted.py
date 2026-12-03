"""Hosted mode (Render): public host names, nothing personal on the server, tools run in the browser."""
import pytest

from rutgers_planner import create_app, hosted_from_env

HOST = "rutgers-major-planner-merged.onrender.com"


@pytest.fixture()
def client():
    app = create_app(hosted=True)
    app.testing = True
    return app.test_client()


def get(c, url, **kw):
    return c.get(url, base_url=f"https://{HOST}", **kw)


def test_hosted_turns_on_from_render_env(monkeypatch):
    monkeypatch.delenv("RMP_HOSTED", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    assert not hosted_from_env()
    monkeypatch.setenv("RENDER", "true")
    assert hosted_from_env()
    monkeypatch.setenv("RMP_HOSTED", "0")
    assert not hosted_from_env()
    monkeypatch.delenv("RENDER")
    monkeypatch.setenv("RMP_HOSTED", "1")
    assert hosted_from_env()


def test_local_server_still_refuses_public_hosts():
    c = create_app(hosted=False).test_client()
    assert get(c, "/").status_code == 403


@pytest.mark.parametrize("url", ["/", "/outcomes/", "/outcomes/compare?c=11.01", "/outcomes/major/11.01",
                                 "/outcomes/sources", "/whatif/", "/plan/", "/api/programs"])
def test_every_page_answers_on_the_public_host(client, url):
    assert get(client, url).status_code == 200, url


def test_server_tool_apis_are_off(client):
    # Login, scraping and the shared personal/ record never run on the server.
    for url in ("/whatif/api/status", "/whatif/api/courses", "/plan/api/setup"):
        assert get(client, url).status_code == 404
    r = client.post("/whatif/api/run/login", json={}, base_url=f"https://{HOST}")
    assert r.status_code == 404
    r = client.post("/whatif/api/courses/add", json={"code": "01:198:111"}, base_url=f"https://{HOST}")
    assert r.status_code == 404


def test_pages_use_the_in_browser_backend(client):
    for url in ("/", "/whatif/", "/plan/"):
        html = get(client, url).data.decode()
        assert "static/backend.js?v=" in html, url
        assert "runs in your browser" in html
    assert 'data-static="true"' in get(client, "/").data.decode()


def test_serves_the_python_for_the_browser(client):
    r = get(client, "/static/py-app.zip")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    import io
    import zipfile
    names = zipfile.ZipFile(io.BytesIO(r.data)).namelist()
    assert "browser_api.py" in names and not any(n.startswith("personal/") for n in names)
    assert get(client, "/static/site.css").status_code == 200


def test_pyodide_falls_back_to_cdn(client, monkeypatch, tmp_path):
    import rutgers_planner
    monkeypatch.setattr(rutgers_planner, "PYODIDE_DIR", str(tmp_path))
    r = get(client, "/pyodide/pyodide.js")
    assert r.status_code == 302 and r.headers["Location"].startswith("https://cdn.jsdelivr.net/pyodide/v")
    (tmp_path / "pyodide.js").write_text("// local")
    assert get(client, "/pyodide/pyodide.js").data == b"// local"
    assert get(client, "/pyodide/../pyproject.toml").status_code in (302, 404)


def test_home_offers_degree_navigator_import(client):
    html = get(client, "/").data.decode()
    assert 'id="dn-import"' in html and "https://dn.rutgers.edu/" in html
    assert "/static/rmp-extension.zip" in html and 'id="bookmarklet"' in html and 'id="dn-file"' in html


def test_extension_download():
    import io
    import json
    import zipfile

    c = create_app(hosted=True).test_client()
    r = get(c, "/static/rmp-extension.zip")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.data))
    names = {n.split("/", 1)[1] for n in z.namelist()}
    assert {"manifest.json", "popup.html", "popup.js", "planner.js", "icon128.png"} <= names
    manifest = json.loads(z.read("rutgers-major-planner-extension/manifest.json"))
    assert manifest["manifest_version"] == 3
    assert set(manifest["permissions"]) == {"activeTab", "scripting", "storage"}
    assert "host_permissions" not in manifest
    assert any(HOST in m for m in manifest["content_scripts"][0]["matches"])
