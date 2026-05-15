"""
HP Structure Build MCP Server
===============================
Handles structure construction, validation, and export.
Loads CIF/POSCAR text, validates symmetry/stoichiometry/bond lengths,
and exports to standard formats.
"""

import json
from io import StringIO
from pathlib import Path
from typing import Optional

import numpy as np
import spglib
from ase import Atoms
from ase.io import read as ase_read
from pymatgen.core import Structure, Lattice
from pymatgen.io.ase import AseAtomsAdaptor
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

try:
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("hp_structure_build", host="127.0.0.1", port=50003)
except ImportError:
    class _FakeMCP:
        @staticmethod
        def tool():
            def decorator(func):
                return func
            return decorator
    mcp = _FakeMCP()

DATA_DIR = Path(__file__).parent.parent / "data"
STRUCTURES_DIR = DATA_DIR / "structures"
STRUCTURES_DIR.mkdir(parents=True, exist_ok=True)


@mcp.tool()
def load_cif_text(cif_text: str, filename: Optional[str] = None) -> dict:
    """
    Parse CIF text into a structure and return summary.

    Args:
        cif_text: CIF format text content.
        filename: Optional filename for saving.

    Returns:
        Structure summary dict with composition, space_group, lattice params, n_atoms.
    """
    try:
        structure = Structure.from_str(cif_text, fmt="cif")
        return _structure_summary(structure, source_type="cif", filename=filename)
    except Exception as e:
        return {"error": f"Failed to parse CIF: {str(e)}", "raw_preview": cif_text[:500]}


@mcp.tool()
def load_poscar_text(poscar_text: str, filename: Optional[str] = None) -> dict:
    """
    Parse POSCAR/VASP text into a structure and return summary.

    Args:
        poscar_text: POSCAR format text content.
        filename: Optional filename for saving.

    Returns:
        Structure summary dict.
    """
    try:
        structure = Structure.from_str(poscar_text, fmt="poscar")
        return _structure_summary(structure, source_type="poscar", filename=filename)
    except Exception as e:
        return {"error": f"Failed to parse POSCAR: {str(e)}", "raw_preview": poscar_text[:500]}


@mcp.tool()
def load_res_text(res_text: str, filename: Optional[str] = None) -> dict:
    """
    Parse SHELX .res text (common in AIRSS) into a structure.

    Args:
        res_text: .res format text content.
        filename: Optional filename for saving.

    Returns:
        Structure summary dict.
    """
    try:
        from io import StringIO
        atoms = ase_read(StringIO(res_text), format="res")
        structure = AseAtomsAdaptor.get_structure(atoms)
        return _structure_summary(structure, source_type="res", filename=filename)
    except Exception as e:
        return {"error": f"Failed to parse .res: {str(e)}", "raw_preview": res_text[:500]}


@mcp.tool()
def load_xyz_text(xyz_text: str, filename: Optional[str] = None) -> dict:
    """
    Parse .xyz text into a structure. Note: .xyz often lacks cell info,
    so this may produce a molecule rather than a periodic structure.

    Args:
        xyz_text: XYZ format text content.
        filename: Optional filename for saving.

    Returns:
        Structure summary dict (may flag as non-periodic).
    """
    try:
        atoms = ase_read(StringIO(xyz_text), format="xyz")
        if atoms.cell is None or atoms.cell.volume < 1e-6:
            return {
                "warning": "No cell information in .xyz file — non-periodic structure",
                "n_atoms": len(atoms),
                "species": list(set(atoms.get_chemical_symbols())),
                "source_type": "xyz",
            }
        structure = AseAtomsAdaptor.get_structure(atoms)
        return _structure_summary(structure, source_type="xyz", filename=filename)
    except Exception as e:
        return {"error": f"Failed to parse .xyz: {str(e)}", "raw_preview": xyz_text[:500]}


@mcp.tool()
def build_from_wyckoff(
    space_group: str | int,
    lattice_a: float,
    lattice_b: float,
    lattice_c: float,
    alpha: float,
    beta: float,
    gamma: float,
    species: list[str],
    coords: list[list[float]],
    origin_choice: int = 1,
) -> dict:
    """
    Build a structure from space group + lattice + Wyckoff/fractional coordinates.

    Args:
        space_group: Space group symbol (e.g. "Fm-3m") or IT number (e.g. 225).
        lattice_a/b/c: Lattice parameters in Angstrom.
        alpha/beta/gamma: Lattice angles in degrees.
        species: List of element symbols for each site.
        coords: List of fractional coordinates [[x,y,z], ...].
        origin_choice: Origin choice for ambiguous space groups (1 or 2).

    Returns:
        Structure summary dict.
    """
    try:
        sg = int(space_group) if str(space_group).isdigit() else space_group
        lattice = Lattice.from_parameters(lattice_a, lattice_b, lattice_c, alpha, beta, gamma)
        structure = Structure.from_spacegroup(
            sg, lattice, species, coords
        )
        return _structure_summary(structure, source_type="wyckoff")
    except Exception as e:
        return {"error": f"Failed to build from Wyckoff: {str(e)}"}


@mcp.tool()
def validate_structure(
    cif_or_poscar_text: str,
    fmt: str = "cif",
    expected_composition: Optional[str] = None,
    expected_space_group: Optional[str] = None,
) -> dict:
    """
    Validate a structure: check symmetry consistency, stoichiometry, and bond lengths.

    Args:
        cif_or_poscar_text: Structure text in CIF or POSCAR format.
        fmt: Format of input ("cif" or "poscar").
        expected_composition: Expected composition formula (e.g. "LaH10").
        expected_space_group: Expected space group symbol or number.

    Returns:
        Validation report dict with pass/fail for each check.
    """
    try:
        structure = Structure.from_str(cif_or_poscar_text, fmt=fmt)
    except Exception as e:
        return {"valid": False, "error": f"Cannot parse structure: {e}"}

    report = {"valid": True, "checks": {}}

    # 1. Symmetry check
    try:
        analyzer = SpacegroupAnalyzer(structure, symprec=0.1)
        detected_sg = analyzer.get_space_group_symbol()
        detected_sg_number = analyzer.get_space_group_number()
        report["checks"]["symmetry"] = {
            "detected_space_group": detected_sg,
            "detected_sg_number": detected_sg_number,
            "pass": True,
        }
        if expected_space_group:
            exp = str(expected_space_group)
            match = (exp == detected_sg or exp == str(detected_sg_number))
            report["checks"]["symmetry"]["expected"] = exp
            report["checks"]["symmetry"]["pass"] = match
            if not match:
                report["valid"] = False
    except Exception as e:
        report["checks"]["symmetry"] = {"error": str(e), "pass": False}
        report["valid"] = False

    # 2. Stoichiometry check
    if expected_composition:
        from pymatgen.core import Composition
        try:
            expected_comp = Composition(expected_composition).reduced_composition
            actual_comp = structure.composition.reduced_composition
            stoich_match = expected_comp == actual_comp
            report["checks"]["stoichiometry"] = {
                "expected": str(expected_comp),
                "actual": str(actual_comp),
                "pass": stoich_match,
            }
            if not stoich_match:
                report["valid"] = False
        except Exception as e:
            report["checks"]["stoichiometry"] = {"error": str(e), "pass": False}

    # 3. Bond length check
    try:
        min_dist = _get_min_distance(structure)
        reasonable = min_dist > 0.5  # Å — anything below 0.5 is unphysical
        report["checks"]["bond_length"] = {
            "min_distance_angstrom": round(min_dist, 3),
            "pass": reasonable,
        }
        if not reasonable:
            report["valid"] = False
    except Exception as e:
        report["checks"]["bond_length"] = {"error": str(e), "pass": False}

    return report


@mcp.tool()
def export_structure(
    cif_or_poscar_text: str,
    fmt_in: str = "cif",
    fmt_out: str = "cif",
    output_name: Optional[str] = None,
) -> dict:
    """
    Export a structure to a file in the specified format.

    Args:
        cif_or_poscar_text: Input structure text.
        fmt_in: Input format ("cif" or "poscar").
        fmt_out: Output format ("cif", "poscar", "vasp", "xyz").
        output_name: Output filename (without extension). Auto-generated if None.

    Returns:
        {file_path, format, composition}
    """
    try:
        structure = Structure.from_str(cif_or_poscar_text, fmt=fmt_in)
    except Exception as e:
        return {"error": f"Cannot parse input: {e}"}

    ext_map = {"cif": ".cif", "poscar": ".vasp", "vasp": ".vasp", "xyz": ".xyz"}
    ext = ext_map.get(fmt_out, ".cif")

    if not output_name:
        comp = structure.composition.reduced_formula
        output_name = f"{comp}"

    out_path = STRUCTURES_DIR / f"{output_name}{ext}"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    structure.to(filename=str(out_path), fmt=fmt_out if fmt_out != "vasp" else "poscar")

    return {
        "file_path": str(out_path),
        "format": fmt_out,
        "composition": structure.composition.reduced_formula,
        "n_atoms": len(structure),
    }


# ─── Helpers ───────────────────────────────────────────────────────────────────

def _structure_summary(structure: Structure, source_type: str, filename: Optional[str] = None) -> dict:
    """Generate a summary dict for a parsed structure."""
    try:
        analyzer = SpacegroupAnalyzer(structure, symprec=0.1)
        sg_symbol = analyzer.get_space_group_symbol()
        sg_number = analyzer.get_space_group_number()
    except Exception:
        sg_symbol = "unknown"
        sg_number = None

    lattice = structure.lattice
    summary = {
        "composition": structure.composition.reduced_formula,
        "n_atoms": len(structure),
        "space_group": sg_symbol,
        "space_group_number": sg_number,
        "lattice": {
            "a": round(lattice.a, 4),
            "b": round(lattice.b, 4),
            "c": round(lattice.c, 4),
            "alpha": round(lattice.alpha, 2),
            "beta": round(lattice.beta, 2),
            "gamma": round(lattice.gamma, 2),
            "volume": round(lattice.volume, 2),
        },
        "species": list(dict.fromkeys(str(s) for s in structure.species)),
        "source_type": source_type,
    }
    if filename:
        summary["filename"] = filename

    return summary


def _get_min_distance(structure: Structure) -> float:
    """Get minimum interatomic distance in a structure."""
    dist_matrix = structure.distance_matrix
    np.fill_diagonal(dist_matrix, np.inf)
    return float(np.min(dist_matrix))


if __name__ == "__main__":
    mcp.run(transport='sse')
