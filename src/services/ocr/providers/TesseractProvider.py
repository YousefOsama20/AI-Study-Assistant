import csv
import io
import re
import subprocess
import sys
from pathlib import Path

import cv2

from models.schemas.OCRBlock import OCRBlock
from helpers.config import SRC_ROOT
from ..BaseOCRProvider import BaseOCRProvider


class TesseractProvider(BaseOCRProvider):
    """Run recognition and orientation detection through the Tesseract executable.

    Attributes:
        settings: Executable, language data, engine mode, segmentation mode, and timeout
            settings.
    """
    def __init__(self, settings):
        """Store the command and recognition settings for subsequent calls.

        Args:
            settings: Application settings for Tesseract.
        """
        self.settings = settings
        root = Path(sys.executable).parent if getattr(sys, "frozen", False) else SRC_ROOT
        bundled = root / "runtime" / "tesseract" / "tesseract.exe"
        self.command = settings.TESSERACT_CMD or (str(bundled) if bundled.is_file() else "tesseract")
        # The Windows CLI converts absolute tessdata arguments through the
        # active code page. Let CreateProcessW handle the Unicode directory.
        executable = Path(self.command)
        self.cwd = None
        self.data_args = []
        if executable.is_file() and (executable.parent / "tessdata").is_dir():
            self.command = str(executable.resolve())
            self.cwd = executable.resolve().parent
            self.data_args = ["--tessdata-dir", "tessdata"]

    def languages(self, language):
        codes = {"en": "eng", "ar": "ara"}
        return self.settings.TESSERACT_LANGUAGES or "+".join(
            codes[code] for code in language.split("+")
        )

    def check_installation(self):
        """Report missing executables and language files before processing a scan."""
        try:
            result = subprocess.run(
                [self.command, "--list-langs", *self.data_args], capture_output=True,
                timeout=self.settings.OCR_TIMEOUT_SECONDS, check=True, cwd=self.cwd,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("Cannot start Tesseract. Check TESSERACT_CMD and its runtime files.") from error
        required = set(self.languages(self.settings.OCR_DEFAULT_LANGUAGE).split("+"))
        if self.settings.IMAGE_ORIENTATION_DETECTION_ENABLED:
            required.add("osd")
        available = result.stdout.decode("utf-8", errors="replace").splitlines()
        missing = required.difference(available)
        if missing:
            raise RuntimeError(f"Missing Tesseract language data for {', '.join(sorted(missing))}")
        return [code for code in ("eng", "ara", "osd") if code in available]

    def _run(self, image, arguments):
        """Send a PNG image to Tesseract through standard input.

        Args:
            image: Image that OpenCV can encode as PNG.
            arguments: Additional Tesseract command-line arguments passed without shell
                expansion.

        Returns:
            Standard output decoded as UTF-8.

        Raises:
            ValueError: If PNG encoding reports failure.
            OSError: If the executable cannot be started.
            subprocess.CalledProcessError: If Tesseract exits unsuccessfully.
            subprocess.TimeoutExpired: If Tesseract exceeds the configured timeout.
            UnicodeDecodeError: If standard output is invalid UTF-8.
        """
        success, png = cv2.imencode(".png", image)
        if not success:
            raise ValueError("Unable to encode OCR image")
        command = [self.command, "stdin", "stdout", *self.data_args, *arguments]
        result = subprocess.run(
            command, input=png.tobytes(), capture_output=True, check=True, cwd=self.cwd,
            timeout=self.settings.OCR_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.decode("utf-8")

    def orientation(self, image):
        """Estimate the clockwise correction needed to make an image upright.

        Args:
            image: Input image for Tesseract orientation and script detection.

        Returns:
            The reported correction in degrees when confidence is at least 10, otherwise
            zero. Execution and subprocess failures also return zero.

        Notes:
            Orientation detection requires the Tesseract osd language data.
        """
        try:
            output = self._run(image, ["-l", "osd", "--psm", "0"])
        except (OSError, subprocess.SubprocessError):
            return 0
        match = re.search(r"^Rotate: (\d+)", output, re.MULTILINE)
        confidence = re.search(r"^Orientation confidence: ([\d.]+)", output, re.MULTILINE)
        return int(match[1]) if match and confidence and float(confidence[1]) >= 10 else 0

    def retry_equation(self, image, block):
        """Read a compact red equation from the original pixels without altering the preview."""
        if image.ndim != 3 or "=" not in block.text or not re.search(r"\d", block.text):
            return
        left, top, right, bottom = map(round, block.bounding_box)
        margin = max(3, (bottom - top) // 3)
        crop = image[max(0, top-margin):bottom+margin, max(0, left-margin):right+margin]
        if not crop.size or crop.shape[2] < 3:
            return
        blue, green, red = cv2.split(crop[:, :, :3])
        if (cv2.subtract(red, cv2.max(green, blue)) > 60).sum() < crop.shape[0]:
            return
        try:
            # Normalize glyph scale across different PDF rasterization resolutions.
            scale = min(64 / green.shape[0], 4096 / green.shape[1])
            line = cv2.resize(green, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            candidate = self._run(line, [
                "-l", "eng", "--psm", "7", "-c",
                "tessedit_char_whitelist=0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ+-=()./^*",
            ]).strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return
        if re.fullmatch(r"[\w.+*/()^-]+=[\w.+*/()^-]+", candidate) and candidate != block.text:
            block.layout["first_pass"] = block.text
            block.text = candidate

    def recognize(self, image, language):
        """Recognize words from Tesseract TSV output.

        Args:
            image: Grayscale or BGR input image.
            language: An en or ar code, or plus-separated codes. Ignored when
                TESSERACT_LANGUAGES is set.

        Returns:
            Word-level blocks with rectangular polygons, normalized confidence, and
            layout identifiers.

        Raises:
            KeyError: If a language code has no mapping and no language override is
                configured.
            ValueError: If PNG encoding fails or Tesseract returns invalid TSV or
                numeric fields.
            OSError: If the executable cannot be started.
            subprocess.CalledProcessError: If Tesseract exits unsuccessfully.
            subprocess.TimeoutExpired: If Tesseract exceeds the configured timeout.
        """
        languages = self.languages(language)
        output = self._run(image, [
            "-l", languages, "--oem", str(self.settings.TESSERACT_OEM),
            "--psm", str(self.settings.TESSERACT_PSM), "-c", "tessedit_create_tsv=1",
        ])
        rows = csv.DictReader(io.StringIO(output), delimiter="\t", quoting=csv.QUOTE_NONE)
        if not rows.fieldnames or not {"level", "text", "conf"}.issubset(rows.fieldnames):
            raise ValueError("Tesseract did not return TSV output")

        blocks = []
        for row in rows:
            if row["level"] != "5" or not row["text"].strip():
                continue
            confidence = float(row["conf"])
            if confidence < 0:
                continue
            x, y, width, height = (int(row[key]) for key in ("left", "top", "width", "height"))
            blocks.append(OCRBlock(
                row["text"].strip(),
                [[x, y], [x + width, y], [x + width, y + height], [x, y + height]],
                confidence / 100,
                "word",
                {key: int(row[key]) for key in ("block_num", "par_num", "line_num", "word_num")},
            ))
        return blocks
