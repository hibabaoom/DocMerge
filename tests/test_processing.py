import asyncio
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import pymupdf
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageDraw

from processing import (
    crop_to_content,
    find_tesseract,
    parse_instructions,
    process_uploaded_files,
)


def make_png(size: tuple[int, int] = (48, 32), color: str = "white") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def make_pdf(image_data: bytes) -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=144, height=96)
    page.insert_image(page.rect, stream=image_data)
    result = document.tobytes()
    document.close()
    return result


def upload(filename: str, data: bytes) -> UploadFile:
    return UploadFile(file=BytesIO(data), filename=filename)


class ProcessingTests(unittest.TestCase):
    def process(self, files: list[UploadFile], instructions: str):
        return asyncio.run(process_uploaded_files(files, instructions))

    @staticmethod
    def encode_image(image: Image.Image) -> bytes:
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def test_instruction_parser_recognizes_supported_operations(self):
        operations = parse_instructions(
            "Extract embedded images, crop whitespace, and normalize them"
        )

        self.assertTrue(operations.extract_images)
        self.assertTrue(operations.crop)
        self.assertTrue(operations.normalize)
        self.assertFalse(operations.ocr)

    def test_instruction_parser_recognizes_phrase_composition_request(self):
        operations = parse_instructions(
            "from the 2nd image only extract Natural Language Processing "
            "and provide me a new image by combining only that subject + image 1"
        )

        self.assertEqual(operations.compose_phrase, "Natural Language Processing")
        self.assertFalse(operations.ocr)

    def test_tesseract_binary_package_is_discovered_with_its_trained_data(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            package_root = Path(temporary_directory)
            executable = package_root / "tesseract_bin" / "data" / "bin" / "tesseract"
            tessdata = package_root / "tesseract_bin" / "data" / "share" / "tessdata"
            executable.parent.mkdir(parents=True)
            tessdata.mkdir(parents=True)
            executable.write_bytes(b"test")
            package = Mock()
            package.locate_file.side_effect = lambda relative_path: (
                package_root / relative_path
            )

            with (
                patch("processing.shutil.which", return_value=None),
                patch("processing.distribution", return_value=package),
                patch.dict(
                    os.environ,
                    {"DOCMERGE_TESSERACT_CMD": "", "TESSERACT_CMD": ""},
                    clear=True,
                ),
            ):
                self.assertEqual(find_tesseract(), executable)
                self.assertEqual(os.environ["TESSDATA_PREFIX"], str(tessdata))

    def test_unrecognized_instruction_returns_a_clear_error(self):
        with self.assertRaises(HTTPException) as raised:
            parse_instructions("Make this document more interesting")

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("supported operation", raised.exception.detail)

    def test_crop_trims_white_margins_around_content(self):
        image = Image.new("RGB", (100, 100), "white")
        ImageDraw.Draw(image).rectangle((30, 25, 69, 74), fill="black")

        cropped = crop_to_content(image)

        self.assertLess(cropped.width, image.width)
        self.assertLess(cropped.height, image.height)
        self.assertGreater(cropped.width, 39)

    def test_single_image_is_normalized_to_png(self):
        result = self.process([upload("scan.png", make_png())], "normalize image")

        self.assertEqual(result.media_type, "image/png")
        self.assertEqual(result.extension, "png")
        with Image.open(BytesIO(result.content)) as image:
            self.assertEqual(image.size, (48, 32))

    def test_multiple_images_are_returned_as_a_multi_page_pdf(self):
        result = self.process(
            [
                upload("first.png", make_png()),
                upload("second.jpg", make_png(color="gray")),
            ],
            "normalize the images",
        )

        self.assertEqual(result.media_type, "application/pdf")
        with pymupdf.open(stream=result.content, filetype="pdf") as document:
            self.assertEqual(document.page_count, 2)

    def test_pdf_input_is_processed_and_returned_as_pdf(self):
        result = self.process(
            [upload("scan.pdf", make_pdf(make_png()))],
            "crop and normalize",
        )

        self.assertEqual(result.media_type, "application/pdf")
        with pymupdf.open(stream=result.content, filetype="pdf") as document:
            self.assertEqual(document.page_count, 1)

    def test_embedded_pdf_images_can_be_extracted(self):
        result = self.process(
            [upload("source.pdf", make_pdf(make_png()))],
            "extract embedded images",
        )

        self.assertEqual(result.media_type, "application/pdf")
        with pymupdf.open(stream=result.content, filetype="pdf") as document:
            self.assertEqual(document.page_count, 1)

    def test_ocr_returns_a_clear_error_when_tesseract_is_missing(self):
        with (
            patch("processing.find_tesseract", return_value=None),
            patch.dict(os.environ, {"DOCMERGE_TESSERACT_CMD": "", "TESSERACT_CMD": ""}),
        ):
            with self.assertRaises(HTTPException) as raised:
                self.process([upload("scan.png", make_png())], "extract text with OCR")

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("Tesseract", raised.exception.detail)

    def test_ocr_result_is_a_pdf_and_never_returns_text_separately(self):
        searchable_pdf = make_pdf(make_png())
        with (
            patch("processing.find_tesseract", return_value=Path("tesseract.exe")),
            patch("processing.configure_tesseract"),
            patch(
                "processing.pytesseract.image_to_pdf_or_hocr",
                return_value=searchable_pdf,
            ) as ocr,
        ):
            result = self.process(
                [upload("scan.png", make_png())],
                "extract text with OCR",
            )

        self.assertEqual(result.media_type, "application/pdf")
        self.assertEqual(result.extension, "pdf")
        with pymupdf.open(stream=result.content, filetype="pdf") as document:
            self.assertEqual(document.page_count, 1)
        ocr.assert_called_once()

    def test_phrase_from_second_image_is_overlaid_on_first_image(self):
        background = Image.new("RGB", (200, 120), (20, 40, 180))
        source = Image.new("RGB", (120, 60), "white")
        ImageDraw.Draw(source).rectangle((20, 20, 94, 34), fill="red")
        ocr_data = {
            "text": ["Natural", "Language", "Processing"],
            "conf": ["90", "90", "90"],
            "left": ["20", "40", "70"],
            "top": ["20", "20", "20"],
            "width": ["20", "25", "25"],
            "height": ["14", "14", "14"],
        }
        with (
            patch("processing.find_tesseract", return_value=Path("tesseract.exe")),
            patch("processing.configure_tesseract"),
            patch("processing.pytesseract.image_to_data", return_value=ocr_data) as ocr,
        ):
            result = self.process(
                [
                    upload("background.png", self.encode_image(background)),
                    upload("source.png", self.encode_image(source)),
                ],
                "from the 2nd image only extract Natural Language Processing "
                "and combine it with image 1",
            )

        self.assertEqual(result.media_type, "image/png")
        with Image.open(BytesIO(result.content)) as image:
            self.assertEqual(image.size, background.size)
            self.assertEqual(image.getpixel((100, 20)), (255, 0, 0))
            self.assertEqual(image.getpixel((10, 110)), (20, 40, 180))
        ocr.assert_called_once()
        self.assertEqual(ocr.call_args.args[0].size, source.size)

    def test_phrase_composition_reports_when_phrase_is_not_found(self):
        ocr_data = {
            "text": ["Other", "words"],
            "conf": ["90", "90"],
            "left": ["10", "40"],
            "top": ["10", "10"],
            "width": ["25", "25"],
            "height": ["12", "12"],
        }
        with (
            patch("processing.find_tesseract", return_value=Path("tesseract.exe")),
            patch("processing.configure_tesseract"),
            patch("processing.pytesseract.image_to_data", return_value=ocr_data),
        ):
            with self.assertRaises(HTTPException) as raised:
                self.process(
                    [
                        upload("background.png", make_png()),
                        upload("source.png", make_png()),
                    ],
                    "from the 2nd image only extract Natural Language Processing "
                    "and combine it with image 1",
                )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("could not find", raised.exception.detail)

    def test_phrase_composition_requires_two_images(self):
        with self.assertRaises(HTTPException) as raised:
            self.process(
                [upload("source.png", make_png())],
                "from the 2nd image only extract Natural Language Processing "
                "and combine it with image 1",
            )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("exactly two uploaded images", raised.exception.detail)

    def test_unsupported_extension_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            self.process([upload("notes.txt", b"not an image")], "normalize")

        self.assertEqual(raised.exception.status_code, 415)


if __name__ == "__main__":
    unittest.main()
