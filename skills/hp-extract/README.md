# HP-Extract Skill: Structure Information Extraction

## Purpose
Extract crystal structure information from parsed paper content using schema-constrained LLM output.
Only invoked when direct file parsing (CIF/POSCAR/.res/.xyz) is insufficient.

## When to Use
- Paper tables contain Wyckoff positions but no standalone CIF/POSCAR file
- Structure described in text (space group + lattice + coordinates)
- Prototype name mentioned without explicit coordinates
- Need to associate metadata (pressure, composition) with already-parsed structures

## Input
Structured JSON from `parse_pdf` / `parse_si_bundle` — specifically tables and relevant text sections.

## Prompt Template

```
You are a crystallography expert extracting structure data from high-pressure research papers.
From the following paper content, extract ALL reported crystal structures.

IMPORTANT RULES:
- Only extract structures explicitly reported with enough data to reconstruct them.
- If coordinates are given, determine if they are fractional or Cartesian.
- Convert all lengths to Angstrom (1 pm = 0.01 Å, 1 bohr = 0.529177 Å).
- Convert all pressures to GPa (1 kbar = 0.1 GPa, 1 Mbar = 100 GPa).
- If a prototype name is given (e.g. "bcc", "B1", "NaCl-type"), record it in the prototype field.
- If a database ID is mentioned (CCDC, ICSD, COD), record it.
- If a repository URL is mentioned (GitHub, Zenodo, figshare), record it.
- Do NOT invent coordinates or lattice parameters not present in the text.
- If information is ambiguous or incomplete, set confidence < 0.5 and explain in notes.

Paper content:
---
Title: {title}
DOI: {doi}
Relevant tables: {tables_json}
Relevant text sections: {sections_text}
---

Respond with a JSON array of structures in EXACTLY this format:
[
  {{
    "composition": "LaH10",
    "pressure_GPa": 250.0,
    "temperature_K": 0,
    "space_group": "Fm-3m",
    "space_group_number": 225,
    "lattice": {{
      "a": 5.12, "b": 5.12, "c": 5.12,
      "alpha": 90.0, "beta": 90.0, "gamma": 90.0,
      "units": "angstrom"
    }},
    "wyckoff_sites": [
      {{"element": "La", "wyckoff_letter": "4a", "x": 0.0, "y": 0.0, "z": 0.0}},
      {{"element": "H", "wyckoff_letter": "8c", "x": 0.25, "y": 0.25, "z": 0.25}},
      {{"element": "H", "wyckoff_letter": "32f", "x": 0.12, "y": 0.12, "z": 0.12}}
    ],
    "prototype": null,
    "pearson_symbol": null,
    "z": 4,
    "coordinate_type": "fractional",
    "origin_choice": 1,
    "external_db_id": null,
    "external_repo_url": null,
    "source_location": "Table S2",
    "extraction_confidence": 0.95,
    "extractor_notes": ""
  }}
]

If NO structures can be extracted, return an empty array: []
```

## Output Schema (Pydantic)

```python
from pydantic import BaseModel
from typing import Optional

class LatticeParams(BaseModel):
    a: float
    b: float
    c: float
    alpha: float = 90.0
    beta: float = 90.0
    gamma: float = 90.0
    units: str = "angstrom"

class WyckoffSite(BaseModel):
    element: str
    wyckoff_letter: Optional[str] = None
    x: float
    y: float
    z: float
    occupancy: float = 1.0

class ExtractedStructure(BaseModel):
    composition: str
    pressure_GPa: float | tuple[float, float]
    temperature_K: Optional[float] = None
    space_group: Optional[str] = None
    space_group_number: Optional[int] = None
    lattice: Optional[LatticeParams] = None
    wyckoff_sites: Optional[list[WyckoffSite]] = None
    prototype: Optional[str] = None
    pearson_symbol: Optional[str] = None
    z: Optional[int] = None
    coordinate_type: str = "fractional"
    origin_choice: int = 1
    external_db_id: Optional[str] = None
    external_repo_url: Optional[str] = None
    source_location: str
    extraction_confidence: float
    extractor_notes: str = ""
```

## Multi-Path Strategy

This skill is path 4-5 in the extraction priority:

| Priority | Path | Uses LLM? |
|---|---|---|
| 1 | SI `.cif` file → pymatgen | No |
| 2 | SI POSCAR text → pymatgen | No |
| 3 | SI `.res`/`.xyz` → ASE | No |
| **4** | **Table Wyckoff → this skill** | **Yes** |
| **5** | **Text space group + lattice → this skill** | **Yes** |
| 6 | CCDC/ICSD/COD ID → DB API | No |
| 7 | Prototype name → AFLOW API | No (API call) |

## Model Selection
- **Sonnet** for standard extraction
- **Opus** only for complex multi-phase papers or low-confidence re-extraction

## Evaluation Targets
- Space group accuracy ≥ 90%
- Lattice parameter error ≤ 1% RMS
- StructureMatcher match rate ≥ 80% against ground truth
