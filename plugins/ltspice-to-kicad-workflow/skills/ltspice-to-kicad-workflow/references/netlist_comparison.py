"""Template: KiCad-vs-LTspice structural netlist cross-check.

Adapt the three maps below for each project:

  EXPECTED_ASC_TO_KICAD  - ASC InstName -> KiCad reference
  EXPECTED_NETS          - KiCad net name -> set of component refs that
                           should be members of that net at minimum
  KICAD_ONLY_REFS        - refs that exist in KiCad but not in the ASC
                           (input connectors, test points, protection)

Run
---
    python netlist_comparison.py path/to/source.asc path/to/schematic.net

Exit code 0 = clean, 1 = at least one mismatch.

Why this exists
---------------
LTspice's behavioral re-run (`.tran` + `.meas`) only proves the *values*
work, not that the KiCad net topology matches the ASC. This script
covers the structural side. Together they catch both classes of
regression.

Why we hard-code expected nets instead of parsing the ASC
---------------------------------------------------------
Walking ASC wires geometrically requires the LTspice symbol library's
per-symbol pin offsets, which aren't reliably shipped with project
files. A hard-coded table is shorter, less wrong, and honest about
what's being asserted.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

# -- 1. ASC instance name -> KiCad reference designator -----------------------
# Mirror the ASC_REF property on each KiCad symbol. ASC instances that get
# dropped on the PCB (e.g. simulation-only `Rload`) are intentionally absent.
EXPECTED_ASC_TO_KICAD: dict[str, str] = {
    # "C8064_IN":      "C1",
    # "R8064_RT":      "R1",
    # "V1":            "J1",   # voltage source -> input connector
}

# -- 2. Expected KiCad net memberships ----------------------------------------
# Use the KiCad-side net names (no leading "/"). Each set lists the component
# references that must appear on the net. Extra members in KICAD_ONLY_REFS are
# tolerated.
EXPECTED_NETS: dict[str, set[str]] = {
    # "IN48":  {"F1", "D1", "C8", "C1", "U1"},
    # "GND":   {"C1", "C2", "U1", "U2", ...},
}

# -- 3. KiCad-only refs --------------------------------------------------------
# Connectors, test points, protection parts that the ASC doesn't model.
KICAD_ONLY_REFS: set[str] = {
    # "F1", "D1", "C8", "J2", "J3",
    # "TP1", "TP2", ...
}


def parse_asc_instances(asc_path: Path) -> set[str]:
    """Extract LTspice SYMATTR InstName values from the source ASC."""
    instances: set[str] = set()
    for line in asc_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(r"SYMATTR\s+InstName\s+(\S+)", line)
        if m:
            instances.add(m.group(1))
    return instances


def parse_kicad_nets(net_path: Path) -> dict[str, set[str]]:
    """Return {kicad_net_name: {kicad_ref}} parsed from a KiCad .net file."""
    nets: dict[str, set[str]] = defaultdict(set)
    text = net_path.read_text(encoding="utf-8", errors="ignore")
    for net_block in re.finditer(
        r"\(net\s+\(code\s+\"\d+\"\)\s+\(name\s+\"([^\"]+)\"\).*?(?=\(net\s+\(code|\)\s*\)\s*\Z)",
        text,
        re.DOTALL,
    ):
        net_name = net_block.group(1).lstrip("/")
        body = net_block.group(0)
        for ref_m in re.finditer(r"\(ref\s+\"([^\"]+)\"\)", body):
            nets[net_name].add(ref_m.group(1))
    return dict(nets)


def parse_kicad_components(net_path: Path) -> set[str]:
    """Extract every (comp (ref "...")) at the top level of the netlist."""
    text = net_path.read_text(encoding="utf-8", errors="ignore")
    return {m.group(1) for m in re.finditer(r"\(comp\s+\(ref\s+\"([^\"]+)\"\)", text)}


def compare(asc_instances: set[str], kicad_nets: dict[str, set[str]],
            kicad_components: set[str]) -> int:
    print("=" * 70)
    print(" Component coverage check (ASC instance -> KiCad reference)")
    print("=" * 70)
    coverage_fail = 0
    for asc_name, kicad_ref in sorted(EXPECTED_ASC_TO_KICAD.items()):
        if asc_name not in asc_instances:
            print(f"  [SKIP] ASC has no instance '{asc_name}' (renamed?)")
            continue
        if kicad_ref in kicad_components:
            print(f"  [OK]   {asc_name:14s} -> {kicad_ref}")
        else:
            print(f"  [FAIL] {asc_name:14s} -> {kicad_ref} NOT FOUND in KiCad")
            coverage_fail += 1

    dropped = asc_instances - set(EXPECTED_ASC_TO_KICAD)
    if dropped:
        print()
        print(f"  ASC instances intentionally not mapped: {sorted(dropped)}")

    print()
    print("=" * 70)
    print(" Net membership check")
    print("=" * 70)
    net_fail = 0
    for net_name, expected_refs in sorted(EXPECTED_NETS.items()):
        actual_refs = kicad_nets.get(net_name, set())
        missing = expected_refs - actual_refs
        unexpected = actual_refs - expected_refs - KICAD_ONLY_REFS
        status = "OK" if not missing else "FAIL"
        if missing:
            net_fail += 1
        print(f"  [{status}] {net_name}")
        print(f"        expected: {sorted(expected_refs)}")
        print(f"        actual:   {sorted(actual_refs)}")
        if missing:
            print(f"        MISSING:  {sorted(missing)}")
        if unexpected:
            print(f"        EXTRA:    {sorted(unexpected)} "
                  "(not expected from ASC; may be intentional KiCad addition)")

    print()
    print("=" * 70)
    total_fail = coverage_fail + net_fail
    print(f" Result: {coverage_fail} missing-component failure(s), "
          f"{net_fail} net-membership failure(s)")
    print("=" * 70)
    return 0 if total_fail == 0 else 1


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: netlist_comparison.py <source.asc> <schematic.net>",
              file=sys.stderr)
        return 2
    asc_path, net_path = Path(argv[1]), Path(argv[2])
    if not asc_path.exists():
        print(f"ASC not found: {asc_path}", file=sys.stderr)
        return 2
    if not net_path.exists():
        print(f"netlist not found: {net_path}", file=sys.stderr)
        return 2
    return compare(
        parse_asc_instances(asc_path),
        parse_kicad_nets(net_path),
        parse_kicad_components(net_path),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv))
