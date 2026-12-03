"""Rutgers Major Planner: one local website for three tools.

* ``/outcomes`` career outcomes by major (from Major-To-Outcomes)
* ``/whatif``   your Degree Navigator audit across majors and minors (from Rutgers-What-If-Major)
* ``/plan``     a semester-by-semester graduation plan (from Rutgers-Grad-Path-Planner)

The tools share one course record (``personal/data/``), one program list and the
bundled Schedule of Classes pack. Start it with ``python run.py`` or
``python -m rutgers_planner``.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, url_for

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
# The public copies of this site: GitHub Pages (see rutgers_planner/pages) and the hosted server on
# Render. `python run.py --pages` lets those websites talk to this local server, so the What-If login
# and scraper work from them ("My computer" at the top of the What-if and planner pages).
PAGES_ORIGINS = tuple(o.strip() for o in os.environ.get(
    "RMP_PAGES_ORIGIN", "https://rahulk462.github.io,https://rutgers-major-planner-merged.onrender.com").split(",")
    if o.strip())
PAGES_ORIGIN = PAGES_ORIGINS[0]
# Where the hosted server finds Pyodide (python -m rutgers_planner.pages.fetch_pyodide DIR at build time).
PYODIDE_DIR = os.environ.get("RMP_PYODIDE_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), ".cache", "pyodide"))


def hosted_from_env() -> bool:
    """Hosted mode: RMP_HOSTED=1, or running on Render (which sets RENDER=true). RMP_HOSTED=0 turns it off."""
    v = os.environ.get("RMP_HOSTED", "").strip().lower()
    if v in ("0", "false", "no", "off"):
        return False
    return v in ("1", "true", "yes", "on") or bool(os.environ.get("RENDER"))


def allowed_hosts() -> set[str]:
    extra = {h.strip() for h in os.environ.get("RMP_ALLOWED_HOSTS", "").split(",") if h.strip()}
    return LOCAL_HOSTS | extra


def nav_items() -> list[tuple]:
    return [
        ("outcomes", "Career outcomes", url_for("outcomes.home"), "1"),
        ("whatif", "What-if majors", url_for("whatif.page"), "2"),
        ("planner", "Graduation plan", url_for("planner.page"), "3"),
    ]


def record_status() -> dict:
    """What the What-If tool has saved, for the home page."""
    from rutgers_whatif import config

    out = {"courses": 0, "manual": 0, "source": None, "when": None}
    if config.AUDIT_JSON.exists():
        try:
            a = json.loads(config.AUDIT_JSON.read_text())
            out["courses"] = len(a.get("courses", []))
            out["source"] = a.get("source")
            if a.get("fetched_at"):
                out["when"] = datetime.fromisoformat(str(a["fetched_at"]).replace("Z", "+00:00")).strftime("%b %d, %Y")
        except (ValueError, OSError):
            pass
    if config.MANUAL_FILE.exists():
        try:
            out["manual"] = len(json.loads(config.MANUAL_FILE.read_text()))
            out["courses"] += out["manual"]
        except (ValueError, OSError):
            pass
    return out


def site_data() -> dict:
    """Shared data handed to the tool pages as ``window.RMP``: programs and their links."""
    from .outcomes import load
    from .programs import registry

    progs = registry(load()[2])
    return {
        "programs": {p["id"]: p for p in progs},
        "links": {"home": url_for("home"), "whatif": url_for("whatif.page"), "plan": url_for("planner.page"),
                  "outcomes": url_for("outcomes.home"),
                  "major": url_for("outcomes.major", cip4="CIP").replace("CIP", "")},
    }


def py_app_zip() -> bytes:
    """The Python the browser runs (same zip as the Pages build), built once per server."""
    from flask import current_app
    if "RMP_PY_APP" not in current_app.config:
        from .pages.__main__ import app_zip
        current_app.config["RMP_PY_APP"] = app_zip()
    return current_app.config["RMP_PY_APP"]


def asset_version() -> str | None:
    """Hosted only: cache-buster for backend.js / pyworker.js / py-app.zip, so a new deploy isn't hidden by the cache."""
    import hashlib

    from flask import current_app
    if not current_app.config.get("HOSTED"):
        return None
    if "RMP_ASSET_V" not in current_app.config:
        h = hashlib.sha256(py_app_zip())
        for f in ("backend.js", "pyworker.js", "home.js"):
            h.update((Path(current_app.static_folder) / f).read_bytes())
        current_app.config["RMP_ASSET_V"] = h.hexdigest()[:10]
    return current_app.config["RMP_ASSET_V"]


def normalize_origin(origin: str) -> str:
    u = urlparse(origin.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"not an origin: {origin!r} (expected e.g. https://you.github.io)")
    return f"{u.scheme}://{u.netloc}".lower()


def create_app(plan_config: str | None = None, plan_time_limit: float = 30.0,
               allow_origins: tuple[str, ...] | list[str] = (), hosted: bool | None = None) -> Flask:
    """``allow_origins``: other websites (by exact origin) allowed to call this server's APIs.

    Off by default. ``python run.py --pages`` adds the public copies of the site.

    ``hosted`` (default: from the environment, see :func:`hosted_from_env`): a public server such as
    Render. It answers any host name, but keeps no one's classes: the What-if and planner pages run
    their Python in each visitor's browser (Pyodide) and keep the record in that browser, exactly
    like the GitHub Pages copy. The server's own What-If and planner APIs, and with them the
    Degree Navigator login and browser windows, are switched off.
    """
    from . import outcomes, tools
    from .programs import registry

    app = Flask(__name__)
    app.config["ALLOW_ORIGINS"] = {normalize_origin(o) for o in allow_origins}
    app.config["STATIC_SITE"] = False       # True only while rutgers_planner.pages builds the Pages copy
    app.config["PLAN_CONFIG"] = plan_config
    app.config["PLAN_TIME_LIMIT"] = plan_time_limit
    app.config["HOSTED"] = hosted_from_env() if hosted is None else bool(hosted)
    app.json.sort_keys = False
    app.register_blueprint(outcomes.bp)
    app.register_blueprint(tools.whatif_bp)
    app.register_blueprint(tools.planner_bp)
    for name, fn in (("money", outcomes.money), ("pct", outcomes.pct), ("num", outcomes.num)):
        app.add_template_filter(fn, name)

    @app.before_request
    def local_only():
        if app.config["HOSTED"]:
            # Public server: nothing personal lives here, so any host name is fine. The server-side
            # What-If / planner APIs (Degree Navigator login, browser windows, a shared personal/
            # record) stay off; the pages answer those calls in the visitor's browser instead.
            if request.path.startswith(("/whatif/api/", "/plan/api/")):
                return jsonify({"error": "On the hosted site this runs in your browser. Reload the page."}), 404
            return None
        # The What-If tool holds your Degree Navigator session and can open browser windows,
        # so only answer requests addressed to this computer, and refuse cross-site requests.
        hosts = allowed_hosts()
        h = request.host or ""
        host = h[1:].split("]")[0] if h.startswith("[") else h.rsplit(":", 1)[0]
        if host not in hosts:
            return jsonify({"error": "forbidden host"}), 403
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).hostname not in hosts:
            if not cors_origin():
                return jsonify({"error": "forbidden origin"}), 403
            if request.method == "OPTIONS":            # CORS preflight from the Pages copy
                return "", 204
        return None

    def cors_origin() -> str | None:
        """The request's Origin if it is one you allowed (--pages / --allow-origin) and it calls an API."""
        origin = request.headers.get("Origin")
        if not origin or not app.config["ALLOW_ORIGINS"]:
            return None
        if not request.path.startswith(("/whatif/api/", "/plan/api/", "/api/")):
            return None
        try:
            return origin if normalize_origin(origin) in app.config["ALLOW_ORIGINS"] else None
        except ValueError:
            return None

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        origin = cors_origin()
        if origin:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
            if request.method == "OPTIONS":
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
                # Chrome asks before a public website may reach a server on your own computer.
                resp.headers["Access-Control-Allow-Private-Network"] = "true"
                resp.headers["Access-Control-Max-Age"] = "600"
        if request.path.startswith(("/whatif/api", "/plan/api")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def inject_nav():
        return {"nav_items": nav_items(), "active": getattr(request, "blueprint", None) or "home",
                "static_site": app.config["STATIC_SITE"],
                # Tool APIs answered in the browser (Pyodide): the Pages copy and the hosted server.
                "browser_backend": app.config["STATIC_SITE"] or app.config["HOSTED"],
                "asset_v": asset_version()}

    if app.config["HOSTED"]:
        @app.route("/static/py-app.zip")
        def py_app():
            resp = app.response_class(py_app_zip(), mimetype="application/zip")
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if request.args.get("v") else "no-cache"
            return resp

        @app.route("/pyodide/<path:name>")
        def pyodide(name: str):
            from .pages.fetch_pyodide import VERSION
            if Path(PYODIDE_DIR, name).is_file():
                resp = send_from_directory(PYODIDE_DIR, name, max_age=86400)
                return resp
            if "/" in name or name.startswith("."):
                abort(404)
            # Not downloaded at build time: use the same Pyodide release from its official CDN.
            return redirect(f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/{name}", 302)

    @app.route("/static/rmp-extension.zip")
    def extension_download():
        from .pages.__main__ import extension_zip
        resp = app.response_class(extension_zip(), mimetype="application/zip")
        resp.headers["Content-Disposition"] = 'attachment; filename="rutgers-major-planner-extension.zip"'
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/")
    def home():
        from gradplan.selection import HAVE_ORTOOLS
        majors, _, index = outcomes.load()
        # Hosted: the server has no record; the page reads the visitor's own from their browser.
        record = {"courses": 0, "manual": 0, "source": None, "when": None} if app.config["HOSTED"] else record_status()
        return render_template("home.html", programs=registry(index), record=record,
                               n_majors=len(majors), cpsat=HAVE_ORTOOLS)

    @app.route("/api/programs")
    def api_programs():
        return jsonify(registry(outcomes.load()[2]))

    @app.route("/favicon.ico")
    def favicon():
        return "", 204

    return app
