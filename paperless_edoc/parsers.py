import re
import shutil
import subprocess
import zipfile
from datetime import datetime
from datetime import timezone
from pathlib import Path
from xml.etree import ElementTree

import ocrmypdf
import pikepdf
from django.conf import settings
from documents.parsers import DocumentParser
from documents.parsers import ParseError
from documents.parsers import make_thumbnail_from_pdf
from PIL import Image


class EdocDocumentParser(DocumentParser):
    """
    Parser for Latvian .edoc files (ASiC-E containers).

    An .edoc is a ZIP archive containing documents (PDF, images, etc.)
    and XAdES digital signatures.
    """

    logging_name = "paperless.parsing.edoc"

    def get_settings(self):
        return None

    def parse(self, document_path, mime_type, file_name=None):
        try:
            with zipfile.ZipFile(document_path, "r") as zf:
                documents = self._get_document_list(zf)
                if not documents:
                    raise ParseError(
                        f"No documents found in EDOC: {document_path}",
                    )

                # Extract and convert each document to PDF
                pdf_pages = []
                for doc_name, doc_mime in documents:
                    extracted = Path(self.tempdir) / doc_name
                    extracted.parent.mkdir(parents=True, exist_ok=True)
                    with open(extracted, "wb") as f:
                        f.write(zf.read(doc_name))

                    pdf_path = self._convert_to_pdf(extracted, doc_mime)
                    if pdf_path:
                        pdf_pages.append(pdf_path)

                if not pdf_pages:
                    raise ParseError(
                        f"Could not convert any documents from EDOC: {document_path}",
                    )

                # Merge all PDFs into one
                merged_path = Path(self.tempdir) / "merged.pdf"
                self._merge_pdfs(pdf_pages, merged_path)

                # Run OCR and produce PDF/A
                archive_path = Path(self.tempdir) / "archive.pdf"
                self._ocr_pdf(merged_path, archive_path)

                self.archive_path = archive_path
                self.text = self._extract_text(archive_path)
                self.date = self._extract_date_from_signatures(zf)

        except ParseError:
            raise
        except zipfile.BadZipFile as e:
            raise ParseError(
                f"Invalid EDOC file (not a valid ZIP): {document_path}",
            ) from e
        except Exception as e:
            raise ParseError(
                f"Error parsing EDOC {document_path}: {e}",
            ) from e

    def get_thumbnail(self, document_path, mime_type, file_name=None):
        if self.archive_path:
            return make_thumbnail_from_pdf(
                self.archive_path,
                self.tempdir,
                self.logging_group,
            )

        try:
            with zipfile.ZipFile(document_path, "r") as zf:
                documents = self._get_document_list(zf)
                if not documents:
                    raise ParseError(f"No documents in EDOC: {document_path}")

                first_name, first_mime = documents[0]
                extracted = Path(self.tempdir) / first_name
                extracted.parent.mkdir(parents=True, exist_ok=True)
                with open(extracted, "wb") as f:
                    f.write(zf.read(first_name))

                if first_mime and first_mime.startswith("image/"):
                    return self._thumbnail_from_image(extracted)

                pdf_path = self._convert_to_pdf(extracted, first_mime)
                if pdf_path:
                    return make_thumbnail_from_pdf(
                        pdf_path,
                        self.tempdir,
                        self.logging_group,
                    )

                raise ParseError(f"Cannot create thumbnail from {first_name}")
        except ParseError:
            raise
        except Exception as e:
            raise ParseError(f"Error creating thumbnail: {e}") from e

    def extract_metadata(self, document_path, mime_type):
        metadata = []
        try:
            with zipfile.ZipFile(document_path, "r") as zf:
                for name in zf.namelist():
                    if not name.startswith("META-INF/"):
                        continue
                    if not name.endswith(".xml"):
                        continue
                    lower = name.lower()
                    if "signature" not in lower:
                        continue
                    xml_content = zf.read(name).decode("utf-8")
                    metadata.extend(self._parse_signature_metadata(xml_content))
        except Exception:
            pass
        return metadata

    # ── Document list extraction ──────────────────────────────────────

    def _get_document_list(self, zf):
        """Return list of (filename, mime_type) for documents in the EDOC."""
        # Try ASiC-E / EDOC 2.x manifest
        docs = self._parse_manifest(zf, "META-INF/manifest.xml")
        if docs:
            return docs

        # Try EDOC 1.x manifest
        docs = self._parse_manifest(zf, "EDoc/manifest.xml")
        if docs:
            return docs

        # Fallback: enumerate files, skip service entries
        skip_prefixes = ("META-INF/", "EDoc/", "_rels/", "docProps/")
        skip_names = ("mimetype", "[Content_Types].xml")

        documents = []
        for name in zf.namelist():
            if name in skip_names or name.endswith("/"):
                continue
            if any(name.startswith(p) for p in skip_prefixes):
                continue
            documents.append((name, self._guess_mime(name)))

        return documents

    def _parse_manifest(self, zf, manifest_path):
        """Parse an ODF-style manifest.xml, return [(filename, mime_type)]."""
        if manifest_path not in zf.namelist():
            return []

        try:
            root = ElementTree.fromstring(zf.read(manifest_path))
        except Exception:
            return []

        ns = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
        documents = []

        for entry in root.iter(f"{{{ns}}}file-entry"):
            full_path = entry.get(f"{{{ns}}}full-path", "")
            media_type = entry.get(f"{{{ns}}}media-type", "")

            # Skip root, directory entries, and container-type entries
            if full_path in ("/", "") or full_path.endswith("/"):
                continue
            if media_type == "application/vnd.etsi.asic-e+zip":
                continue
            # Skip signature/metadata files
            if full_path.startswith("META-INF/") or full_path.startswith("EDoc/"):
                continue

            if full_path in zf.namelist():
                documents.append((full_path, media_type))

        return documents

    @staticmethod
    def _guess_mime(filename):
        ext = Path(filename).suffix.lower()
        return {
            ".pdf": "application/pdf",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".tif": "image/tiff",
            ".tiff": "image/tiff",
            ".doc": "application/msword",
            ".docx": "application/vnd.openxmlformats-officedocument"
                     ".wordprocessingml.document",
            ".xls": "application/vnd.ms-excel",
            ".xlsx": "application/vnd.openxmlformats-officedocument"
                     ".spreadsheetml.sheet",
            ".odt": "application/vnd.oasis.opendocument.text",
            ".txt": "text/plain",
            ".xml": "application/xml",
            ".html": "text/html",
            ".htm": "text/html",
            ".rtf": "application/rtf",
        }.get(ext, "application/octet-stream")

    # ── Document conversion ───────────────────────────────────────────

    def _convert_to_pdf(self, file_path, mime_type):
        """Convert a document to PDF. Returns Path or None."""
        if mime_type == "application/pdf":
            return file_path

        if mime_type and mime_type.startswith("image/"):
            return self._image_to_pdf(file_path)

        return self._gotenberg_to_pdf(file_path, mime_type)

    def _image_to_pdf(self, image_path):
        """Convert an image to a single-page PDF."""
        output = image_path.with_suffix(".converted.pdf")

        # Try img2pdf first (preserves quality, no recompression)
        try:
            import img2pdf

            with open(output, "wb") as f:
                f.write(img2pdf.convert(str(image_path)))
            return output
        except ImportError:
            pass
        except Exception as e:
            self.log.warning("img2pdf failed for %s: %s", image_path.name, e)

        # Fallback: Pillow
        try:
            img = Image.open(image_path)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGB")
            img.save(output, "PDF", resolution=150.0)
            return output
        except Exception as e:
            self.log.warning("Failed to convert image %s to PDF: %s", image_path.name, e)
            return None

    def _gotenberg_to_pdf(self, file_path, mime_type):
        """Convert a document to PDF via Gotenberg."""
        output = file_path.with_suffix(".converted.pdf")
        gotenberg_url = getattr(settings, "TIKA_GOTENBERG_ENDPOINT", None)
        if not gotenberg_url:
            self.log.warning(
                "Skipping %s (%s): Gotenberg not configured",
                file_path.name,
                mime_type,
            )
            return None

        try:
            import requests

            url = f"{gotenberg_url}/forms/libreoffice/convert"
            with open(file_path, "rb") as f:
                resp = requests.post(
                    url,
                    files={"files": (file_path.name, f)},
                    timeout=120,
                )
            if resp.status_code == 200:
                with open(output, "wb") as f:
                    f.write(resp.content)
                return output

            self.log.warning(
                "Gotenberg returned %d for %s: %s",
                resp.status_code,
                file_path.name,
                resp.text[:200],
            )
        except Exception as e:
            self.log.warning("Gotenberg conversion failed for %s: %s", file_path.name, e)

        return None

    # ── PDF merging / OCR / text extraction ───────────────────────────

    def _merge_pdfs(self, pdf_paths, output_path):
        if len(pdf_paths) == 1:
            shutil.copy2(pdf_paths[0], output_path)
            return

        with pikepdf.open(pdf_paths[0]) as merged:
            for path in pdf_paths[1:]:
                with pikepdf.open(path) as src:
                    merged.pages.extend(src.pages)
            merged.save(output_path)

    def _ocr_pdf(self, input_path, output_path):
        """Run OCRmyPDF to produce a searchable PDF/A."""
        ocr_lang = getattr(settings, "OCR_LANGUAGE", "eng")
        try:
            ocrmypdf.ocr(
                input_path,
                output_path,
                skip_text=True,
                output_type="pdfa",
                progress_bar=False,
                language=ocr_lang,
            )
        except ocrmypdf.exceptions.PriorOcrFoundError:
            # All pages already had text — just copy
            shutil.copy2(input_path, output_path)
        except Exception as e:
            self.log.warning("OCR failed, using unprocessed PDF: %s", e)
            shutil.copy2(input_path, output_path)

    def _extract_text(self, pdf_path):
        """Extract text content from a PDF."""
        try:
            result = subprocess.run(
                ["pdftotext", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except Exception as e:
            self.log.warning("pdftotext failed: %s", e)

        return ""

    # ── Thumbnail ─────────────────────────────────────────────────────

    def _thumbnail_from_image(self, image_path):
        thumb_path = Path(self.tempdir) / "thumbnail.webp"
        try:
            img = Image.open(image_path)
            img.thumbnail((500, 700))
            img.save(thumb_path, "WEBP")
            return thumb_path
        except Exception as e:
            raise ParseError(f"Failed to create thumbnail from image: {e}") from e

    # ── XAdES signature parsing ───────────────────────────────────────

    def _extract_date_from_signatures(self, zf):
        """Find the earliest signing date in XAdES signatures."""
        for name in zf.namelist():
            if not name.startswith("META-INF/") or not name.endswith(".xml"):
                continue
            lower = name.lower()
            if "signature" not in lower:
                continue
            try:
                content = zf.read(name).decode("utf-8")
                date = self._parse_signing_time(content)
                if date:
                    return date
            except Exception:
                continue
        return None

    @staticmethod
    def _parse_signing_time(xml_content):
        try:
            root = ElementTree.fromstring(xml_content)
        except Exception:
            return None

        for elem in root.iter():
            tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
            if tag == "SigningTime" and elem.text:
                dt = EdocDocumentParser._parse_iso_datetime(elem.text.strip())
                if dt:
                    return dt
        return None

    @staticmethod
    def _parse_iso_datetime(date_str):
        for fmt in (
            "%Y-%m-%dT%H:%M:%S.%fZ",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S",
        ):
            try:
                dt = datetime.strptime(date_str, fmt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except ValueError:
                continue
        return None

    def _parse_signature_metadata(self, xml_content):
        metadata = []
        try:
            root = ElementTree.fromstring(xml_content)
        except Exception:
            return metadata

        ns = "edoc-signature"

        for elem in root.iter():
            tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag

            if tag == "SigningTime" and elem.text:
                metadata.append({
                    "namespace": ns,
                    "prefix": "xades",
                    "key": "SigningTime",
                    "value": elem.text.strip(),
                })

            elif tag == "X509SubjectName" and elem.text:
                subject = elem.text.strip()
                metadata.append({
                    "namespace": ns,
                    "prefix": "ds",
                    "key": "X509SubjectName",
                    "value": subject,
                })
                cn_match = re.search(r"CN=([^,]+)", subject)
                if cn_match:
                    metadata.append({
                        "namespace": ns,
                        "prefix": "",
                        "key": "Signer",
                        "value": cn_match.group(1).strip(),
                    })

            elif tag == "X509SerialNumber" and elem.text:
                metadata.append({
                    "namespace": ns,
                    "prefix": "ds",
                    "key": "X509SerialNumber",
                    "value": elem.text.strip(),
                })

        return metadata
