"""Read exactly two bounded CSV or single-CSV ZIP uploads, without filesystem extraction."""

import base64
import binascii
import io
import zipfile
import zlib
from pathlib import PurePosixPath

from .practice_inputs import PracticeInputError

MAX_FILE_BYTES = 650_000


def decode_table(value):
    if not isinstance(value, str) or not 0 < len(value) <= 4 * ((MAX_FILE_BYTES + 2) // 3):
        raise PracticeInputError("每份原表文件最多 650 KB，请选择下载的月度 CSV 或 ZIP。")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise PracticeInputError("文件传输不完整。请重新选择两份原表。") from None
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise PracticeInputError("每份原表文件最多 650 KB，请核对所选文件。")
    if raw.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) != 1:
                    raise PracticeInputError("每个 ZIP 应只含一份月度 CSV。也可以直接选择解压后的 CSV。")
                entry = entries[0]
                name = PurePosixPath(entry.filename)
                if (entry.is_dir() or name.name != entry.filename or "\\" in entry.filename
                        or name.suffix.lower() != ".csv" or entry.flag_bits & 1
                        or entry.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}
                        or not 0 < entry.file_size <= MAX_FILE_BYTES):
                    raise PracticeInputError("压缩包需要包含一份不加密的月度 CSV，解压后最多 650 KB。")
                with archive.open(entry) as stream:
                    raw = stream.read(MAX_FILE_BYTES + 1)
                if len(raw) != entry.file_size or len(raw) > MAX_FILE_BYTES:
                    raise PracticeInputError("CSV 解压大小与记录不符，请重新取得该份原表。")
        except (zipfile.BadZipFile, EOFError, RuntimeError, zlib.error, OSError):
            raise PracticeInputError("压缩包不完整，请重新选择原始 ZIP 或未压缩的 CSV。") from None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PracticeInputError("CSV 编码无法读取。请选择原始 ZIP 或 UTF-8 编码的 CSV。") from None


def identify_tables(documents):
    roles = {}
    for document in documents:
        if not isinstance(document, str) or not 0 < len(document.encode("utf-8")) <= MAX_FILE_BYTES:
            raise PracticeInputError("请选择两份有效的月度原表，每份最多 650 KB。")
        headings = {line.strip().lower().replace(" ", "") for line in document.splitlines()[:60]}
        role = ("portfolios" if "averagevalueweightedreturns--monthly" in headings else
                "reference" if ",mom" in headings else None)
        if role is None or role in roles:
            raise PracticeInputError("需要一份月度六组合市值加权表和一份 Mom 因子表。请核对是否选了两份同类文件。")
        roles[role] = document
    return roles
