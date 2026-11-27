"""Comprehensive automated tests for OmniSight artifact serving, metadata persistence, and path traversal security."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from fastapi import HTTPException

from backend.app.api.artifacts import get_artifact, get_run_dom, get_run_screenshot
from backend.app.main import app
from backend.app.schemas.runs import RunCreateRequest
from backend.app.services.orchestrator import run_orchestrator
from backend.app.services.run_store import run_store
from navigation.navigator import NavigationResult


@pytest.fixture(scope="module", autouse=True)
def setup_test_sample_artifacts():
    """Ensure sample artifact fixture files exist for testing."""
    sample_dir = Path("artifacts") / "test_artifact_sample_run"
    sample_dir.mkdir(parents=True, exist_ok=True)
    png_file = sample_dir / "before.png"
    dom_file = sample_dir / "dom.html"

    if not png_file.exists():
        png_file.write_bytes(b"\x89PNG\r\n\x1a\nfake_image_bytes_day3")
    if not dom_file.exists():
        dom_file.write_text("<!DOCTYPE html><html><body><h1>Day 3 Test</h1></body></html>", encoding="utf-8")

    yield


async def dispatch_asgi_get(path: str) -> tuple[int, dict | bytes]:
    """Helper to dispatch an ASGI GET request."""
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": [(b"accept", b"*/*")],
    }
    response_body = []
    status_code = None

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            response_body.append(message.get("body", b""))

    await app(scope, receive, send)
    raw = b"".join(response_body)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        data = raw
    return status_code, data


# =============================================================================
# Artifact Serving and Security Tests
# =============================================================================

def test_artifacts_endpoint_serves_screenshot_via_direct_route():
    """Verify GET /api/v1/artifacts/{run_id}/screenshot streams the screenshot."""
    res = get_run_screenshot("test_artifact_sample_run")
    assert res.status_code == 200
    assert res.media_type == "image/png"
    assert Path(res.path).name == "before.png"


def test_artifacts_endpoint_serves_dom_via_direct_route():
    """Verify GET /api/v1/artifacts/{run_id}/dom streams the HTML DOM snapshot."""
    res = get_run_dom("test_artifact_sample_run")
    assert res.status_code == 200
    assert res.media_type == "text/html"
    assert Path(res.path).name == "dom.html"


def test_artifacts_endpoint_blocks_directory_traversal_dotdot():
    """Verify directory traversal using .. is strictly blocked with HTTP 400."""
    with pytest.raises(HTTPException) as exc_info:
        get_run_screenshot("../secret")
    assert exc_info.value.status_code == 400
    assert "directory traversal" in exc_info.value.detail.lower()

    with pytest.raises(HTTPException) as exc_info:
        get_run_dom("..\\windows\\system32")
    assert exc_info.value.status_code == 400
    assert "directory traversal" in exc_info.value.detail.lower()


def test_artifacts_endpoint_missing_screenshot_returns_404():
    """Verify missing screenshot file raises HTTP 404."""
    with pytest.raises(HTTPException) as exc_info:
        get_run_screenshot("run_nonexistent_xyz")
    assert exc_info.value.status_code == 404
    assert "not found" in exc_info.value.detail.lower()


def test_artifacts_endpoint_missing_dom_returns_404():
    """Verify missing DOM snapshot file raises HTTP 404."""
    with pytest.raises(HTTPException) as exc_info:
        get_run_dom("run_nonexistent_xyz")
    assert exc_info.value.status_code == 404
    assert "not found" in exc_info.value.detail.lower()


# =============================================================================
# Artifact Metadata and Database Persistence Tests
# =============================================================================

def test_artifacts_metadata_endpoint_lists_all_recorded_artifacts():
    """Verify GET /api/v1/runs/{run_id}/artifacts returns recorded metadata."""
    run = run_store.create(RunCreateRequest(url="https://example.com/artifacts"))

    # Record two artifacts in database
    run_store.record_artifact(
        run_id=run.run_id,
        artifact_type="screenshot",
        storage_path="artifacts/test_artifact_sample_run/before.png",
        content_type="image/png",
    )
    run_store.record_artifact(
        run_id=run.run_id,
        artifact_type="dom_snapshot",
        storage_path="artifacts/test_artifact_sample_run/dom.html",
        content_type="text/html",
    )

    status_code, data = asyncio.run(dispatch_asgi_get(f"/api/v1/runs/{run.run_id}/artifacts"))
    assert status_code == 200
    assert isinstance(data, list)
    assert len(data) == 2

    types = {item["artifact_type"] for item in data}
    assert "screenshot" in types
    assert "dom_snapshot" in types

    for item in data:
        assert item["run_id"] == run.run_id
        assert item["download_url"].startswith("/api/v1/artifacts/")


def test_artifacts_metadata_endpoint_unknown_run_returns_404():
    """Verify GET /api/v1/runs/{run_id}/artifacts returns 404 for unknown run."""
    status_code, data = asyncio.run(dispatch_asgi_get("/api/v1/runs/run_unknown_9999/artifacts"))
    assert status_code == 404
    assert "not found" in data["detail"].lower()


def test_orchestrator_records_screenshot_and_dom_artifacts_in_database():
    """Verify orchestrator automatically records artifacts in database during pipeline execution."""
    run = run_store.create(RunCreateRequest(url="http://127.0.0.1:8000/"))

    mock_nav_result = NavigationResult(
        run_id=run.run_id,
        url=run.url,
        page_title="OmniSight Evidence Test",
        captured_at="2026-11-02T12:00:00Z",
        viewport={"width": 1280, "height": 800},
        screenshot_path="artifacts/test_artifact_sample_run/before.png",
        dom_snapshot_path="artifacts/test_artifact_sample_run/dom.html",
        status="success",
        error=None,
    )

    with patch("navigation.navigator.BrowserNavigator.navigate", return_value=mock_nav_result):
        run_orchestrator.execute_run(run.run_id, run.url)

    # Check that artifact metadata was automatically recorded in DB
    artifacts = run_store.get_artifacts(run.run_id)
    assert artifacts is not None
    assert len(artifacts) >= 2

    types = {a.artifact_type for a in artifacts}
    assert "screenshot" in types
    assert "dom_snapshot" in types


def test_artifacts_endpoint_falls_back_to_viewport_file_when_viewport_unspecified(tmp_path):
    """Verify get_run_screenshot resolves before_desktop.png when viewport query parameter is omitted."""
    test_run_id = "test_run_desktop_fallback"
    run_dir = Path("artifacts") / test_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        (run_dir / "before_desktop.png").write_bytes(b"\x89PNG\r\n\x1a\nfake_desktop_bytes")
        # Call with viewport=None (what /screenshot without ?viewport sends)
        res = get_run_screenshot(test_run_id, viewport=None)
        assert res.status_code == 200
        assert Path(res.path).name == "before_desktop.png"

        # Call with explicit viewport="desktop"
        res_desktop = get_run_screenshot(test_run_id, viewport="desktop")
        assert res_desktop.status_code == 200
        assert Path(res_desktop.path).name == "before_desktop.png"
    finally:
        import shutil
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)


def test_artifacts_endpoint_finds_files_in_evidence_directory():
    """Verify get_run_screenshot and get_artifact locate files in evidence/ directory as well as artifacts/."""
    test_run_id = "test_run_evidence_dir"
    ev_dir = Path("evidence") / test_run_id
    ev_dir.mkdir(parents=True, exist_ok=True)
    try:
        (ev_dir / "before.png").write_bytes(b"\x89PNG\r\n\x1a\nfake_evidence_bytes")
        (ev_dir / "dom.html").write_text("<p>Evidence DOM</p>", encoding="utf-8")

        res_ss = get_run_screenshot(test_run_id)
        assert res_ss.status_code == 200
        assert Path(res_ss.path).name == "before.png"

        res_dom = get_run_dom(test_run_id)
        assert res_dom.status_code == 200
        assert Path(res_dom.path).name == "dom.html"

        res_art = get_artifact(test_run_id, "before.png")
        assert res_art.status_code == 200
        assert Path(res_art.path).name == "before.png"
    finally:
        import shutil
        if ev_dir.exists():
            shutil.rmtree(ev_dir, ignore_errors=True)


def test_orchestrator_records_artifacts_on_http_403_and_failed_runs():
    """Verify failed inspections (e.g. HTTP 403) preserve and record screenshot and DOM artifacts."""
    run = run_store.create(RunCreateRequest(url="https://example.com/blocked-page"))
    run_dir = Path("artifacts") / run.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    ss_path = str(run_dir / "before_desktop.png")
    dom_path = str(run_dir / "before_dom_desktop.html")
    Path(ss_path).write_bytes(b"\x89PNG\r\n\x1a\nfake_403_access_denied_screenshot")
    Path(dom_path).write_text("<html><body><h1>403 Forbidden</h1></body></html>", encoding="utf-8")

    mock_failed_nav = NavigationResult(
        run_id=run.run_id,
        url=run.url,
        page_title="403 Forbidden - Access Denied",
        captured_at="2026-11-26T12:00:00Z",
        viewport={"width": 1280, "height": 800},
        screenshot_path=ss_path,
        dom_snapshot_path=dom_path,
        status="failed",
        error="HTTP error: 403",
        response_status=403,
    )

    try:
        with patch("navigation.navigator.BrowserNavigator.navigate", return_value=mock_failed_nav):
            run_orchestrator.execute_run(run.run_id, run.url)

        # Run state must be failed
        updated_run = run_store.get(run.run_id)
        assert updated_run.status == "failed"
        assert "403" in (updated_run.error or "")

        # Screenshot and DOM artifacts must be recorded and accessible
        artifacts = run_store.get_artifacts(run.run_id)
        assert artifacts is not None
        assert len(artifacts) >= 2

        types = {a.artifact_type for a in artifacts}
        assert "screenshot" in types or "screenshot_desktop" in types
        assert "dom_snapshot" in types or "dom_snapshot_desktop" in types

        # Direct artifact retrieval endpoint must successfully stream the failure screenshot
        res_ss = get_run_screenshot(run.run_id, viewport="desktop")
        assert res_ss.status_code == 200
        assert res_ss.media_type == "image/png"

        res_dom = get_run_dom(run.run_id, viewport="desktop")
        assert res_dom.status_code == 200
        assert res_dom.media_type == "text/html"
    finally:
        import shutil
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)


def test_artifacts_endpoint_resolves_filename_aliases():
    """Verify get_artifact resolves between before.png and before_desktop.png, and dom.html and before_dom_desktop.html."""
    test_run_id = "test_run_aliases_123"
    run_dir = Path("artifacts") / test_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        (run_dir / "before.png").write_bytes(b"\x89PNG\r\n\x1a\naliased_screenshot")
        (run_dir / "before_dom_desktop.html").write_text("<p>Aliased DOM</p>", encoding="utf-8")

        # Request before_desktop.png when only before.png exists
        res_ss = get_artifact(test_run_id, "before_desktop.png")
        assert res_ss.status_code == 200
        assert res_ss.media_type == "image/png"

        # Request dom.html when only before_dom_desktop.html exists
        res_dom = get_artifact(test_run_id, "dom.html")
        assert res_dom.status_code == 200
        assert res_dom.media_type == "text/html"
    finally:
        import shutil
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)


def test_get_run_artifacts_discovers_unrecorded_disk_files():
    """Verify get_run_artifacts scans and auto-registers pre-existing disk artifacts."""
    run = run_store.create(RunCreateRequest(url="https://example.com/disk-discovery"))
    run_dir = Path("artifacts") / run.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        (run_dir / "before_desktop.png").write_bytes(b"\x89PNG\r\n\x1a\npre_existing_disk_image")
        (run_dir / "dom.html").write_text("<p>Pre-existing disk dom</p>", encoding="utf-8")

        # Initially no database artifacts
        db_arts_initial = run_store.get_artifacts(run.run_id)
        assert db_arts_initial == []

        # Calling the API endpoint triggers disk discovery
        status_code, data = asyncio.run(dispatch_asgi_get(f"/api/v1/runs/{run.run_id}/artifacts"))
        assert status_code == 200
        assert isinstance(data, list)
        assert len(data) >= 2

        fnames = {Path(item["storage_path"]).name for item in data}
        assert "before_desktop.png" in fnames
        assert "dom.html" in fnames
    finally:
        import shutil
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
