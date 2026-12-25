import asyncio
import hmac
import logging
import mimetypes
import os
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile as StarletteUploadFile

from access_control import (
    ACCESS_CODE_ENV,
    MIN_ACCESS_CODE_LENGTH,
    MIN_SESSION_SECRET_LENGTH,
    SESSION_COOKIE_NAME,
    SESSION_SECRET_ENV,
    SESSION_TTL_SECONDS,
    WindowRateLimiter,
    issue_upload_session,
    validate_upload_session,
)
from processing import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_REQUEST_BYTES,
    process_uploaded_files,
)

app = FastAPI(title="DocMerge")
logger = logging.getLogger(__name__)
access_rate_limiter = WindowRateLimiter(limit=5, window_seconds=15 * 60)

BASE_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = (
    Path(os.environ.get("TMPDIR") or "/tmp") / "docmerge"
    if os.environ.get("VERCEL") == "1"
    else BASE_DIR
)
OUTPUTS_DIR = RUNTIME_DIR / "outputs"
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

app.mount(
    "/static",
    StaticFiles(directory=BASE_DIR / "static"),
    name="static",
)
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def vercel_uploads_enabled() -> bool:
    return os.environ.get("VERCEL") == "1"


def upload_configuration_ready() -> bool:
    access_code = os.environ.get(ACCESS_CODE_ENV, "")
    signing_secret = os.environ.get(SESSION_SECRET_ENV, "")
    return (
        len(access_code) >= MIN_ACCESS_CODE_LENGTH
        and len(signing_secret) >= MIN_SESSION_SECRET_LENGTH
        and bool(os.environ.get("BLOB_READ_WRITE_TOKEN"))
    )


def request_session_id(request: Request) -> str | None:
    return validate_upload_session(
        request.cookies.get(SESSION_COOKIE_NAME),
        os.environ.get(SESSION_SECRET_ENV),
    )


def require_upload_session(request: Request) -> str | None:
    if not vercel_uploads_enabled():
        return None
    session_id = request_session_id(request)
    if session_id is None:
        raise HTTPException(
            status_code=401,
            detail="Verify the upload access code before uploading files.",
        )
    return session_id


def client_rate_limit_key(request: Request) -> str:
    return (
        request.headers.get("x-real-ip")
        or request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        or (request.client.host if request.client else "unknown")
    )


def json_error(status_code: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        {"detail": detail},
        status_code=status_code,
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


@app.get("/")
async def home(request: Request) -> Response:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "upload_mode": "blob" if vercel_uploads_enabled() else "direct",
            "upload_access_required": vercel_uploads_enabled(),
        },
    )


@app.post("/api/process")
async def process_files(request: Request) -> FileResponse:
    session_id = require_upload_session(request)
    if vercel_uploads_enabled():
        try:
            payload = await request.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="The processing request is invalid.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="The processing request is invalid.")
        instructions = payload.get("instructions")
        files = payload.get("files")
        if not isinstance(instructions, str):
            raise HTTPException(status_code=422, detail="Enter instructions before processing.")
        result = await process_blob_uploads(files, instructions, session_id or "")
    else:
        form = await request.form()
        instructions = form.get("instructions")
        submitted_files = form.getlist("files")
        if not isinstance(instructions, str):
            raise HTTPException(status_code=422, detail="Enter instructions before processing.")
        files = [file for file in submitted_files if isinstance(file, StarletteUploadFile)]
        if len(files) != len(submitted_files):
            raise HTTPException(status_code=422, detail="Upload at least one valid file.")
        result = await process_uploaded_files(files, instructions)

    output_path = OUTPUTS_DIR / f"{uuid4().hex}.{result.extension}"
    await asyncio.to_thread(output_path.write_bytes, result.content)
    return FileResponse(
        output_path,
        media_type=result.media_type,
        filename=f"docmerge-result.{result.extension}",
        headers={"Cache-Control": "private, no-store"},
    )


async def process_blob_uploads(
    files: object,
    instructions: str,
    session_id: str,
):
    from vercel import blob

    if not isinstance(files, list) or not files:
        raise HTTPException(status_code=422, detail="Upload at least one file.")
    if len(files) > MAX_FILES:
        raise HTTPException(
            status_code=413,
            detail=f"Upload no more than {MAX_FILES} files at a time.",
        )

    validated: list[tuple[str, str, int]] = []
    total_size = 0
    session_prefix = f"docmerge/{session_id}/"
    for item in files:
        if not isinstance(item, dict):
            raise HTTPException(status_code=422, detail="An uploaded file is invalid.")
        pathname = item.get("pathname")
        filename = item.get("filename")
        size = item.get("size")
        relative_path = (
            pathname[len(session_prefix) :] if isinstance(pathname, str) and pathname.startswith(session_prefix) else ""
        )
        if (
            not isinstance(pathname, str)
            or not relative_path
            or "/" in relative_path
            or "\\" in relative_path
            or relative_path in {".", ".."}
            or not isinstance(filename, str)
            or not filename
            or Path(filename).name != filename
            or "/" in filename
            or "\\" in filename
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size <= 0
        ):
            raise HTTPException(status_code=422, detail="An uploaded file is invalid.")

        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="Only JPG, JPEG, PNG, and PDF files are supported.",
            )
        if size > MAX_FILE_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Each uploaded file must be 20 MB or smaller.",
            )
        total_size += size
        if total_size > MAX_REQUEST_BYTES:
            raise HTTPException(
                status_code=413,
                detail="The combined upload size must be 50 MB or smaller.",
            )
        validated.append((pathname, filename, size))

    if len({pathname for pathname, _, _ in validated}) != len(validated):
        raise HTTPException(status_code=422, detail="The same uploaded file was selected more than once.")

    uploaded_files: list[UploadFile] = []
    try:
        actual_total = 0
        for pathname, _, expected_size in validated:
            metadata = await blob.head_blob(pathname)
            if metadata.size != expected_size:
                raise HTTPException(
                    status_code=422,
                    detail="An uploaded file changed before processing. Please upload it again.",
                )
            if metadata.size > MAX_FILE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Each uploaded file must be 20 MB or smaller.",
                )
            actual_total += metadata.size
            if actual_total > MAX_REQUEST_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="The combined upload size must be 50 MB or smaller.",
                )

        for pathname, filename, expected_size in validated:
            stored_file = await blob.get_blob(pathname, access="private")
            data = stored_file.body
            if len(data) != expected_size:
                raise HTTPException(
                    status_code=422,
                    detail="An uploaded file could not be verified. Please upload it again.",
                )
            uploaded_files.append(UploadFile(file=BytesIO(data), filename=filename))

        return await process_uploaded_files(uploaded_files, instructions)
    except blob.BlobNotFoundError as exc:
        raise HTTPException(
            status_code=422,
            detail="An uploaded file is no longer available. Please upload it again.",
        ) from exc
    except blob.BlobError as exc:
        logger.exception("Vercel Blob processing request failed.")
        raise HTTPException(
            status_code=503,
            detail="DocMerge could not access the private upload storage. Please try again later.",
        ) from exc
    finally:
        for uploaded_file in uploaded_files:
            await uploaded_file.close()
        pathnames = [pathname for pathname, _, _ in validated]
        if pathnames:
            try:
                await blob.delete_blob(pathnames)
            except blob.BlobError as exc:
                logger.exception("DocMerge could not remove private source uploads.")
                raise HTTPException(
                    status_code=503,
                    detail="DocMerge could not securely remove the uploaded source files.",
                ) from exc


@app.get("/api/access/status")
async def access_status(request: Request) -> JSONResponse:
    protected = vercel_uploads_enabled()
    session_id = request_session_id(request) if protected else None
    return JSONResponse(
        {
            "required": protected,
            "configured": not protected or upload_configuration_ready(),
            "authenticated": not protected or session_id is not None,
            "upload_prefix": f"docmerge/{session_id}/" if session_id else None,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/access/verify")
async def verify_access_code(request: Request) -> JSONResponse:
    if not vercel_uploads_enabled():
        raise HTTPException(status_code=404, detail="Access-code verification is not enabled.")
    if not upload_configuration_ready():
        return json_error(
            503,
            "Uploads are not configured yet. Please contact the site owner.",
        )
    if not access_rate_limiter.allow(client_rate_limit_key(request)):
        return json_error(
            429,
            "Too many access-code attempts. Please wait before trying again.",
            {"Retry-After": str(15 * 60)},
        )

    try:
        form = await request.form()
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="The access-code request is invalid.") from exc
    access_code = form.get("access_code")
    configured_code = os.environ[ACCESS_CODE_ENV]
    if not isinstance(access_code, str) or not hmac.compare_digest(
        access_code.encode("utf-8"),
        configured_code.encode("utf-8"),
    ):
        return json_error(401, "That access code wasn't recognized. Please try again.")

    cookie_value, session_id, expires_at = issue_upload_session(
        os.environ[SESSION_SECRET_ENV]
    )
    response = JSONResponse(
        {
            "authenticated": True,
            "upload_prefix": f"docmerge/{session_id}/",
        },
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        SESSION_COOKIE_NAME,
        cookie_value,
        max_age=SESSION_TTL_SECONDS,
        expires=expires_at,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    return response


@app.get("/download/{filename}", response_class=FileResponse)
async def download_file(filename: str, request: Request) -> FileResponse:
    require_upload_session(request)
    if Path(filename).name != filename:
        raise HTTPException(status_code=404, detail="Result file not found.")
    path = OUTPUTS_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Result file not found.")
    return FileResponse(
        path,
        filename=filename,
        media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        headers={"Cache-Control": "private, no-store"},
    )
