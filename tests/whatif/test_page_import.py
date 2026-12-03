"""Degree Navigator pages captured in the student's own browser (extension, bookmarklet, saved page)."""
import json
from pathlib import Path

import pytest

from rutgers_whatif import config, page_import, storage, web

FIX = Path(__file__).parent / "fixtures"
AUDIT = (FIX / "dn_audit_synthetic.html").read_text()
HISTORY = """<html><head><title>My Courses</title><script>var token='secret'</script></head><body>
<form><input type="hidden" name="__VIEWSTATE" value="abc123"></form>
<h2>Course History</h2>
<table><tr><th>Course</th><th>Title</th><th>Credits</th><th>Grade</th><th>Term</th></tr>
<tr><td>01:198:112</td><td>DATA STRUCTURES</td><td>4.0</td><td>B</td><td>Spring 2025</td></tr>
<tr><td>01:640:152</td><td>CALCULUS II</td><td>4.0</td><td>A</td><td>Spring 2025</td></tr>
</table></body></html>"""


@pytest.fixture(autouse=True)
def record(tmp_path, monkeypatch):
    d = tmp_path / "data"
    for name, path in {"DATA_DIR": d, "SOC_DIR": d / "soc", "RAW_DIR": d / "raw", "AUDIT_JSON": d / "audit.json",
                       "DB_FILE": d / "whatif.sqlite", "PAGES_FILE": d / "dn_pages.json",
                       "AUTH_FILE": tmp_path / "auth.json", "MANUAL_FILE": d / "manual_courses.json"}.items():
        monkeypatch.setattr(config, name, path)
    config.ensure_dirs()


def page(html, url="https://dn.rutgers.edu/DN/Audit/DegreeAudit.aspx?pageid=audit", title="Degree Audit"):
    return {"url": url, "title": title, "html": html}


def codes():
    return sorted(c.code for c in storage.load_courses())


def test_import_saves_courses_and_requirements():
    r = page_import.import_pages([page(AUDIT)])
    assert r["saved"] and len(r["courses"]) == 3 and r["requirements"] == 2
    audit = json.loads(config.AUDIT_JSON.read_text())
    assert audit["source"] == "degree_navigator"
    assert codes() == ["01:198:111", "01:198:206", "01:640:151"]


def test_pages_add_up_and_resending_a_page_replaces_it():
    page_import.import_pages([page(AUDIT)])
    page_import.import_pages([page(HISTORY, url="https://dn.rutgers.edu/DN/Courses.aspx", title="My Courses")])
    assert codes() == ["01:198:111", "01:198:112", "01:198:206", "01:640:151", "01:640:152"]
    # Same address again (grade posted): one copy kept, not two.
    page_import.import_pages([page(AUDIT.replace("<td></td><td>Fall 2026", "<td>A</td><td>Fall 2026"))])
    assert len(page_import.status()["pages"]) == 2
    assert next(c for c in storage.load_courses() if c.code == "01:198:206").grade == "A"
    # Start fresh: only the new page counts.
    page_import.import_pages([page(HISTORY, url="https://dn.rutgers.edu/DN/Courses.aspx")], replace=True)
    assert codes() == ["01:198:112", "01:640:152"]


def test_scripts_and_hidden_fields_are_not_kept():
    page_import.import_pages([page(HISTORY)])
    saved = (config.RAW_DIR / "browser").glob("*.html")
    text = "".join(f.read_text() for f in saved)
    assert "01:198:112" in text and "secret" not in text and "__VIEWSTATE" not in text


def test_a_page_without_classes_changes_nothing():
    page_import.import_pages([page(AUDIT)])
    with pytest.raises(ValueError, match="No classes"):
        page_import.import_pages([page("<html><body><h1>Rutgers login</h1></body></html>", url="https://cas.rutgers.edu/login")])
    assert len(codes()) == 3 and len(page_import.status()["pages"]) == 1


def test_classes_you_added_survive_import_and_start_over():
    storage.add_manual("01:640:135", term="AP")
    page_import.import_pages([page(AUDIT)])
    assert "01:640:135" in codes()
    page_import.clear(record=True)
    assert codes() == ["01:640:135"] and page_import.status()["pages"] == []


def test_dry_run_saves_nothing():
    r = page_import.import_pages([page(AUDIT)], dry_run=True)
    assert not r["saved"] and len(r["courses"]) == 3
    assert not config.AUDIT_JSON.exists()


def test_bad_requests():
    for bad in (None, [], [{"url": "x"}], [{"html": "  "}], "nope"):
        with pytest.raises(ValueError):
            page_import.import_pages(bad)


def test_api_routes():
    status, body = web.handle_post("/api/dn-import", {"pages": [page(AUDIT)]})
    assert status == 200 and len(body["courses"]) == 3
    status, body = web.handle_get("/api/dn-import")
    assert status == 200 and body["pages"][0]["title"] == "Degree Audit"
    status, body = web.handle_post("/api/dn-import", {"pages": []})
    assert status == 400
    status, body = web.handle_post("/api/dn-import/clear", {})
    assert status == 200 and body["cleared"] == 1 and not config.AUDIT_JSON.exists()
