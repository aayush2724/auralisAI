"""
auralis/src/rag/ingest.py
─────────────────────────
Knowledge-base ingestion pipeline.

Supports: .pdf (PyMuPDF), .csv (pandas), .md (pathlib)
Chunking : RecursiveCharacterTextSplitter — 512 tokens / 64-token overlap
Embedding: models/gemini-embedding-001 (Google GenAI)
Storage  : FAISS index persisted to vectorstore/

CLI usage
---------
    python -m src.rag.ingest --dir data/

Implements Feature 12 — PDF/CSV Knowledge Base Ingestion.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

# pyrefly: ignore [missing-import]
import pandas as pd

# pyrefly: ignore [missing-import]
import pdfplumber

# pyrefly: ignore [missing-import]
from langchain_community.vectorstores import FAISS

# pyrefly: ignore [missing-import]
# pyrefly: ignore [missing-import]
from langchain_text_splitters import RecursiveCharacterTextSplitter

# ─── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("auralis.ingest")

# ─── Constants ────────────────────────────────────────────────────────────────

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-001")
VECTORSTORE_PATH = Path(os.getenv("VECTORSTORE_PATH", "vectorstore"))
CHUNK_SIZE = 128  # tokens (~512 characters) — smaller chunks for better topic separation on short docs
CHUNK_OVERLAP = 24  # ~96 characters

# ─── Document loaders ─────────────────────────────────────────────────────────


def _load_pdf(path: Path) -> list[dict[str, Any]]:
    """Extract text pages from a PDF using PyMuPDF and tables using pdfplumber."""
    docs: list[dict[str, Any]] = []
    with fitz.open(str(path)) as pdf:
        for page_num, page in enumerate(pdf):
            text = page.get_text("text").strip()
            if text:
                docs.append(
                    {
                        "text": text,
                        "source_file": path.name,
                        "doc_type": "pdf",
                        "page": page_num + 1,
                    }
                )

    try:
        with pdfplumber.open(path) as pdf:
            for page_num, page in enumerate(pdf.pages):
                for table in page.extract_tables():
                    if not table or len(table) < 2:
                        continue
                    header = table[0]
                    rows = table[1:]
                    md_lines = [
                        "| "
                        + " | ".join(str(c or "").replace("\n", " ") for c in header)
                        + " |",
                        "| " + " | ".join("---" for _ in header) + " |",
                    ]
                    for row in rows:
                        md_lines.append(
                            "| "
                            + " | ".join(str(c or "").replace("\n", " ") for c in row)
                            + " |"
                        )
                    docs.append(
                        {
                            "text": "\n".join(md_lines),
                            "source_file": path.name,
                            "doc_type": "pdf_table",
                            "page": page_num + 1,
                        }
                    )
    except Exception as e:
        logger.warning("Table extraction failed for %s: %s", path.name, e)

    logger.info("  PDF  | %s | %d page/table chunk(s) extracted", path.name, len(docs))
    return docs


def _load_csv(path: Path) -> list[dict[str, Any]]:
    """Concatenate all string columns of a CSV row into a single text block."""
    df = pd.read_csv(path)
    docs: list[dict[str, Any]] = []
    for row_idx, row in df.iterrows():
        text = " | ".join(str(v) for v in row.values if pd.notna(v))
        if text.strip():
            docs.append(
                {
                    "text": text,
                    "source_file": path.name,
                    "doc_type": "csv",
                    "row": int(row_idx),
                }
            )
    logger.info("  CSV  | %s | %d row(s) loaded", path.name, len(docs))
    return docs


def _load_md(path: Path) -> list[dict[str, Any]]:
    """Read a Markdown file as a single document block."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    logger.info("  MD   | %s | loaded", path.name)
    return [{"text": text, "source_file": path.name, "doc_type": "md"}]


# ─── Chunking ─────────────────────────────────────────────────────────────────

_splitter = RecursiveCharacterTextSplitter(
    # MiniLM tokeniser ≈ 1 token per ~4 chars; multiply to get char sizes.
    chunk_size=CHUNK_SIZE * 4,
    chunk_overlap=CHUNK_OVERLAP * 4,
    separators=["\n\n", "\n", ". ", " ", ""],
)


def _chunk_documents(raw_docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split raw document pages/rows into fixed-size chunks with metadata."""
    chunks: list[dict[str, Any]] = []
    for doc in raw_docs:
        splits = _splitter.split_text(doc["text"])
        for idx, chunk_text in enumerate(splits):
            meta = {k: v for k, v in doc.items() if k != "text"}
            meta["chunk_index"] = idx
            chunks.append({"text": chunk_text, "metadata": meta})
    return chunks


# ─── Embedding + FAISS ────────────────────────────────────────────────────────


def _embed_and_persist(chunks: list[dict[str, Any]], vectorstore_path: Path) -> None:
    """Disabled until a non-executable, provenance-checked index format is approved."""
    raise RuntimeError("Knowledge-base ingestion is unavailable until a safe index format is qualified")

def ingest_directory(
    data_dir: str | Path, vectorstore_path: str | Path | None = None
) -> int:
    """Disabled until index provenance and a non-executable format are approved."""
    raise RuntimeError("Knowledge-base ingestion is unavailable pending safe index qualification")

def ingest_extracted_images(
    images_data: list[dict[str, Any]],
    vectorstore_path: str | Path | None = None,
) -> int:
    """Disabled until uploaded-source ownership and index provenance are approved."""
    raise RuntimeError("Image ingestion is unavailable pending safe index qualification")

# ─── CLI entry point ──────────────────────────────────────────────────────────


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m src.rag.ingest",
        description="Auralis — Knowledge-base ingestion pipeline",
    )
    parser.add_argument(
        "--dir",
        required=True,
        help="Path to directory containing .pdf / .csv / .md files",
    )
    parser.add_argument(
        "--vectorstore",
        default=str(VECTORSTORE_PATH),
        help=f"Path to persist the FAISS index (default: {VECTORSTORE_PATH})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    try:
        n = ingest_directory(args.dir, args.vectorstore)
        logger.info("Ingestion complete. %d chunk(s) stored.", n)
    except Exception:
        # Broad exception caught because ingest_directory wraps multiple third-party loaders and operations
        logger.exception("Ingestion failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
