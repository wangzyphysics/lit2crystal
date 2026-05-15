# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ARGENT — an LLM-driven pipeline for mining high-pressure crystal structures from scientific literature and reconstructing them as standard structure files (CIF/POSCAR). The system ingests local paper libraries (PDFs + Supplementary Information), extracts structure files without LLM involvement where possible, validates them, and exports to a searchable database.

Language: Chinese documentation, English code.

## Running the Pipeline

```bash
# Full pipeline (scan library → extract structures → validate → export)
python run_pipeline.py --library data/library/ --output data/structures/

# With LLM screening enabled (requires API key)
python run_pipeline.py --library data/library/ --output data/structures/ --screen
```

Python environment: `/Users/wangzhenyu/workplace/softwares/miniconda3/envs/test/bin/python`

Key dependencies: pymatgen, spglib, ase, pymupdf (fitz), numpy.

## Architecture

The system uses MCP (Model Context Protocol) servers for stateful tools and Skills for fixed LLM prompt templates.

### MCP Servers (`servers/`)

- **hp_literature_mcp.py** (port 50002): Literature ingestion and SI parsing. Key functions:
  - `ingest_local_library(path)` — scans a directory for papers (expects subdirs with PDFs + structure files)
  - `parse_si_bundle(path)` — extracts CIF/POSCAR/.res/.xyz from ZIP/PDF/directory SI
  - `parse_pdf_text(path)` — basic PDF text extraction via pymupdf
  - Includes heuristic detection of POSCAR/CIF blocks embedded in text files

- **hp_structure_build_mcp.py** (port 50003): Structure construction and validation. Key functions:
  - `load_cif_text`, `load_poscar_text`, `load_res_text`, `load_xyz_text` — parse structure formats into pymatgen Structure objects
  - `validate_structure(summary)` — checks stoichiometry, bond distances, lattice sanity
  - `export_structure(summary, output_dir, paper_id)` — writes CIF + VASP files

Both servers have a `_FakeMCP` fallback so functions work standalone (imported directly by `run_pipeline.py`) without the MCP framework running.

### Skills (`skills/`)

- **hp-screen**: LLM prompt template for classifying papers as high-pressure related. Uses Haiku for bulk, Sonnet for borderline cases.
- **hp-extract**: LLM prompt template for extracting Wyckoff positions / lattice params from paper text/tables. Only invoked when direct file parsing is insufficient.

### Extraction Priority (no-LLM paths first)

1. SI `.cif` → pymatgen
2. SI POSCAR → pymatgen
3. SI `.res`/`.xyz` → ASE
4. Table Wyckoff → hp-extract skill (LLM)
5. Text description → hp-extract skill (LLM)

### Data Layout

```
data/
  library/       # Input: paper subdirectories (PDF + SI + structure files)
  papers/        # Intermediate: library_index.json
  structures/    # Output: exported CIF/VASP + summary.csv
```

Each paper in `data/library/` is a subdirectory containing the PDF and any associated structure files (CIF, POSCAR, .res, .xyz).

## Design Decisions

- No MLIP single-point validation (cost/benefit rejected).
- Prototype lookup uses AFLOW API, not a local database.
- Properties extraction is paper-level tags only (e.g., "reports Tc = 250K"), not bound to specific phase+pressure.
- External repo URLs (GitHub/Zenodo/figshare) are schema fields but fetching is not implemented.
- sci-hub logic is explicitly excluded from code; users download PDFs manually.
