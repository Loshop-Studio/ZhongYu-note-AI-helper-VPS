"""Read only native text elements on the current page, never the notebook database."""
import logging
import re
from http.client import HTTPException

from . import notebook_archive

LOG = logging.getLogger("zhongyu.ai")
MAX_SNAPSHOT = 2 * 1024 * 1024


def _varint(data, pos):
    value = 0
    for shift in range(0, 64, 7):
        if pos >= len(data):
            break
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if not byte & 128:
            return value, pos
    raise ValueError("invalid_snapshot_varint")


def _messages(data, wanted):
    """Skip unrelated protobuf fields, without guessing text from raw binary data."""
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        field, wire = key >> 3, key & 7
        if field == 0:
            raise ValueError("invalid_snapshot_field")
        if wire == 0:
            _, pos = _varint(data, pos)
            continue
        if wire == 2:
            size, pos = _varint(data, pos)
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
        else:
            raise ValueError("invalid_snapshot_wire")
        end = pos + size
        if end > len(data):
            raise ValueError("truncated_snapshot")
        if field == wanted and wire == 2:
            yield data[pos:end]
        pos = end


def snapshot_text(blob):
    # The tablet stores text boxes under snapshot -> layer (2) -> element (5) -> text (10).
    if len(blob) > MAX_SNAPSHOT:
        raise ValueError("large_snapshot")
    blocks = []
    for layer in _messages(memoryview(blob), 2):
        for element in _messages(layer, 5):
            for raw in _messages(element, 10):
                text = bytes(raw).decode("utf-8").strip()
                if text and all(c.isprintable() or c in "\n\r\t" for c in text):
                    blocks.append(text)
    return "\n".join(blocks)[:800]


def current_text(rows):
    """Fallback to visual transcription if this tablet has no readable text snapshot."""
    texts = []
    for row in rows:
        if (str(row.get("resourceType")) != "1" or row.get("wasDeleted") or row.get("isDeleted")
                or not str(row.get("id")).endswith("/snapshot.bin")):
            continue
        md5 = str(row.get("md5", ""))
        url = row.get("ossImageUrl")
        if not isinstance(url, str) or not re.fullmatch("[a-fA-F0-9]{32}", md5):
            continue
        try:
            blob = notebook_archive.read_blob(url, md5, limit=MAX_SNAPSHOT, timeout=8)
            text = snapshot_text(blob)
        except (OSError, HTTPException, ValueError) as exc:
            LOG.info("page_text_fallback code=%s", type(exc).__name__)
            return ""
        if text:
            texts.append(text)
    return "\n".join(texts)[:800]
