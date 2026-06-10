import os
import shutil
import hashlib
from datetime import datetime
from config import UPLOAD_DIR, ALLOWED_FILE_TYPES, MAX_FILE_SIZE_MB

OFFICE_TEXT_EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".txt"}


class FileValidator:
    def __init__(self):
        self.errors = []

    def validate_file_type(self, filename):
        _, ext = os.path.splitext(filename)
        ext = ext.lower()
        if ext not in ALLOWED_FILE_TYPES:
            self.errors.append(f"不支持的文件类型: {ext}，允许类型: {', '.join(ALLOWED_FILE_TYPES)}")
            return False
        return True

    def validate_file_size(self, file_path):
        size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            self.errors.append(f"文件大小 {size_mb:.1f}MB 超出限制 {MAX_FILE_SIZE_MB}MB")
            return False
        return True

    def _extract_text(self, file_path):
        _, ext = os.path.splitext(file_path)
        ext = ext.lower()
        content = ""

        if ext == ".txt":
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception as e:
                return None, f"无法读取文本文件: {e}"

        elif ext == ".pdf":
            try:
                import fitz
                doc = fitz.open(file_path)
                for page in doc:
                    content += page.get_text()
                doc.close()
            except ImportError:
                return None, "PDF敏感词校验需要PyMuPDF库(pip install pymupdf)，当前未安装，无法完成校验"
            except Exception as e:
                return None, f"无法读取PDF文件: {e}"

        elif ext == ".docx":
            try:
                from docx import Document
                doc = Document(file_path)
                content = " ".join([p.text for p in doc.paragraphs])
                for table in doc.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            content += " " + cell.text
            except ImportError:
                return None, "DOCX敏感词校验需要python-docx库(pip install python-docx)，当前未安装，无法完成校验"
            except Exception as e:
                return None, f"无法读取DOCX文件: {e}"

        elif ext == ".doc":
            try:
                import subprocess
                result = subprocess.run(
                    ["textutil", "-convert", "txt", "-stdout", file_path],
                    capture_output=True, text=True, timeout=30,
                )
                if result.returncode == 0 and result.stdout.strip():
                    content = result.stdout
                else:
                    return None, "无法读取DOC文件(旧版Word格式)，建议转换为DOCX后重新提交"
            except FileNotFoundError:
                return None, "DOC敏感词校验需要textutil工具，当前系统不可用，无法完成校验"
            except Exception as e:
                return None, f"无法读取DOC文件: {e}"

        elif ext == ".xlsx":
            try:
                from openpyxl import load_workbook
                wb = load_workbook(file_path, read_only=True, data_only=True)
                for ws in wb.worksheets:
                    for row in ws.iter_rows(values_only=True):
                        for cell in row:
                            if cell is not None:
                                content += " " + str(cell)
                wb.close()
            except ImportError:
                return None, "XLSX敏感词校验需要openpyxl库(pip install openpyxl)，当前未安装，无法完成校验"
            except Exception as e:
                return None, f"无法读取XLSX文件: {e}"

        elif ext == ".xls":
            try:
                import xlrd
                wb = xlrd.open_workbook(file_path)
                for sheet_idx in range(wb.nsheets):
                    ws = wb.sheet_by_index(sheet_idx)
                    for row_idx in range(ws.nrows):
                        for col_idx in range(ws.ncols):
                            cell = ws.cell_value(row_idx, col_idx)
                            if cell is not None and cell != "":
                                content += " " + str(cell)
                wb.release_resources()
            except ImportError:
                return None, "XLS敏感词校验需要xlrd库(pip install xlrd)，当前未安装，建议先安装或转换为XLSX格式后提交"
            except Exception as e:
                return None, f"无法读取XLS(旧版Excel)文件: {e}，建议转换为XLSX格式后重试"

        return content, None

    def check_sensitive_words(self, file_path):
        _, ext = os.path.splitext(file_path)
        ext = ext.lower()

        if ext not in OFFICE_TEXT_EXTENSIONS:
            return []

        from database import get_connection
        conn = get_connection()
        rows = conn.execute("SELECT word FROM sensitive_words").fetchall()
        conn.close()

        sensitive_words = [row["word"] for row in rows]
        if not sensitive_words:
            return []

        content, read_error = self._extract_text(file_path)

        if read_error:
            self.errors.append(f"敏感词校验失败: {read_error}")
            return None

        found_words = []
        for word in sensitive_words:
            if word in content:
                found_words.append(word)

        if found_words:
            self.errors.append(f"文件包含敏感词: {', '.join(found_words)}")
            return found_words
        return []

    def upload_file(self, src_path, application_no):
        if not os.path.exists(src_path):
            self.errors.append(f"源文件不存在: {src_path}")
            return None, self.errors

        filename = os.path.basename(src_path)
        if not self.validate_file_type(filename):
            return None, self.errors

        if not self.validate_file_size(src_path):
            return None, self.errors

        sensitive_found = self.check_sensitive_words(src_path)

        if sensitive_found is None:
            return None, self.errors

        app_dir = os.path.join(UPLOAD_DIR, application_no)
        os.makedirs(app_dir, exist_ok=True)

        _, ext = os.path.splitext(filename)
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        new_filename = f"{application_no}_{timestamp}{ext}"
        dest_path = os.path.join(app_dir, new_filename)

        shutil.copy2(src_path, dest_path)

        file_hash = self._calculate_hash(dest_path)

        return {
            "file_path": dest_path,
            "file_name": filename,
            "file_hash": file_hash,
            "sensitive_words_found": sensitive_found,
            "has_sensitive": len(sensitive_found) > 0,
        }, self.errors

    def _calculate_hash(self, file_path):
        sha256 = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return sha256.hexdigest()
