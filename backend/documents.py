import os
import zipfile
import xml.etree.ElementTree as ET

try:
    import fitz
except Exception:
    fitz = None

try:
    import pypdf
except Exception:
    pypdf = None

try:
    import docx
except Exception:
    docx = None


class DocumentService:
    SUPPORTED = {".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".json", ".py", ".js", ".html", ".css"}
    MAX_DOCX_XML_BYTES = 50 * 1024 * 1024

    def process(self, path):
        if not path or not os.path.exists(path):
            return {"ok": False, "name": os.path.basename(path or ""), "path": path, "text": "", "tokens": 0, "error": "File not found."}

        ext = os.path.splitext(path)[1].lower()
        name = os.path.basename(path)
        try:
            if ext == ".pdf":
                text = self._read_pdf(path)
            elif ext == ".docx":
                text = self._read_docx(path)
            elif ext in self.SUPPORTED:
                text = self._read_text(path)
            else:
                return {"ok": False, "name": name, "path": path, "text": "", "tokens": 0, "error": f"Unsupported file format: {ext}"}
        except Exception as exc:
            return {"ok": False, "name": name, "path": path, "text": "", "tokens": 0, "error": str(exc)}

        text = (text or "").strip()
        if not text:
            return {"ok": False, "name": name, "path": path, "text": "", "tokens": 0, "error": "No extractable text was found."}
        return {"ok": True, "name": name, "path": path, "text": text, "tokens": max(1, len(text) // 4), "error": ""}

    def _read_text(self, path):
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
            try:
                with open(path, "r", encoding=encoding) as handle:
                    return handle.read()
            except UnicodeDecodeError:
                continue
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def _read_pdf(self, path):
        parts = []
        if fitz is not None:
            with fitz.open(path) as document:
                for page in document:
                    parts.append(page.get_text() or "")
            text = "\n".join(parts).strip()
            if text:
                return text
        if pypdf is not None:
            reader = pypdf.PdfReader(path)
            for page in reader.pages:
                parts.append(page.extract_text() or "")
            return "\n".join(parts)
        raise RuntimeError("PDF support requires PyMuPDF or pypdf.")

    def _read_docx(self, path):
        if docx is not None:
            try:
                document = docx.Document(path)
                text = "\n".join(paragraph.text for paragraph in document.paragraphs)
                if text.strip():
                    return text
            except Exception:
                pass
        parts = []
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > self.MAX_DOCX_XML_BYTES:
                raise RuntimeError("DOCX document.xml is too large to extract safely.")
            with archive.open("word/document.xml") as handle:
                root = ET.fromstring(handle.read())
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        for node in root.findall(".//w:t", ns):
            if node.text:
                parts.append(node.text)
        return "\n".join(parts)
