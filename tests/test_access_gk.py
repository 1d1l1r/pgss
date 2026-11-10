import copy
import hashlib
import io
import json
from contextlib import ExitStack
from unittest.mock import patch

import pytest
import xlsxwriter
from fastapi.testclient import TestClient
from test_docx_import import docx

from pgss.web.app import create_app
from pgss.web.config import Settings


@pytest.fixture
def clients():
    settings = Settings(
        database_url="sqlite:///:memory:",
        secret="access-tests-secret-longer-than-32-characters",
        origin="http://testserver",
        secure_cookie=False,
        bootstrap_admins="admin@nnc.kz",
    )
    app = create_app(settings, create_schema=True)
    with patch("pgss.web.auth.send_mail") as mail, ExitStack() as stack:
        admin = stack.enter_context(TestClient(app))
        viewer = stack.enter_context(TestClient(app))
        origin = {"origin": settings.origin}

        def login(client, username):
            sent = client.post("/api/auth/request", json={"username": username}, headers=origin)
            assert sent.status_code == 200, sent.text
            code = mail.call_args.args[2]
            response = client.post(
                "/api/auth/verify", json={"username": username, "code": code}, headers=origin
            )
            assert response.status_code == 200, response.text
            return response.json(), {**origin, "X-CSRF-Token": response.json()["csrf"]}

        admin_me, admin_headers = login(admin, "admin")
        viewer_me, viewer_headers = login(viewer, "viewer")
        yield admin, viewer, admin_headers, viewer_headers, admin_me, viewer_me


def user_edit(**overrides):
    return {
        "display_name": "Тестовый пользователь",
        "is_active": True,
        "is_admin": False,
        "sections": {"spectra": "read", "chartmap": "read", "roseplot": "read"},
        "revision": 0,
        **overrides,
    }


def workbook(kind="chartmap"):
    output = io.BytesIO()
    with xlsxwriter.Workbook(output, {"in_memory": True}) as book:
        sheet = book.add_worksheet("Data")
        sheet.write_row(0, 0, ["Имя_файла", "CPS_Cs_662", "MDA_Cs_662"])
        sheet.write_row(1, 0, ["0 см" if kind == "chartmap" else "G_0 гр", 0, 99])
        sheet.write_row(2, 0, ["5 см" if kind == "chartmap" else "G_90 гр", -2.5, 99])
    return output.getvalue()


def create_import(client, headers, kind="chartmap", broken=True):
    content = workbook(kind)
    metadata = {
        "title": "Измерения ГК",
        "site_name": "Объект А",
        "measurement_date": "2026-01-02",
        "comment": "Проверенный паспорт",
    }
    files = [("files", ("original.xlsx", content))]
    if kind == "chartmap":
        metadata["overrides"] = [{"site": "Ручной объект", "well": "12B"}]
    if broken:
        files.append(("files", ("broken.xlsx", b"corrupted Excel")))
        if kind == "chartmap":
            metadata["overrides"].append({})
    response = client.post(
        f"/api/gk/{kind}/imports",
        data={"metadata": json.dumps(metadata)},
        files=files,
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json(), content


def test_default_readonly_and_independent_sections_apply_to_active_session(clients):
    admin, viewer, ah, vh, _, me = clients
    assert all(value["view"] and not value["manage"] for value in me["capabilities"].values())
    assert viewer.get("/api/admin/users").status_code == 403
    endpoint = "/api/admin/users/" + me["id"]
    body = user_edit(sections={"spectra": "none", "chartmap": "manage", "roseplot": "read"})
    assert (
        admin.put(endpoint, json=body, headers={"origin": "http://testserver"}).status_code == 403
    )
    saved = admin.put(endpoint, json=body, headers=ah)
    assert saved.status_code == 200, saved.text
    assert viewer.get("/api/auth/me").json()["capabilities"]["chartmap"]["manage"]
    assert viewer.get("/api/history").status_code == 403
    assert viewer.get("/api/analysis/batches").status_code == 403
    assert viewer.get("/api/chartmap/projects").status_code == 200
    assert viewer.get("/api/roseplot/projects").status_code == 200
    project = {
        "title": "View",
        "rows": [
            {
                "site": "S",
                "well": "1",
                "depth": 0,
                "source": "Manual",
                "line": 1,
                "values": {"CPS": 1},
            }
        ],
    }
    assert viewer.post("/api/chartmap/projects", json=project, headers=vh).status_code == 200
    assert (
        viewer.post("/api/gk/roseplot/imports", data={"metadata": "{}"}, headers=vh).status_code
        == 403
    )
    scale = {
        "name": "GK scale",
        "mode": "gradient",
        "levels": [{"value": 0, "color": "#000000"}, {"value": 10, "color": "#ffffff"}],
        "revision": 0,
    }
    assert viewer.post("/api/chartmap/scales", json=scale, headers=vh).status_code == 200
    assert viewer.get("/api/settings/map-legends").status_code == 200
    assert (
        viewer.post(
            "/api/settings/map-legends", json={**scale, "layer": "total"}, headers=vh
        ).status_code
        == 403
    )
    assert admin.put(endpoint, json=body, headers=ah).status_code == 409
    changes = admin.get("/api/admin/access-history").json()
    assert changes["total"] == 1
    assert changes["items"][0]["before"]["sections"]["chartmap"] == "read"
    assert changes["items"][0]["after"]["sections"]["chartmap"] == "manage"
    body["revision"] = 1
    body["is_active"] = False
    assert admin.put(endpoint, json=body, headers=ah).status_code == 200
    assert viewer.get("/api/auth/me").status_code == 401
    body.update(revision=2, is_active=True)
    assert admin.put(endpoint, json=body, headers=ah).status_code == 200
    assert viewer.get("/api/auth/me").status_code == 401, (
        "old sessions stay revoked after reactivation"
    )


def test_admin_creation_last_admin_protection_and_revocation(clients):
    admin, _, ah, _, me, _ = clients
    endpoint = "/api/admin/users/" + me["id"]
    assert admin.put(endpoint, json=user_edit(), headers=ah).status_code == 422
    assert (
        admin.put(endpoint, json=user_edit(is_active=False, is_admin=True), headers=ah).status_code
        == 422
    )
    assert admin.get("/api/auth/me").json()["is_admin"]
    new = {**user_edit(), "username": "future.user@nnc.kz"}
    created = admin.post("/api/admin/users", json=new, headers=ah)
    assert created.status_code == 200, created.text
    assert created.json()["last_login_at"] is None
    assert admin.post("/api/admin/users", json=new, headers=ah).status_code == 409
    assert (
        admin.post(
            "/api/admin/users", json={**new, "username": "user@gmail.com"}, headers=ah
        ).status_code
        == 422
    )
    assert (
        admin.post(
            "/api/admin/users",
            json={**new, "username": "second.admin", "is_admin": True},
            headers=ah,
        ).status_code
        == 200
    )
    assert admin.put(endpoint, json=user_edit(), headers=ah).status_code == 200
    assert not admin.get("/api/auth/me").json()["is_admin"]
    assert admin.get("/api/admin/users").status_code == 403


@pytest.mark.parametrize("kind", ["chartmap", "roseplot"])
def test_raw_bytes_sha_parsed_rows_failed_files_and_readonly_download(clients, kind):
    admin, viewer, ah, vh, _, _ = clients
    data, original = create_import(admin, ah, kind)
    assert len(data["document"]["rows"]) == 2
    assert data["document"]["rows"][0]["values"] == {"CPS_Cs_662": 0}
    assert data["document"]["rows"][1]["values"]["CPS_Cs_662"] == -2.5
    if kind == "chartmap":
        assert data["document"]["rows"][0]["well"] == "12B"
        assert data["document"]["rows"][0]["site"] == "Ручной объект"
    assert data["files"][1]["excluded"] and data["files"][1]["error_count"] == 1
    assert data["files"][0]["sha256"] == hashlib.sha256(original).hexdigest()
    url = f"/api/gk/{kind}/imports/{data['id']}"
    assert viewer.get(url).json()["document"]["rows"] == data["document"]["rows"]
    for file, expected in zip(data["files"], [original, b"corrupted Excel"], strict=True):
        downloaded = viewer.get(f"{url}/files/{file['id']}")
        assert downloaded.status_code == 200
        assert downloaded.content == expected
        assert downloaded.headers["x-content-sha256"] == hashlib.sha256(expected).hexdigest()
        assert "attachment" in downloaded.headers["content-disposition"]
    other = "roseplot" if kind == "chartmap" else "chartmap"
    assert viewer.get(f"/api/gk/{other}/imports/{data['id']}").status_code == 404
    assert (
        viewer.get(
            f"/api/gk/{other}/imports/{data['id']}/files/{data['files'][0]['id']}"
        ).status_code
        == 404
    )
    assert (
        viewer.post(f"/api/gk/{kind}/imports", data={"metadata": "{}"}, headers=vh).status_code
        == 403
    )
    assert admin.put(url, json={"rows": []}, headers=ah).status_code == 405
    assert (
        admin.get(f"/api/gk/{kind}/imports?year=2026&site=Объект%20А").json()["items"][0][
            "row_count"
        ]
        == 2
    )
    assert admin.get(f"/api/gk/{kind}/imports?year=2025").json()["total"] == 0
    assert admin.get(f"/api/gk/{kind}/import-options").json() == {
        "years": [2026],
        "sites": ["Объект А"],
    }
    project = {
        "title": "Представление",
        "rows": data["document"]["rows"],
        "source_import_id": data["id"],
    }
    saved = admin.post(f"/api/{kind}/projects", json=project, headers=ah)
    assert saved.status_code == 200, saved.text
    assert saved.json()["document"]["source_import_id"] == data["id"]
    modified = copy.deepcopy(project)
    modified["rows"][0]["values"]["CPS_Cs_662"] = 999
    assert admin.post(f"/api/{kind}/projects", json=modified, headers=ah).status_code == 422
    assert admin.get(url).json()["document"]["rows"][0]["values"]["CPS_Cs_662"] == 0


def test_mixed_docx_excel_import_preview_overrides_and_originals(clients):
    admin, viewer, ah, _, _, _ = clients
    am = docx([["1003_1_0", "56.82"], ["1003_1_10", "118.9"]])
    cs = docx([["1003_1_0", "8.01"], ["1003_1_10", "2.94"]])
    preview = viewer.post(
        "/api/chartmap/files",
        files={"file": ("wrong_name_Am.docx", am)},
        headers={
            "origin": "http://testserver",
            "X-CSRF-Token": viewer.get("/api/auth/me").json()["csrf"],
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["file_metadata"] == {"site": "1003", "well": "1", "metric": "CPS_Am"}
    metadata = {
        "title": "DOCX and Excel",
        "site_name": "Site",
        "overrides": [
            {"site": "Site", "well": "1", "metric": "CPS_Am_60"},
            {"site": "Site", "well": "1"},
            {"site": "Site", "well": "2"},
            {},
        ],
    }
    originals = [
        ("original_Am.docx", am),
        ("original_Cs.docx", cs),
        ("S_2.xlsx", workbook()),
        ("broken.docx", b"corrupt DOCX"),
    ]
    response = admin.post(
        "/api/gk/chartmap/imports",
        data={"metadata": json.dumps(metadata)},
        files=[("files", item) for item in originals],
        headers=ah,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["document"]["rows"]) == 6
    assert data["document"]["rows"][0]["values"] == {"CPS_Am_60": 56.82}
    assert data["document"]["rows"][2]["values"] == {"CPS_Cs": 8.01}
    assert data["files"][-1]["excluded"]
    assert data["files"][0]["overrides"]["metric"] == "CPS_Am_60"
    for file, (_, content) in zip(data["files"], originals, strict=True):
        assert file["sha256"] == hashlib.sha256(content).hexdigest()
        assert (
            viewer.get(f"/api/gk/chartmap/imports/{data['id']}/files/{file['id']}").content
            == content
        )
    saved = admin.post(
        "/api/chartmap/projects",
        json={"title": "Mixed", "rows": data["document"]["rows"], "source_import_id": data["id"]},
        headers=ah,
    )
    assert saved.status_code == 200, saved.text
    before = admin.get("/api/gk/chartmap/imports").json()["total"]
    metadata["overrides"] = [{"metric": " "}]
    invalid = admin.post(
        "/api/gk/chartmap/imports",
        data={"metadata": json.dumps(metadata)},
        files={"files": ("test_Am.docx", am)},
        headers=ah,
    )
    assert invalid.status_code == 422
    assert admin.get("/api/gk/chartmap/imports").json()["total"] == before


def test_manual_input_rollback_and_all_corrupt_import(clients):
    admin, _, ah, _, _, _ = clients
    manual = {
        "title": "Manual",
        "site_name": "Site",
        "manual_input": {"text": "S_1_0 0\nS_1_5 -2,5"},
    }
    response = admin.post(
        "/api/gk/chartmap/imports", data={"metadata": json.dumps(manual)}, headers=ah
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["files"][0]["filename"] == "Вставка.txt"
    assert len(data["document"]["rows"]) == 2
    assert (
        admin.get(f"/api/gk/chartmap/imports/{data['id']}/files/{data['files'][0]['id']}").content
        == manual["manual_input"]["text"].encode()
    )
    before = admin.get("/api/gk/chartmap/imports").json()["total"]
    invalid = {"title": "Invalid", "site_name": "Site", "overrides": [{"well": " "}]}
    assert (
        admin.post(
            "/api/gk/chartmap/imports",
            data={"metadata": json.dumps(invalid)},
            files={"files": ("test.xlsx", workbook())},
            headers=ah,
        ).status_code
        == 422
    )
    assert admin.get("/api/gk/chartmap/imports").json()["total"] == before
    with patch("pgss.web.gk_imports.MAX_FILE_BYTES", 8):
        assert (
            admin.post(
                "/api/gk/chartmap/imports",
                data={"metadata": json.dumps({"title": "Huge", "site_name": "Site"})},
                files={"files": ("big.xlsx", b"x" * 9)},
                headers=ah,
            ).status_code
            == 413
        )
    assert admin.get("/api/gk/chartmap/imports").json()["total"] == before
    broken = admin.post(
        "/api/gk/chartmap/imports",
        data={"metadata": json.dumps({"title": "Broken", "site_name": "Site"})},
        files={"files": ("broken.xlsx", b"broken")},
        headers=ah,
    )
    assert broken.status_code == 200
    assert broken.json()["document"]["rows"] == []
    assert broken.json()["files"][0]["excluded"]
