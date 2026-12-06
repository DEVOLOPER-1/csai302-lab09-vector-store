"""Split the course Markdown into retrievable chunks.

A file is split at ATX headings first, because a section is the smallest unit that still
means something on its own. Long sections are then cut into overlapping word windows so a
sentence that straddles a boundary is not lost from both sides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
FENCE = re.compile(r"^\s*```")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    source: str        # path relative to the corpus root
    heading: str       # breadcrumb of the section
    text: str


def discover(root) -> list[Path]:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"corpus directory not found: {root}")
    files = sorted(path for path in root.rglob("*.md") if path.is_file())
    if not files:
        raise FileNotFoundError(f"no Markdown files under {root}")
    return files


def split_sections(text: str) -> list[tuple[str, str]]:
    """(breadcrumb, body) per heading. A fence toggles code mode, so '#' in code is not a heading."""
    sections: list[tuple[str, str]] = []
    open_headings: list[str] = []
    body: list[str] = []
    fenced = False

    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            match = HEADING.match(line)
            if match:
                if body:
                    sections.append((" > ".join(open_headings) or "document", "\n".join(body)))
                    body = []
                level = len(match.group(1))
                open_headings = open_headings[: level - 1] + [match.group(2).strip()]
                continue
        body.append(line)

    if body:
        sections.append((" > ".join(open_headings) or "document", "\n".join(body)))
    return [(heading, text) for heading, text in sections if text.strip()]


def windows(words: list[str], size: int, overlap: int):
    if size < 1:
        raise ValueError("chunk size must be positive")
    if not 0 <= overlap < size:
        raise ValueError("overlap must satisfy 0 <= overlap < chunk size")
    if len(words) <= size:
        yield words
        return
    step = size - overlap
    for start in range(0, len(words), step):
        piece = words[start:start + size]
        if piece:
            yield piece
        if start + size >= len(words):
            break


def _stem(relative_path: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", relative_path.rsplit(".", 1)[0].lower()).strip("_")


def chunk_corpus(root, chunk_size: int = 150, overlap: int = 30) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in discover(root):
        relative = path.relative_to(Path(root)).as_posix()
        stem = _stem(relative)
        count = 0
        for heading, body in split_sections(path.read_text(encoding="utf-8")):
            for piece in windows(body.split(), chunk_size, overlap):
                chunks.append(Chunk(f"{stem}_c{count:03d}", relative, heading, " ".join(piece)))
                count += 1
    return chunks
