# DocMerge

DocMerge is a document-processing platform for image and PDF workflows. Upload
multiple files, describe the requested operation, and download the processed
image or PDF.

## Run locally

Install the Python dependencies and start the FastAPI app:

```powershell
python -m pip install -r requirements.txt
uvicorn app:app --reload
```

Then open `http://127.0.0.1:8000`.

## Supported processing instructions

The processing endpoint recognizes requests to normalize or clean up images,
crop or trim whitespace, extract embedded images from PDFs, and run OCR. You
can also ask DocMerge to extract a specific phrase from the second uploaded
image and overlay its image crop near the top-center of the first image; this
operation requires exactly two image uploads. OCR text is not shown in the
interface.

OCR requires the Tesseract executable in addition to the Python
`pytesseract` package. On Windows, install Tesseract with:

```powershell
winget install --id UB-Mannheim.TesseractOCR --exact
```

DocMerge checks `PATH` and standard installation locations. If Tesseract is
installed elsewhere, set `DOCMERGE_TESSERACT_CMD` to its executable path:

```powershell
$env:DOCMERGE_TESSERACT_CMD = "C:\Program Files\Tesseract-OCR\tesseract.exe"
uvicorn app:app --reload
```

When Tesseract is unavailable, OCR requests return a clear service error;
image normalization and PDF processing remain available.

## Vercel deployment preparation

The project keeps its FastAPI entrypoint in `app.py`. `.python-version` selects
Python 3.12, and `vercel.json` includes the existing templates and static
assets while excluding local test data and generated files. On Vercel, generated
files are written under `/tmp/docmerge/outputs`; that filesystem is temporary,
so `/download/{filename}` is not durable across function instances. The current
browser workflow downloads the result directly from the processing response.

The existing 20 MB per-file and 50 MB combined upload limits exceed Vercel's
default 4.5 MB Function request-body limit. Vercel documents a 20 MiB public
beta limit with Fluid compute, Performance (4 GB) memory on Pro or Enterprise,
and `VERCEL_SUPPORT_LARGE_REQUEST_BODY=1`; even that does not accommodate the
current 50 MB combined limit. Supporting larger uploads requires direct uploads
to durable object storage such as Vercel Blob, or a deliberate reduction of the
application's upload limits.

On Linux, `tesseract-bin` supplies the Tesseract executable and English/German
trained data; the dependency is Linux-only, so Windows development continues
using a local Tesseract installation. The Vercel bundle and OCR execution still
need validation in Vercel's Linux build/runtime before deployment. Large
multi-page PDFs and 30-megapixel images can also exceed serverless memory
limits because processing currently keeps rendered pages in memory.

## Project structure

- `app.py` — FastAPI routes for the interface, processing, and result downloads
- `processing.py` — image, PDF, and OCR processing
- `requirements.txt` — Python application dependencies
- `.python-version` and `vercel.json` — Vercel runtime and function configuration
- `templates/` — HTML templates
- `static/css/` — stylesheets
- `static/js/` — JavaScript files
- `static/images/` — image assets
- `uploads/` — uploaded documents (excluded from version control)
- `outputs/` — generated files (excluded from version control)

