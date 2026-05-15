"""
ARGENT MVP Pipeline Orchestrator
==================================
Ties together the literature ingestion, SI parsing, structure building,
validation, and export into a single CLI workflow.

Usage:
    python run_pipeline.py --library data/library/ --output data/structures/
    python run_pipeline.py --library data/library/ --output data/structures/ --screen
"""

import argparse
import csv
import json
import sys
from pathlib import Path

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from servers.hp_literature_mcp import (
    ingest_local_library,
    parse_si_bundle,
    parse_pdf_text,
)
from servers.hp_structure_build_mcp import (
    load_cif_text,
    load_poscar_text,
    load_res_text,
    load_xyz_text,
    validate_structure,
    export_structure,
)


def run_pipeline(library_path: str, output_dir: str, do_screen: bool = False):
    """
    MVP pipeline:
    1. Scan local library for papers + SI
    2. Extract structure files from SI (CIF/POSCAR/.res/.xyz) — no LLM needed
    3. Validate each structure
    4. Export to CIF + summary CSV
    """
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    # Step 1: Ingest library
    print(f"[1/4] Scanning library: {library_path}")
    papers = ingest_local_library(library_path)
    print(f"       Found {len(papers)} paper(s)")

    all_results = []

    for paper in papers:
        if "error" in paper:
            print(f"  SKIP: {paper['error']}")
            continue

        paper_id = paper["paper_id"]
        print(f"\n  Processing: {paper_id}")

        # Step 2: Parse SI bundles and direct structure files
        structures_raw = []

        # Direct structure files found during ingestion
        for sf in paper.get("structure_files", []):
            print(f"    Found structure file: {Path(sf).name}")
            parsed = parse_si_bundle(sf)
            structures_raw.extend(parsed)

        # SI paths (ZIP/PDF)
        for si in paper.get("si_paths", []):
            print(f"    Parsing SI: {Path(si).name}")
            parsed = parse_si_bundle(si)
            structures_raw.extend(parsed)

        if not structures_raw:
            print(f"    No structures found in SI/files")
            # If screening is enabled, we'd parse the PDF and call LLM here
            # For MVP, skip papers without direct structure files
            continue

        # Step 3: Load and validate each structure
        for i, sraw in enumerate(structures_raw):
            stype = sraw.get("type", "unknown")
            content = sraw.get("content", "")
            filename = sraw.get("filename", f"structure_{i}")

            print(f"    Loading {stype}: {filename}")

            # Load based on type
            if stype == "cif":
                result = load_cif_text(content, filename=filename)
            elif stype == "poscar":
                result = load_poscar_text(content, filename=filename)
            elif stype == "res":
                result = load_res_text(content, filename=filename)
            elif stype == "xyz":
                result = load_xyz_text(content, filename=filename)
            else:
                print(f"      Unknown type: {stype}, skipping")
                continue

            if "error" in result:
                print(f"      ERROR: {result['error']}")
                continue

            # Validate
            fmt = "cif" if stype == "cif" else "poscar"
            if stype in ("cif", "poscar"):
                validation = validate_structure(content, fmt=fmt)
                result["validation"] = validation
                if not validation.get("valid", False):
                    print(f"      VALIDATION ISSUES: {validation.get('checks', {})}")

            result["paper_id"] = paper_id
            result["source_file"] = sraw.get("source", "")
            result["source_type"] = stype
            all_results.append(result)

            # Step 4: Export to CIF
            if "error" not in result and result.get("composition"):
                out_name = f"{paper_id}_{result['composition']}_{i}"
                # Re-export as CIF for uniformity
                if stype == "cif":
                    out_path = output / f"{out_name}.cif"
                    out_path.write_text(content)
                elif stype == "poscar":
                    out_path = output / f"{out_name}.vasp"
                    out_path.write_text(content)
                    # Also export as CIF via pymatgen
                    try:
                        from pymatgen.core import Structure
                        s = Structure.from_str(content, fmt="poscar")
                        cif_path = output / f"{out_name}.cif"
                        s.to(filename=str(cif_path))
                    except Exception:
                        pass
                print(f"      Exported: {out_name}")

    # Write summary CSV
    csv_path = output / "summary.csv"
    if all_results:
        fieldnames = [
            "paper_id", "composition", "space_group", "space_group_number",
            "lattice_a", "lattice_b", "lattice_c",
            "alpha", "beta", "gamma",
            "n_atoms", "source_type", "source_file", "valid"
        ]
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for r in all_results:
                row = {
                    "paper_id": r.get("paper_id", ""),
                    "composition": r.get("composition", ""),
                    "space_group": r.get("space_group", ""),
                    "space_group_number": r.get("space_group_number", ""),
                    "lattice_a": r.get("lattice", {}).get("a", "") if isinstance(r.get("lattice"), dict) else "",
                    "lattice_b": r.get("lattice", {}).get("b", "") if isinstance(r.get("lattice"), dict) else "",
                    "lattice_c": r.get("lattice", {}).get("c", "") if isinstance(r.get("lattice"), dict) else "",
                    "alpha": r.get("lattice", {}).get("alpha", "") if isinstance(r.get("lattice"), dict) else "",
                    "beta": r.get("lattice", {}).get("beta", "") if isinstance(r.get("lattice"), dict) else "",
                    "gamma": r.get("lattice", {}).get("gamma", "") if isinstance(r.get("lattice"), dict) else "",
                    "n_atoms": r.get("n_atoms", ""),
                    "source_type": r.get("source_type", ""),
                    "source_file": r.get("source_file", ""),
                    "valid": r.get("validation", {}).get("valid", "N/A"),
                }
                writer.writerow(row)
        print(f"\n[4/4] Summary CSV written: {csv_path}")
    else:
        print(f"\n[4/4] No structures extracted. CSV not written.")

    print(f"\nDone. {len(all_results)} structure(s) processed from {len(papers)} paper(s).")
    return all_results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ARGENT MVP Pipeline")
    parser.add_argument("--library", default="data/library/",
                        help="Path to local literature library")
    parser.add_argument("--output", default="data/structures/",
                        help="Output directory for structures and CSV")
    parser.add_argument("--screen", action="store_true",
                        help="Enable LLM screening (requires API key)")
    args = parser.parse_args()

    run_pipeline(args.library, args.output, do_screen=args.screen)
