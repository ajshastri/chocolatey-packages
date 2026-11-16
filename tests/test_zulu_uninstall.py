"""Zulu per-major uninstall scripts, checked offline against the real Azul MSI product names.

The names below were read from the Property table of each MSI (sha256 equal to the
install script's checksum). Windows shows ProductName as the ARP DisplayName and
ProductVersion as DisplayVersion; the packages are matched with PowerShell
``-like``, translated here to ``fnmatch`` (case-insensitive, no ``[`` in the patterns).
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

import pytest

from chocotools import checks, installscript, manifest

REPO = Path(__file__).resolve().parents[1]

# major -> (ProductName, ProductVersion) of the MSI each package installs today
CURRENT = {
    8: ("Azul Zulu JDK 8.98.0.111 (8u512), 64-bit", "8.98.0.111"),
    11: ("Azul Zulu JDK 11.92.113 (11.0.33), 64-bit", "11.92.113"),
    17: ("Azul Zulu JDK 17.70.113 (17.0.21.0.3), 64-bit", "17.70.113"),
    21: ("Azul Zulu JDK 21.54.109 (21.0.13.0.3), 64-bit", "21.54.109"),
    25: ("Azul Zulu JDK 25.38.109 (25.0.5.0.3), 64-bit", "25.38.109"),
}
# the oldest MSI of each major in this repo's history, plus the frozen zulu7: same name format
HISTORICAL = {
    7: ("Azul Zulu JDK 7.56.0.11 (7u352), 64-bit", "7.56.0.11"),
    8: ("Azul Zulu JDK 8.70.0.23 (8u372), 64-bit", "8.70.0.23"),
    11: ("Azul Zulu JDK 11.64.19 (11.0.19), 64-bit", "11.64.19"),
    17: ("Azul Zulu JDK 17.42.19 (17.0.7), 64-bit", "17.42.19"),
    21: ("Azul Zulu JDK 21.28.85 (21), 64-bit", "21.28.85"),
    25: ("Azul Zulu JDK 25.28.85 (25), 64-bit", "25.28.85"),
}
FOLDERS = {8: "zulu-8", 11: "zulu-11", 17: "zulu-17", 21: "zulu-21", 25: "zulu-25"}


def like(value: str, pattern: str) -> bool:
    """PowerShell ``-like`` for patterns that only use ``*`` and ``?``."""
    return fnmatch.fnmatchcase(value.lower(), pattern.lower())


def script_values(folder: str) -> tuple[str, str]:
    data = (REPO / folder / "tools/chocolateyuninstall.ps1").read_bytes()
    (name,) = installscript.get_variable(data, "softwareName")
    (major,) = installscript.get_variable(data, "major")
    return name, major


@pytest.mark.parametrize("major", sorted(FOLDERS))
def test_pattern_matches_only_its_own_major(major):
    name, script_major = script_values(FOLDERS[major])
    assert script_major == str(major)
    for other, (product, version) in CURRENT.items():
        assert like(product, name) is (other == major), f"{name!r} vs {product!r}"
        assert like(version, f"{script_major}.*") is (other == major), f"{script_major}.* vs {version}"


@pytest.mark.parametrize("major", sorted(FOLDERS))
def test_pattern_matches_older_builds_of_its_major_only(major):
    name, script_major = script_values(FOLDERS[major])
    for other, (product, version) in HISTORICAL.items():
        assert like(product, name) is (other == major), f"{name!r} vs {product!r}"
        assert like(version, f"{script_major}.*") is (other == major)


@pytest.mark.parametrize("major", sorted(FOLDERS))
def test_old_stock_pattern_never_matched_azul_names(major):
    """Regression: the stock script's 'Zulu N*' is not a prefix of any Azul ProductName."""
    stock = f"Zulu {major}*"
    for product, _ in [*CURRENT.values(), *HISTORICAL.values()]:
        assert not like(product, stock)


@pytest.mark.parametrize("major", sorted(FOLDERS))
def test_pattern_equals_chocotools_expected_name(major):
    pkg = manifest.load(REPO).by_folder()[FOLDERS[major]]
    assert script_values(FOLDERS[major])[0] == checks.uninstall_display_name(pkg)


def test_every_non_frozen_zulu_package_is_covered():
    zulu = [p for p in manifest.load(REPO).packages if p.vendor == "zulu" and not p.frozen]
    assert sorted(p.folder for p in zulu) == sorted(["zulu", *FOLDERS.values()])
    for p in zulu:
        assert checks.requires_side_by_side_uninstall(p)
        assert (REPO / p.folder / checks.SKIP_AUTO_UNINSTALL).read_bytes() == b""


def test_scripts_share_one_template():
    """All Zulu uninstall scripts are the same file apart from the major."""
    template = (REPO / "zulu/tools/chocolateyuninstall.ps1").read_bytes()
    for major, folder in FOLDERS.items():
        data = (REPO / folder / "tools/chocolateyuninstall.ps1").read_bytes()
        expected = template.replace(b"Azul Zulu JDK 25.*, 64-bit", f"Azul Zulu JDK {major}.*, 64-bit".encode())
        expected = expected.replace(b"'25'", f"'{major}'".encode())
        assert data == expected
