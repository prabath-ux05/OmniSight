"""Artifact serving routes for OmniSight inspection screenshots, DOM snapshots, and metadata."""

import os
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from backend.app.api.deps import check_run_access, get_current_user_optional
from backend.app.core.logging import logger
from backend.app.models.user import UserModel
from backend.app.schemas.artifacts import ArtifactResponse
from backend.app.schemas.errors import ErrorResponse
from backend.app.services.run_store import run_store

router = APIRouter(prefix="/api/v1/artifacts", tags=["Artifacts"])

ARTIFACTS_ROOT = Path("artifacts").resolve()
EVIDENCE_ROOT = Path("evidence").resolve()


def _sanitize_path_component(component: str, name: str = "identifier") -> str:
    """Validate path component and prevent directory traversal sequences."""
    raw = component.strip() if component else ""
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {name}: must not be empty or whitespace.",
        )
    if ".." in raw or "/" in raw or "\\" in raw or "\0" in raw:
        logger.warning("Blocked directory traversal attempt in %s: %r", name, component)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {name}: directory traversal attempt blocked.",
        )
    clean = os.path.basename(raw)
    if len(clean) > 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {name}: length exceeds maximum allowed 128 characters.",
        )
    return clean


@router.get(
    "/{run_id}/screenshot",
    summary="Serve inspection run screenshot",
    description="Streams the captured visual screenshot for an inspection run. Supports optional ?viewport= filtering.",
    responses={
        200: {"description": "Screenshot image successfully streamed"},
        400: {"model": ErrorResponse, "description": "Invalid run_id format"},
        404: {"model": ErrorResponse, "description": "Screenshot not found for run"},
    },
)
def get_run_screenshot(
    run_id: str,
    viewport: str | None = None,
    stage: str = "before",
    current_user: Optional[UserModel] = Depends(get_current_user_optional),
):
    """Serve the primary, viewport-specific, or stage-specific ('before' / 'after') screenshot artifact."""
    clean_id = _sanitize_path_component(run_id, "run_id")
    run = run_store.get(clean_id)
    if run:
        check_run_access(run, current_user)

    clean_stage = "after" if stage and stage.lower() == "after" else "before"

    # 1. Search physical disk locations across artifacts/ and evidence/ directories
    candidate_filenames: list[str] = []
    if viewport:
        clean_vp = _sanitize_path_component(viewport.lower(), "viewport")
        candidate_filenames.append(f"{clean_stage}_{clean_vp}.png")
        if clean_vp == "desktop":
            candidate_filenames.append(f"{clean_stage}.png")
        candidate_filenames.extend([f"{clean_stage}.png", "screenshot.png"])
    else:
        candidate_filenames.extend([
            f"{clean_stage}.png",
            f"{clean_stage}_desktop.png",
            f"{clean_stage}_mobile.png",
            f"{clean_stage}_tablet.png",
            "screenshot.png",
        ])

    for base_dir in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
        for fname in candidate_filenames:
            target_path = (base_dir / clean_id / fname).resolve()
            if target_path.is_file() and str(target_path).startswith(str(base_dir)):
                return FileResponse(target_path, media_type="image/png")

    # 2. Fallback to run_store recorded artifact paths in database
    art_candidates = []
    if viewport:
        clean_vp = _sanitize_path_component(viewport.lower(), "viewport")
        art_candidates.extend([
            f"screenshot_{clean_stage}_{clean_vp}",
            f"screenshot_{clean_stage}",
            f"screenshot_{clean_vp}",
        ])
    else:
        art_candidates.extend([
            f"screenshot_{clean_stage}",
            f"screenshot_{clean_stage}_desktop",
            "screenshot",
        ])

    for art_type in art_candidates:
        art = run_store.get_artifact_by_type(clean_id, art_type)
        if art and art.storage_path:
            p = Path(art.storage_path)
            if p.is_file():
                return FileResponse(p.resolve(), media_type="image/png")
            for root in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
                alt_p = (root.parent / p).resolve() if not p.is_absolute() else (root / p.name).resolve()
                if alt_p.is_file():
                    return FileResponse(alt_p, media_type="image/png")

    # Also check generic screenshot if clean_stage is before
    if clean_stage == "before":
        art = run_store.get_artifact_by_type(clean_id, "screenshot")
        if art and art.storage_path:
            p = Path(art.storage_path)
            if p.is_file():
                return FileResponse(p.resolve(), media_type="image/png")
            for root in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
                alt_p = (root.parent / p).resolve() if not p.is_absolute() else (root / p.name).resolve()
                if alt_p.is_file():
                    return FileResponse(alt_p, media_type="image/png")

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"{clean_stage.capitalize()} screenshot artifact for run '{clean_id}' not found.",
    )


@router.get(
    "/{run_id}/dom",
    summary="Serve inspection run DOM snapshot",
    description="Streams the saved DOM HTML snapshot for an inspection run. Supports optional ?viewport= filtering.",
    responses={
        200: {"description": "DOM HTML snapshot successfully streamed"},
        400: {"model": ErrorResponse, "description": "Invalid run_id format"},
        404: {"model": ErrorResponse, "description": "DOM snapshot not found for run"},
    },
)
def get_run_dom(
    run_id: str,
    viewport: str | None = None,
    current_user: Optional[UserModel] = Depends(get_current_user_optional),
):
    """Serve the primary or viewport-specific DOM snapshot artifact for a specific run."""
    clean_id = _sanitize_path_component(run_id, "run_id")
    run = run_store.get(clean_id)
    if run:
        check_run_access(run, current_user)

    candidate_dom_files: list[str] = []
    if viewport:
        clean_vp = _sanitize_path_component(viewport.lower(), "viewport")
        candidate_dom_files.extend([
            f"before_dom_{clean_vp}.html",
            f"dom_{clean_vp}.html",
            "dom.html",
            "before_dom.html",
            f"dom_snapshot_{clean_vp}.html",
            "dom_snapshot.html",
        ])
    else:
        candidate_dom_files.extend([
            "dom.html",
            "before_dom_desktop.html",
            "dom_desktop.html",
            "dom_mobile.html",
            "dom_tablet.html",
            "before_dom.html",
            "dom_snapshot.html",
        ])

    for base_dir in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
        for fname in candidate_dom_files:
            target_path = (base_dir / clean_id / fname).resolve()
            if target_path.is_file() and str(target_path).startswith(str(base_dir)):
                return FileResponse(target_path, media_type="text/html")

    art_type = f"dom_snapshot_{viewport.lower()}" if viewport else "dom_snapshot"
    art = run_store.get_artifact_by_type(clean_id, art_type) or run_store.get_artifact_by_type(clean_id, "dom_snapshot")
    if art and art.storage_path:
        p = Path(art.storage_path)
        if p.is_file():
            return FileResponse(p.resolve(), media_type="text/html")
        for root in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
            alt_p = (root.parent / p).resolve() if not p.is_absolute() else (root / p.name).resolve()
            if alt_p.is_file():
                return FileResponse(alt_p, media_type="text/html")

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"DOM snapshot artifact for run '{clean_id}' not found.",
    )


@router.get(
    "/{run_id}/{filename}",
    summary="Serve inspection artifact file",
    description=(
        "Streams a captured screenshot or DOM snapshot for an inspection run. "
        "Validates path boundaries to prevent directory traversal."
    ),
    responses={
        200: {"description": "Artifact file successfully retrieved"},
        400: {"model": ErrorResponse, "description": "Invalid artifact path or directory traversal detected"},
        404: {"model": ErrorResponse, "description": "Artifact file not found on disk"},
    },
)
@router.get(
    "/{run_id}/file/{filename:path}",
    summary="Serve inspection artifact file by path",
    description="Streams a captured screenshot or DOM artifact for an inspection run by filename.",
    responses={
        200: {"description": "Artifact file successfully streamed"},
        400: {"model": ErrorResponse, "description": "Invalid parameter or traversal attempt"},
        404: {"model": ErrorResponse, "description": "Artifact file not found on disk"},
    },
)
def get_artifact(
    run_id: str,
    filename: str,
    current_user: Optional[UserModel] = Depends(get_current_user_optional),
):
    """Serve a screenshot or DOM artifact file for a specific run."""
    clean_run_id = _sanitize_path_component(run_id, "run_id")
    clean_filename = _sanitize_path_component(filename, "filename")

    run = run_store.get(clean_run_id)
    if run:
        check_run_access(run, current_user)

    media_type = "image/png" if clean_filename.lower().endswith(".png") else "text/html"

    # Build candidate names to allow transparent aliasing (e.g. before_desktop.png <-> before.png)
    candidate_names = [clean_filename]
    if clean_filename == "before_desktop.png":
        candidate_names.append("before.png")
    elif clean_filename == "before.png":
        candidate_names.append("before_desktop.png")
    elif clean_filename == "dom.html":
        candidate_names.extend(["before_dom_desktop.html", "dom_desktop.html", "before_dom.html", "dom_snapshot.html"])
    elif clean_filename in ("before_dom_desktop.html", "dom_desktop.html", "before_dom.html"):
        candidate_names.append("dom.html")

    # Search across artifacts/ and evidence/ directories with strict path boundary check
    for base_dir in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
        for candidate_name in candidate_names:
            target_file = (base_dir / clean_run_id / candidate_name).resolve()
            if not str(target_file).startswith(str(base_dir)):
                logger.warning("Blocked directory traversal attempt: %s", target_file)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid artifact path: directory traversal attempt blocked.",
                )
            if target_file.is_file():
                return FileResponse(target_file, media_type=media_type)

    # Fallback to run_store artifact registry if path on disk differs
    try:
        recorded_artifacts = run_store.get_artifacts(clean_run_id) or []
        for art in recorded_artifacts:
            if art and art.storage_path:
                art_p = Path(art.storage_path)
                if art_p.name in candidate_names or art_p.name == clean_filename:
                    fallback_media = art.content_type or media_type
                    if art_p.is_file():
                        return FileResponse(art_p.resolve(), media_type=fallback_media)
                    for root in (ARTIFACTS_ROOT, EVIDENCE_ROOT):
                        alt_p = (root.parent / art_p).resolve() if not art_p.is_absolute() else (root / art_p.name).resolve()
                        if alt_p.is_file():
                            return FileResponse(alt_p, media_type=fallback_media)
    except Exception:
        pass

    logger.info("Artifact not found: run_id=%s, filename=%s", clean_run_id, clean_filename)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Artifact '{clean_filename}' for run '{clean_run_id}' not found.",
    )
