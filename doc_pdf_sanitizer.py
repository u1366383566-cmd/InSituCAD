"""Conservative pre-sanitizer for text hidden by provably empty PDF clips.

This intentionally handles only the unambiguous zero-area rectangular-clip case.
Unsupported syntax (including inline images and Form XObjects) is left untouched;
no page-coordinate redactions or font-metric guesses are used.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import fitz

_LOG = logging.getLogger(__name__)

# PDF lexical tokens needed to preserve content byte-for-byte. Strings/arrays are
# consumed as opaque operands so operator-like text inside them is never executed.
_TOKEN = re.compile(
    rb"\s+|%[^\r\n]*|\((?:\\.|[^\\()])*\)|<<?(?:[0-9A-Fa-f\s]*)>?|"
    rb"\[|\]|/[^^\s\[\]()<>/%]+|[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?|"
    rb"[{}]|[^\s\[\]()<>/%]+"
)
_NUM = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?\Z")
_TEXT_SHOW = {b"Tj", b"TJ", b"'", b'"'}

@dataclass(frozen=True)
class Token:
    raw: bytes
    start: int
    end: int


def _tokens(data: bytes) -> list[Token] | None:
    """Lex a stream, returning None if any bytes cannot be safely classified."""
    result = []
    pos = 0
    while pos < len(data):
        match = _TOKEN.match(data, pos)
        if not match:
            return None
        raw = match.group()
        if raw.isspace() or raw.startswith(b"%"):
            pos = match.end()
            continue
        result.append(Token(raw, pos, match.end()))
        pos = match.end()
    return result


def _operands(tokens: list[Token]) -> list[list[Token] | Token]:
    """Group array operands; malformed arrays make the whole stream unsupported."""
    out: list[list[Token] | Token] = []
    stack: list[list[Token]] = []
    for token in tokens:
        if token.raw == b"[":
            arr: list[Token] = [token]
            if stack:
                stack[-1].append(token)
            stack.append(arr)
        elif token.raw == b"]":
            if not stack:
                raise ValueError("unbalanced array")
            stack[-1].append(token)
            arr = stack.pop()
            if stack:
                continue
            out.append(arr)
        elif stack:
            stack[-1].append(token)
        else:
            out.append(token)
    if stack:
        raise ValueError("unbalanced array")
    return out


def _simple_rect(ops: list[Token | list[Token]]) -> bool:
    """Return true only for a literal zero-area `re` path, not arbitrary paths."""
    if len(ops) < 5 or not isinstance(ops[-1], Token) or ops[-1].raw != b"re":
        return False
    vals = [x.raw for x in ops[-5:-1] if isinstance(x, Token)]
    if len(vals) != 4 or not all(_NUM.fullmatch(v) for v in vals):
        return False
    try:
        return float(vals[2]) == 0.0 or float(vals[3]) == 0.0
    except (ValueError, OverflowError):
        return False


def _sanitize_stream(data: bytes) -> tuple[bytes, int]:
    tokens = _tokens(data)
    if tokens is None:
        return data, 0
    try:
        ops = _operands(tokens)
    except ValueError:
        return data, 0
    # Inline image data has its own grammar; never attempt to interpret past BI.
    if any(isinstance(x, Token) and x.raw == b"BI" for x in ops):
        return data, 0
    removed: set[int] = set()
    operands: list[Token | list[Token]] = []
    stack: list[bool] = []
    empty_clip = False
    path_zero_rect = False
    pending_clip = False
    for item in ops:
        if isinstance(item, list):
            operands.append(item)
            continue
        raw = item.raw
        if raw.startswith((b"/", b"(", b"<")) or _NUM.fullmatch(raw):
            operands.append(item)
            continue
        if raw == b"q":
            stack.append(empty_clip)
        elif raw == b"Q":
            if not stack:
                return data, 0
            empty_clip = stack.pop()
        elif raw == b"re":
            path_zero_rect = _simple_rect(operands + [item])
        elif raw in (b"W", b"W*"):
            pending_clip = path_zero_rect
        elif raw == b"n":
            if pending_clip:
                empty_clip = True
            pending_clip = False
            path_zero_rect = False
        elif raw in (b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
            if pending_clip and path_zero_rect:
                empty_clip = True
            pending_clip = False
            path_zero_rect = False
        if raw in _TEXT_SHOW and empty_clip:
            # Drop only this show operator and its operands; surrounding text-state
            # operations remain, retaining text-matrix advance semantics is irrelevant
            # because the active clip has zero area until graphics state is restored.
            for operand in operands:
                if isinstance(operand, Token):
                    removed.update(range(operand.start, operand.end))
                else:
                    for t in operand:
                        removed.update(range(t.start, t.end))
            removed.update(range(item.start, item.end))
        operands = []
    if stack:  # malformed graphics stack: fail closed for the whole stream
        return data, 0
    if not removed:
        return data, 0
    result = bytes(byte for i, byte in enumerate(data) if i not in removed)
    return result, 1


def sanitize_pdf(input_path: str, output_path: str) -> dict[str, int]:
    """Write a sanitized copy; only text inside explicit zero-area clips is removed.

    Each page content stream is examined independently. Form XObjects, curved or
    non-empty clips, and any unrecognized/malformed content are preserved verbatim;
    therefore this deliberately narrow implementation does not sanitize the YOTEL
    sample's actual nested Form-XObject clipping cases.
    The input is never modified. Returns page/operation counts for observability.
    """
    doc = fitz.open(input_path)
    removed = 0
    changed_pages = 0
    try:
        for page in doc:
            page_removed = 0
            for xref in page.get_contents():
                stream = doc.xref_stream(xref)
                if not isinstance(stream, bytes):
                    continue
                cleaned, count = _sanitize_stream(stream)
                if count:
                    doc.update_stream(xref, cleaned, compress=True)
                    page_removed += count
            if page_removed:
                changed_pages += 1
                removed += page_removed
        doc.save(output_path, garbage=0, deflate=True)
    finally:
        doc.close()
    _LOG.info("PDF pre-sanitize removed %d text-show operations on %d pages", removed, changed_pages)
    return {"removed_text_show_ops": removed, "changed_pages": changed_pages}
