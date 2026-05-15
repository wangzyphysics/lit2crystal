"""
HP Literature MCP Server
=========================
Handles local literature library ingestion and SI (Supplementary Information) parsing.
Extracts structure files (CIF, POSCAR, .res, .xyz) from SI bundles without LLM involvement.
"""

import json
import os
import re
import zipfile
from pathlib import Path
from typing import Optional

try:
    import pymupdf
except ImportError:
    pymupdf = None

try:
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("hp_literature", host="127.0.0.1", port=50002)
except ImportError:
    # Fallback: no MCP framework, functions work standalone
    mcp = None

    class _FakeMCP:
        @staticmethod
        def tool():
            def decorator(func):
                return func
            return decorator

    mcp = _FakeMCP()

DATA_DIR = Path(__file__).parent.parent / "data"
LIBRARY_DIR = DATA_DIR / "library"
PAPERS_DIR = DATA_DIR / "papers"

STRUCTURE_EXTENSIONS = {".cif", ".vasp", ".res", ".xyz"}
POSCAR_NAMES = {"POSCAR", "CONTCAR"}


def _is_poscar_file(path: Path) -> bool:
    """Check if a file is a POSCAR/CONTCAR by name or content heuristic."""
    if path.name in POSCAR_NAMES:
        return True
    if path.suffix == ".vasp":
        return True
    # Heuristic: first line is comment, second line is scaling factor (a number)
    try:
        lines = path.read_text(errors="ignore").strip().split("\n")
        if len(lines) >= 6:
            try:
                float(lines[1].strip())
                return True
            except ValueError:
                pass
    except Exception:
        pass
    return False


def _detect_poscar_in_text(text: str) -> list[str]:
    """Detect POSCAR blocks embedded in text (e.g., SI PDF or plain text SI)."""
    # POSCAR pattern: comment line, scaling factor, 3 lattice vectors, species, counts, coord type, coords
    pattern = re.compile(
        r"(^[^\n]+\n"           # comment line
        r"\s*[\d.]+\s*\n"       # scaling factor
        r"(?:\s*[-\d.]+\s+[-\d.]+\s+[-\d.]+\s*\n){3}"  # 3 lattice vectors
        r"\s*[A-Z][a-z]?(?:\s+[A-Z][a-z]?)*\s*\n"      # species line
        r"\s*\d+(?:\s+\d+)*\s*\n"                        # counts line
        r"\s*[DCdcSs]\w*\s*\n"                           # Direct/Cartesian/Selective
        r"(?:\s*[-\d.]+\s+[-\d.]+\s+[-\d.]+.*\n)+)",    # coordinates
        re.MULTILINE
    )
    return pattern.findall(text)


def _detect_cif_in_text(text: str) -> list[str]:
    """Detect CIF blocks embedded in text."""
    pattern = re.compile(
        r"(data_\S+.*?(?=\ndata_|\Z))",
        re.DOTALL
    )
    matches = pattern.findall(text)
    # Filter: must contain _cell_length or _atom_site to be a real CIF
    return [m for m in matches if "_cell_length" in m or "_atom_site" in m]


@mcp.tool()
def ingest_local_library(library_path: Optional[str] = None) -> list[dict]:
    """
    Scan a local directory for literature files (PDF + SI).
    Builds an index of papers with their associated files.

    Args:
        library_path: Path to scan. Defaults to data/library/.

    Returns:
        List of paper metadata dicts: {paper_id, pdf_paths, si_paths, structure_files}
    """
    root = Path(library_path) if library_path else LIBRARY_DIR
    if not root.exists():
        return [{"error": f"Directory not found: {root}"}]

    papers = []
    # Strategy: each subdirectory = one paper, or flat directory with naming convention
    # Support both: subdirs and flat
    if any(p.is_dir() for p in root.iterdir()):
        # Subdirectory mode: each subdir is a paper
        for paper_dir in sorted(root.iterdir()):
            if not paper_dir.is_dir():
                continue
            entry = _scan_paper_dir(paper_dir)
            papers.append(entry)
    else:
        # Flat mode: treat entire directory as one paper
        entry = _scan_paper_dir(root)
        papers.append(entry)

    # Save index
    index_path = PAPERS_DIR / "library_index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w") as f:
        json.dump(papers, f, indent=2, default=str)

    return papers


def _scan_paper_dir(paper_dir: Path) -> dict:
    """Scan a single paper directory for PDFs, SI files, and structure files."""
    entry = {
        "paper_id": paper_dir.name,
        "path": str(paper_dir),
        "pdf_paths": [],
        "si_paths": [],
        "structure_files": [],
    }

    for f in sorted(paper_dir.rglob("*")):
        if f.is_dir():
            continue
        rel = str(f.relative_to(paper_dir))

        if f.suffix == ".pdf":
            # Heuristic: "si" or "supp" in name → SI PDF, else main PDF
            if any(kw in f.stem.lower() for kw in ["si", "supp", "supplement", "supporting"]):
                entry["si_paths"].append(str(f))
            else:
                entry["pdf_paths"].append(str(f))
        elif f.suffix in STRUCTURE_EXTENSIONS or _is_poscar_file(f):
            entry["structure_files"].append(str(f))
        elif f.suffix == ".zip":
            entry["si_paths"].append(str(f))

    return entry


@mcp.tool()
def parse_si_bundle(si_path: str) -> list[dict]:
    """
    Parse a Supplementary Information file/directory.
    Extracts structure data (CIF, POSCAR, .res, .xyz) without LLM.

    For ZIP files: extracts and scans contents.
    For PDF files: extracts text and detects embedded CIF/POSCAR blocks.
    For directories: scans for structure files directly.

    Args:
        si_path: Path to SI file (PDF/ZIP) or directory.

    Returns:
        List of extracted structures: {type, filename, content, source}
    """
    path = Path(si_path)
    results = []

    if path.is_dir():
        results.extend(_scan_dir_for_structures(path))
    elif path.suffix == ".zip":
        results.extend(_extract_zip_structures(path))
    elif path.suffix == ".pdf":
        results.extend(_extract_structures_from_pdf(path))
    elif path.suffix in STRUCTURE_EXTENSIONS or _is_poscar_file(path):
        content = path.read_text(errors="ignore")
        stype = _classify_structure_content(path, content)
        results.append({
            "type": stype,
            "filename": path.name,
            "content": content,
            "source": str(path),
        })
    else:
        # Try reading as text and detecting structures
        try:
            content = path.read_text(errors="ignore")
            results.extend(_detect_structures_in_text(content, str(path)))
        except Exception:
            pass

    return results


def _classify_structure_content(path: Path, content: str) -> str:
    """Classify structure file type."""
    if path.suffix == ".cif" or content.strip().startswith("data_"):
        return "cif"
    if path.suffix == ".res":
        return "res"
    if path.suffix == ".xyz":
        return "xyz"
    if _is_poscar_file(path):
        return "poscar"
    return "unknown"


def _scan_dir_for_structures(directory: Path) -> list[dict]:
    """Scan directory recursively for structure files."""
    results = []
    for f in sorted(directory.rglob("*")):
        if f.is_dir():
            continue
        if f.suffix in STRUCTURE_EXTENSIONS or _is_poscar_file(f):
            content = f.read_text(errors="ignore")
            stype = _classify_structure_content(f, content)
            results.append({
                "type": stype,
                "filename": f.name,
                "content": content,
                "source": str(f),
            })
    return results


def _extract_zip_structures(zip_path: Path) -> list[dict]:
    """Extract structure files from a ZIP archive."""
    results = []
    extract_dir = zip_path.parent / f"{zip_path.stem}_extracted"
    extract_dir.mkdir(exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
        results.extend(_scan_dir_for_structures(extract_dir))
    except zipfile.BadZipFile:
        results.append({"error": f"Bad ZIP file: {zip_path}"})

    return results


def _extract_structures_from_pdf(pdf_path: Path) -> list[dict]:
    """Extract embedded CIF/POSCAR blocks from a PDF's text."""
    results = []
    try:
        doc = pymupdf.open(str(pdf_path))
        full_text = ""
        for page in doc:
            full_text += page.get_text() + "\n"
        doc.close()
    except Exception as e:
        return [{"error": f"PDF read failed: {e}"}]

    results.extend(_detect_structures_in_text(full_text, str(pdf_path)))
    return results


def _detect_structures_in_text(text: str, source: str) -> list[dict]:
    """Detect CIF and POSCAR blocks in arbitrary text."""
    results = []

    cif_blocks = _detect_cif_in_text(text)
    for i, block in enumerate(cif_blocks):
        results.append({
            "type": "cif",
            "filename": f"extracted_cif_{i+1}.cif",
            "content": block,
            "source": source,
        })

    poscar_blocks = _detect_poscar_in_text(text)
    for i, block in enumerate(poscar_blocks):
        results.append({
            "type": "poscar",
            "filename": f"extracted_poscar_{i+1}.vasp",
            "content": block,
            "source": source,
        })

    return results


@mcp.tool()
def parse_pdf_text(pdf_path: str) -> dict:
    """
    Extract text from a PDF for screening purposes.
    Returns structured sections (title, abstract, body) for LLM screening.

    Args:
        pdf_path: Path to the PDF file.

    Returns:
        Dict with {title, abstract, body, tables_text, n_pages}
    """
    path = Path(pdf_path)
    if not path.exists():
        return {"error": f"File not found: {pdf_path}"}

    try:
        doc = pymupdf.open(str(path))
    except Exception as e:
        return {"error": f"Cannot open PDF: {e}"}

    pages_text = []
    for page in doc:
        pages_text.append(page.get_text())
    doc.close()

    full_text = "\n".join(pages_text)

    # Simple heuristic extraction
    abstract = ""
    abstract_match = re.search(
        r"(?:Abstract|ABSTRACT)[:\s]*\n?(.*?)(?:\n\s*(?:Introduction|INTRODUCTION|1\.|I\.))",
        full_text, re.DOTALL | re.IGNORECASE
    )
    if abstract_match:
        abstract = abstract_match.group(1).strip()[:2000]

    # Title: usually first non-empty line
    lines = full_text.strip().split("\n")
    title = ""
    for line in lines[:10]:
        stripped = line.strip()
        if len(stripped) > 10 and not stripped[0].isdigit():
            title = stripped
            break

    return {
        "title": title,
        "abstract": abstract,
        "body": full_text[:50000],  # Cap for LLM context
        "n_pages": len(pages_text),
        "source": str(path),
    }


if __name__ == "__main__":
    mcp.run(transport="sse")
