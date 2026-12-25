from __future__ import annotations

import asyncio
import os
import re
import shutil
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from io import BytesIO
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
import pymupdf
import pytesseract
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError


MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_REQUEST_BYTES = 50 * 1024 * 1024
MAX_IMAGE_PIXELS = 30_000_000
MAX_PDF_PAGES = 100
MAX_FILES = 20
OCR_TIMEOUT_SECONDS = 30
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


@dataclass(frozen=True)
class ProcessingInstructions:
    extract_images: bool
    crop: bool
    normalize: bool
    ocr: bool
    compose_phrase: str | None = None


@dataclass(frozen=True)
class ProcessedResult:
    content: bytes
    media_type: str
    extension: str


class TesseractUnavailable(RuntimeError):
    pass


def extract_phrase_for_composition(instructions: str) -> str | None:
    match = re.search(
        r"\bfrom\s+(?:the\s+)?(?:second|2nd)\s+"
        r"(?:(?:uploaded|source)\s+)?(?:image|photo|picture)\s+"
        r"(?:only\s+)?extract\s+(.+?)"
        r"(?=\s+(?:and\s+(?:provide|combine|overlay|add)|"
        r"then\s+(?:provide|combine|overlay|add))\b|[.!?;]|$)",
        instructions,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None

    phrase = match.group(1).strip().strip("\"'“”‘’")
    return phrase.strip(" \t\r\n.,;:!?") or None


def parse_instructions(instructions: str) -> ProcessingInstructions:
    text = instructions.casefold()
    compose_phrase = extract_phrase_for_composition(instructions)
    extract_images = bool(
        re.search(
            r"\b(?:extract(?:ing)?\s+(?:the\s+)?(?:embedded\s+)?images?"
            r"|image\s+extraction)\b",
            text,
        )
    )
    crop = bool(
        re.search(
            r"\b(?:crop(?:ping)?|trim\s+(?:the\s+)?(?:white\s+)?"
            r"(?:page\s+)?(?:margins|borders)|remove\s+(?:the\s+)?"
            r"(?:white\s+)?(?:margins|borders))\b",
            text,
        )
    )
    normalize = bool(
        re.search(
            r"\b(?:normaliz\w*|standardiz\w*|clean(?:\s+it)?\s+up|"
            r"cleanup|enhance|improve\s+(?:the\s+)?(?:contrast|clarity))\b",
            text,
        )
    )
    ocr = bool(
        re.search(
            r"\b(?:ocr|extract(?:ing)?\s+(?:the\s+)?text|"
            r"recogniz\w*\s+(?:the\s+)?text|read\s+(?:the\s+)?text|"
            r"searchable(?:\s+pdf)?|make\s+(?:the\s+)?"
            r"(?:document|file|pdf)\s+searchable)\b",
            text,
        )
    )

    if not any((extract_images, crop, normalize, ocr, compose_phrase)):
        raise HTTPException(
            status_code=422,
            detail=(
                "I couldn't match that request to a supported operation. "
                "Try image extraction from a PDF, cropping, normalization, OCR, "
                "or extracting a phrase from image 2 to overlay on image 1."
            ),
        )
    return ProcessingInstructions(extract_images, crop, normalize, ocr, compose_phrase)


def find_tesseract() -> Path | None:
    configured_path = os.environ.get("DOCMERGE_TESSERACT_CMD") or os.environ.get(
        "TESSERACT_CMD"
    )
    candidates: list[Path] = []
    if configured_path:
        configured_path = configured_path.strip().strip('"')
        candidates.append(Path(os.path.expandvars(configured_path)).expanduser())
    else:
        try:
            tesseract_distribution = distribution("tesseract-bin")
        except PackageNotFoundError:
            pass
        else:
            packaged_executable = Path(
                tesseract_distribution.locate_file(
                    "tesseract_bin/data/bin/tesseract"
                )
            )
            if packaged_executable.is_file():
                os.environ.setdefault(
                    "TESSDATA_PREFIX",
                    str(
                        tesseract_distribution.locate_file(
                            "tesseract_bin/data/share/tessdata"
                        )
                    ),
                )
                return packaged_executable
        path_match = shutil.which("tesseract")
        if path_match:
            return Path(path_match)
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get(
            "ProgramFiles(x86)", r"C:\Program Files (x86)"
        )
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            (
                Path(program_files) / "Tesseract-OCR" / "tesseract.exe",
                Path(program_files_x86) / "Tesseract-OCR" / "tesseract.exe",
            )
        )
        if local_app_data:
            candidates.append(
                Path(local_app_data)
                / "Programs"
                / "Tesseract-OCR"
                / "tesseract.exe"
            )

    return next((candidate for candidate in candidates if candidate.is_file()), None)


def configure_tesseract() -> Path:
    executable = find_tesseract()
    if executable is None:
        configured = os.environ.get("DOCMERGE_TESSERACT_CMD") or os.environ.get(
            "TESSERACT_CMD"
        )
        if configured:
            raise TesseractUnavailable(
                "Tesseract was not found at the configured path. Check "
                "DOCMERGE_TESSERACT_CMD and restart DocMerge."
            )
        raise TesseractUnavailable(
            "OCR requires the Tesseract executable. Install Tesseract OCR or set "
            "DOCMERGE_TESSERACT_CMD to the full path of tesseract.exe, then restart DocMerge."
        )

    pytesseract.pytesseract.tesseract_cmd = str(executable)
    return executable


def crop_to_content(image: Image.Image) -> Image.Image:
    rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    _, foreground = cv2.threshold(gray, 245, 255, cv2.THRESH_BINARY_INV)
    points = cv2.findNonZero(foreground)
    if points is None:
        return image

    x, y, width, height = cv2.boundingRect(points)
    image_height, image_width = gray.shape
    if width >= image_width * 0.99 and height >= image_height * 0.99:
        return image

    padding = max(2, round(min(image_width, image_height) * 0.01))
    left = max(0, x - padding)
    top = max(0, y - padding)
    right = min(image_width, x + width + padding)
    bottom = min(image_height, y + height + padding)
    if right <= left or bottom <= top:
        return image
    return image.crop((left, top, right, bottom))


def normalize_image(image: Image.Image) -> Image.Image:
    rgb = np.asarray(image.convert("RGB"))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    lightness, channel_a, channel_b = cv2.split(lab)
    equalizer = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    normalized_lab = cv2.merge((equalizer.apply(lightness), channel_a, channel_b))
    normalized_rgb = cv2.cvtColor(normalized_lab, cv2.COLOR_LAB2RGB)
    normalized = ImageOps.autocontrast(Image.fromarray(normalized_rgb))
    return ImageEnhance.Sharpness(normalized).enhance(1.2)


def load_image(data: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(data)) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise HTTPException(
                    status_code=413,
                    detail="An image exceeds the 30-megapixel processing limit.",
                )
            source.load()
            oriented = ImageOps.exif_transpose(source)
            rgba = oriented.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            return Image.alpha_composite(background, rgba).convert("RGB")
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(
            status_code=422,
            detail="An uploaded image is invalid or could not be decoded.",
        ) from exc


def render_pdf(data: bytes, extract_images: bool) -> list[Image.Image]:
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except (pymupdf.FileDataError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=422,
            detail="An uploaded PDF is invalid or could not be opened.",
        ) from exc

    with document:
        if document.needs_pass:
            raise HTTPException(
                status_code=422,
                detail="Password-protected PDFs aren't supported.",
            )
        if document.page_count == 0:
            raise HTTPException(status_code=422, detail="The uploaded PDF has no pages.")
        if document.page_count > MAX_PDF_PAGES:
            raise HTTPException(
                status_code=413,
                detail=f"PDFs are limited to {MAX_PDF_PAGES} pages.",
            )

        images: list[Image.Image] = []
        if extract_images:
            seen_xrefs: set[int] = set()
            for page in document:
                for image_info in page.get_images(full=True):
                    xref = image_info[0]
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    extracted = document.extract_image(xref)
                    if extracted and extracted.get("image"):
                        images.append(load_image(extracted["image"]))
            if not images:
                raise HTTPException(
                    status_code=422,
                    detail="No embedded images were found in the uploaded PDF.",
                )
            return images

        for page in document:
            page_area = max(page.rect.width * page.rect.height, 1)
            scale = min(2.0, (MAX_IMAGE_PIXELS / page_area) ** 0.5)
            pixmap = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                alpha=False,
            )
            if pixmap.width * pixmap.height > MAX_IMAGE_PIXELS:
                raise HTTPException(
                    status_code=413,
                    detail="A PDF page exceeds the image processing limit.",
                )
            images.append(
                Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            )
        return images


def make_pdf(images: Sequence[Image.Image]) -> bytes:
    if not images:
        raise HTTPException(status_code=422, detail="No pages were produced.")
    buffer = BytesIO()
    pages = [image.convert("RGB") for image in images]
    pages[0].save(
        buffer,
        format="PDF",
        resolution=150,
        save_all=True,
        append_images=pages[1:],
    )
    return buffer.getvalue()


def make_searchable_pdf(images: Sequence[Image.Image]) -> bytes:
    try:
        configure_tesseract()
    except TesseractUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    combined = pymupdf.open()
    try:
        for image in images:
            page_pdf = pytesseract.image_to_pdf_or_hocr(
                image,
                extension="pdf",
                timeout=OCR_TIMEOUT_SECONDS,
            )
            with pymupdf.open(stream=page_pdf, filetype="pdf") as page_document:
                combined.insert_pdf(page_document)
        return combined.tobytes(garbage=4, deflate=True)
    except pytesseract.TesseractNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "The Tesseract executable could not be started. Install Tesseract "
                "OCR or set DOCMERGE_TESSERACT_CMD to its full path."
            ),
        ) from exc
    except pytesseract.TesseractError as exc:
        raise HTTPException(
            status_code=422,
            detail="OCR could not process a page. Check the image and Tesseract language data.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=504,
            detail="OCR timed out while processing a page. Try a smaller or clearer file.",
        ) from exc
    finally:
        combined.close()


def find_phrase_bounds(image: Image.Image, phrase: str) -> tuple[int, int, int, int]:
    try:
        configure_tesseract()
        data = pytesseract.image_to_data(
            image,
            output_type=pytesseract.Output.DICT,
            timeout=OCR_TIMEOUT_SECONDS,
        )
    except TesseractUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except pytesseract.TesseractNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "The Tesseract executable could not be started. Install Tesseract "
                "OCR or set DOCMERGE_TESSERACT_CMD to its full path."
            ),
        ) from exc
    except pytesseract.TesseractError as exc:
        raise HTTPException(
            status_code=422,
            detail="OCR could not process the source image. Check its clarity and Tesseract language data.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=504,
            detail="OCR timed out while searching the source image. Try a smaller or clearer file.",
        ) from exc

    expected = re.findall(r"[^\W_]+", phrase.casefold(), flags=re.UNICODE)
    recognized: list[tuple[str, tuple[int, int, int, int]]] = []
    for index, raw_word in enumerate(data["text"]):
        word = str(raw_word)
        tokens = re.findall(r"[^\W_]+", word.casefold(), flags=re.UNICODE)
        if not tokens or float(data["conf"][index]) < 0:
            continue
        box = (
            int(data["left"][index]),
            int(data["top"][index]),
            int(data["left"][index]) + int(data["width"][index]),
            int(data["top"][index]) + int(data["height"][index]),
        )
        recognized.extend((token, box) for token in tokens)

    for start in range(len(recognized) - len(expected) + 1):
        span = recognized[start : start + len(expected)]
        if [token for token, _ in span] != expected:
            continue
        left = min(box[0] for _, box in span)
        top = min(box[1] for _, box in span)
        right = max(box[2] for _, box in span)
        bottom = max(box[3] for _, box in span)
        padding = max(2, round(min(image.width, image.height) * 0.01))
        return (
            max(0, left - padding),
            max(0, top - padding),
            min(image.width, right + padding),
            min(image.height, bottom + padding),
        )

    raise HTTPException(
        status_code=422,
        detail=f'OCR could not find "{phrase}" in image 2. Check the spelling and image clarity.',
    )


def compose_phrase_on_image(
    background: Image.Image,
    source: Image.Image,
    phrase: str,
) -> Image.Image:
    left, top, right, bottom = find_phrase_bounds(source, phrase)
    phrase_crop = source.crop((left, top, right, bottom)).convert("RGB")

    base = background.convert("RGB").copy()
    padding = max(1, round(min(base.width, base.height) * 0.02))
    max_card_width = max(1, round(base.width * 0.72))
    max_card_height = max(1, round(base.height * 0.24))
    phrase_crop.thumbnail(
        (
            max(1, max_card_width - padding * 2),
            max(1, max_card_height - padding * 2),
        ),
        Image.Resampling.LANCZOS,
    )

    card = Image.new(
        "RGB",
        (phrase_crop.width + padding * 2, phrase_crop.height + padding * 2),
        "white",
    )
    card.paste(phrase_crop, (padding, padding))
    position = (
        max(0, (base.width - card.width) // 2),
        max(0, round(base.height * 0.05)),
    )
    base.paste(card, position)
    return base


async def process_uploaded_files(
    files: Sequence[UploadFile],
    instructions: str,
) -> ProcessedResult:
    if not files:
        raise HTTPException(status_code=422, detail="Upload at least one file.")
    if len(files) > MAX_FILES:
        raise HTTPException(
            status_code=413,
            detail=f"Upload no more than {MAX_FILES} files at a time.",
        )
    if not instructions.strip():
        raise HTTPException(status_code=422, detail="Enter instructions before processing.")
    if len(instructions) > 2000:
        raise HTTPException(
            status_code=422,
            detail="Instructions must be 2,000 characters or fewer.",
        )

    operations = parse_instructions(instructions)
    if operations.compose_phrase is not None and (
        len(files) != 2
        or any(Path(upload.filename or "").suffix.lower() == ".pdf" for upload in files)
    ):
        raise HTTPException(
            status_code=422,
            detail="Phrase composition requires exactly two uploaded images: image 1 is the background and image 2 is the source.",
        )
    if (operations.ocr or operations.compose_phrase is not None) and find_tesseract() is None:
        try:
            configure_tesseract()
        except TesseractUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    uploaded: list[tuple[str, bytes]] = []
    total_size = 0
    for upload in files:
        suffix = Path(upload.filename or "").suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="Only JPG, JPEG, PNG, and PDF files are supported.",
            )
        data = await upload.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Each uploaded file must be 20 MB or smaller.",
            )
        total_size += len(data)
        if total_size > MAX_REQUEST_BYTES:
            raise HTTPException(
                status_code=413,
                detail="The combined upload size must be 50 MB or smaller.",
            )
        if not data:
            raise HTTPException(status_code=422, detail="An uploaded file is empty.")
        uploaded.append((suffix, data))

    pdf_input = any(suffix == ".pdf" for suffix, _ in uploaded)
    if operations.extract_images and not pdf_input:
        raise HTTPException(
            status_code=422,
            detail="Embedded image extraction is supported for PDF uploads.",
        )

    return await asyncio.to_thread(process_uploaded_data, uploaded, operations)


def process_uploaded_data(
    uploaded: Sequence[tuple[str, bytes]],
    operations: ProcessingInstructions,
) -> ProcessedResult:
    pdf_input = any(suffix == ".pdf" for suffix, _ in uploaded)
    processed_images: list[Image.Image] = []
    for suffix, data in uploaded:
        if suffix == ".pdf":
            images = render_pdf(data, operations.extract_images)
        else:
            images = [load_image(data)]

        if len(processed_images) + len(images) > MAX_PDF_PAGES:
            raise HTTPException(
                status_code=413,
                detail=f"Processing is limited to {MAX_PDF_PAGES} output pages.",
            )
        for image in images:
            if operations.crop:
                image = crop_to_content(image)
            if operations.normalize:
                image = normalize_image(image)
            processed_images.append(image.convert("RGB"))

    if operations.compose_phrase is not None:
        result_image = compose_phrase_on_image(
            processed_images[0],
            processed_images[1],
            operations.compose_phrase,
        )
        output = BytesIO()
        result_image.save(output, format="PNG", optimize=True)
        return ProcessedResult(
            content=output.getvalue(),
            media_type="image/png",
            extension="png",
        )
    if operations.ocr:
        return ProcessedResult(
            content=make_searchable_pdf(processed_images),
            media_type="application/pdf",
            extension="pdf",
        )
    if pdf_input or len(processed_images) > 1:
        return ProcessedResult(
            content=make_pdf(processed_images),
            media_type="application/pdf",
            extension="pdf",
        )

    output = BytesIO()
    processed_images[0].save(output, format="PNG", optimize=True)
    return ProcessedResult(
        content=output.getvalue(),
        media_type="image/png",
        extension="png",
    )
