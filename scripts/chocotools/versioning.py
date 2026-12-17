"""Version normalization and NuGet-style comparison.

Every helper here is a pure function. Vendor modules in ``sources/`` combine
them into a ``normalize(raw)`` for their own version strings.

Output form (``format``):
- leading zeros dropped per segment (``8.504.04.1`` -> ``8.504.4.1``);
- trailing ``.0`` segments beyond the third removed (``21.52.203.0`` -> ``21.52.203``);
- padded to at least 3 segments (``27`` -> ``27.0.0``);
- never more than 4 segments (raises ``VersionError``).

Comparison pads with zeros, so ``21.52.203.0`` equals ``21.52.203``.

5-part upstream versions (NuGet allows 4)
-----------------------------------------
- Corretto (``corretto_tag``): ``A.B.C.D.E`` -> ``A.B.C.<D><E>``, the digits
  joined (``21.0.12.12.1`` -> ``21.0.12.121``, ``21.0.13.0.10`` -> ``21.0.13.10``).
  Published versions depend on it. A tag with ``D >= 1`` and ``E >= 10`` fails,
  because joining is ambiguous there (``1.10`` and ``11.0`` both give ``110``).
- Liberica, SapMachine, OpenJDK (``jdk_five_part``): ``A.B.C.P.E`` ->
  ``A.B.C.(P*100+E)`` (``21.0.13.0.2`` -> ``21.0.13.2``, ``21.0.13.1.1`` ->
  ``21.0.13.101``); ``E >= 100`` fails. A 4-part ``A.B.C.D`` is read as
  ``A.B.C.D.0`` (JEP 322 orders them equal), so ``25.0.5.1`` -> ``25.0.5.100``
  sorts above ``25.0.5.0.3`` -> ``25.0.5.3``, as it does upstream.
- The vendor ``normalize`` and the ``_URL_RULES`` entry use the same mapping,
  so ``validate`` compares the URL in the form sync writes.
- ``sync`` fails a package whose mapped version equals the repo version while
  its download URL differs from the install script's, so a mapping collision
  (or a rebuilt upstream build) is never reported as up-to-date.

Package fix versions (``package_fix = N`` in ``packages.toml``, 1 <= N <= 99)
------------------------------------------------------------------------------
Needed when a version can never be pushed again (Chocolatey rejected it, and
rejected versions cannot be modified) but the upstream version has not moved.
Upstream already uses the 4th segment (Temurin ``21.0.12.1``), so the fix
follows Chocolatey's "add two zeroes" rule: the 4th segment becomes
``P * 100 + N``, where ``P`` is the upstream 4th segment (0 if absent).

For the ``jdk_five_part`` packages (``JDK_FIVE_PART_VENDORS``: Liberica 11+,
SapMachine, OpenJDK) the mapping already reserves the two low digits of the
4th segment for the vendor's 5th part, so the fix is added instead
(``A.B.C.(P*100+E+N)``, ``fix_factor`` 1): ``25.0.5.1`` -> ``25.0.5.100``,
with fix 1 ``25.0.5.101``; a respin ``25.0.5.1.1`` -> ``25.0.5.102``; the next
patch ``25.0.5.2`` -> ``25.0.5.201``. Liberica 8 (``8u<update>+<build>``)
keeps factor 100, because its 4th segment is the build (``8.0.514.5`` + 1 ->
``8.0.514.501``; ``+1`` would give ``8.0.514.6``, the next build).

The fix is declared for one line with ``package_fix_line = "A.B.C"``. While
it is set, *every* upstream version on that line keeps the two-digit suffix,
so a later upstream respin still sorts above the fix:

=========================  =======================  ============================
upstream                   package_fix = 1          why it is safe
=========================  =======================  ============================
``21.0.12.1`` (rejected)   ``21.0.12.101``          ``101 > 1``
``21.0.12.2`` (respin)     ``21.0.12.201``          ``201 > 101``
``21.0.13`` (next update)  ``21.0.13`` (fix cleared) ``13 > 12`` in the 3rd segment
``8.504.1`` (Temurin 8)    ``8.504.1.1``            ``8.504.1.1 > 8.504.1``
``25.0.4.10.1`` Corretto   ``25.0.4.10101``         ``10101 > 101``; respin ``.10.2`` -> ``10201``
``25.0.5.1`` SapMachine    ``25.0.5.101``           mapped ``25.0.5.100`` + 1 (factor 1)
``25.0.5.1.1`` (respin)    ``25.0.5.102``           ``102 > 101``
``25.0.5.2`` (patch)       ``25.0.5.201``           ``201 > 102``
=========================  =======================  ============================

``sync`` clears ``package_fix`` and ``package_fix_line`` from the manifest,
in the same run that writes the new version, as soon as upstream is on
another ``A.B.C`` than ``package_fix_line`` (see ``target_version``). Nobody
needs to remove them by hand. If the nuspec ends up on another line while the
fix is still set, ``validate`` reports the fix as stale instead of applying it.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable

__all__ = [
    "VersionError",
    "parse",
    "format",
    "compare_nuget",
    "equal",
    "is_valid",
    "strip_v",
    "strip_final",
    "strip_ga",
    "strip_windows_n",
    "strip_build",
    "join_parts",
    "corretto_tag",
    "jdk_five_part",
    "FIVE_PART_FACTOR",
    "graalvm_tag",
    "FIX_FACTOR",
    "MAX_SEGMENT",
    "JDK_FIVE_PART_VENDORS",
    "fix_factor",
    "apply_package_fix",
    "strip_package_fix",
    "same_line",
    "target_version",
    "url_version",
]

MAX_PARTS = 4
FIX_FACTOR = 100
MAX_PACKAGE_FIX = FIX_FACTOR - 1
FIVE_PART_FACTOR = 100  # jdk_five_part: A.B.C.P.E -> A.B.C.(P*100+E)
MAX_SEGMENT = 2**31 - 1  # NuGet / System.Version part limit
# vendors whose normalize and URL rule use jdk_five_part (Liberica 8 uses 8u<update>+<build>)
JDK_FIVE_PART_VENDORS = frozenset({"liberica", "sapmachine", "openjdk"})
_NUMERIC = re.compile(r"^\d+(\.\d+)*$")


class VersionError(ValueError):
    """Raised for a version string that cannot be used as a package version."""


def parse(version: str) -> tuple[int, ...]:
    """Parse a dotted numeric version into integers (1 to 4 parts)."""
    if version is None:
        raise VersionError("version is missing")
    text = version.strip()
    if not text:
        raise VersionError("version is empty")
    if not _NUMERIC.match(text):
        raise VersionError(f"not a numeric dotted version: {version!r}")
    parts = tuple(int(p) for p in text.split("."))
    if len(parts) > MAX_PARTS:
        raise VersionError(f"more than {MAX_PARTS} parts: {version!r}")
    return parts


def is_valid(version: str) -> bool:
    """True if ``version`` parses as a 1-4 part numeric NuGet version."""
    try:
        parse(version)
    except VersionError:
        return False
    return True


def format(version: str | Iterable[int]) -> str:  # noqa: A001 - module API name
    """Return the NuGet-normalized form used for nuspec ``<version>``."""
    if isinstance(version, str):
        text = version.strip()
        if not text or not _NUMERIC.match(text):
            raise VersionError(f"not a numeric dotted version: {version!r}")
        parts = [int(p) for p in text.split(".")]
    else:
        parts = [int(p) for p in version]
        if not parts:
            raise VersionError("version is empty")
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    if len(parts) > MAX_PARTS:
        raise VersionError(f"more than {MAX_PARTS} parts: {'.'.join(map(str, parts))}")
    while len(parts) < 3:
        parts.append(0)
    return ".".join(str(p) for p in parts)


def _key(version: str) -> tuple[int, ...]:
    parts = list(parse(version))
    parts += [0] * (MAX_PARTS - len(parts))
    return tuple(parts)


def compare_nuget(a: str, b: str) -> int:
    """Return -1, 0 or 1 comparing two versions, zero-padded to 4 parts."""
    ka, kb = _key(a), _key(b)
    return (ka > kb) - (ka < kb)


def equal(a: str, b: str) -> bool:
    """True if ``a`` and ``b`` are the same version (trailing zeros ignored)."""
    return compare_nuget(a, b) == 0


def strip_v(text: str) -> str:
    """``v1.0.6`` -> ``1.0.6``."""
    return text[1:] if text[:1] in ("v", "V") and text[1:2].isdigit() else text


def strip_final(text: str) -> str:
    """``41.0.1.Final`` -> ``41.0.1``."""
    return re.sub(r"\.Final$", "", text)


def strip_ga(text: str) -> str:
    """``9.1.2-ga`` -> ``9.1.2``."""
    return re.sub(r"-ga$", "", text)


def strip_windows_n(text: str) -> str:
    """``2.56.0.windows.1`` -> ``2.56.0``."""
    return re.sub(r"\.windows\.\d+$", "", text)


def strip_build(text: str) -> str:
    """Strip a ``+N`` build suffix: ``21.0.12.1+1`` -> ``21.0.12.1``."""
    return re.sub(r"\+\d+$", "", text)


def join_parts(parts: Iterable[int | str]) -> str:
    """Join an Azul-style version array: ``[21, 52, 203, 0]`` -> ``21.52.203.0``."""
    items = [str(int(p)) for p in parts]
    if not items:
        raise VersionError("empty version array")
    return ".".join(items)


def corretto_tag(tag: str) -> str:
    """Map a Corretto tag to a package version.

    5 parts ``A.B.C.D.E`` become ``A.B.C.<D><E>``, the digits of ``int(D)`` and
    ``int(E)`` joined (published Corretto versions depend on this mapping):

    - old-style tags: ``21.0.12.12.1`` -> ``21.0.12.121``, ``25.0.4.10.1`` -> ``25.0.4.101``
    - new-style tags (``D`` is 0): ``21.0.13.0.10`` -> ``21.0.13.10``, ``11.0.33.0.9`` -> ``11.0.33.9``

    4-part tags (Corretto 8, e.g. ``8.504.04.1``) are kept as-is. Leading zeros
    are dropped by ``format``.

    Fails closed (``VersionError``) on a 5-part tag with ``D >= 1`` and ``E >= 10``:
    joining is ambiguous there (``21.0.13.1.10`` and ``21.0.13.11.0`` both give
    ``110``; ``11.0.9.9.10`` gives ``910``, above ``11.0.9.10.1`` = ``101``).
    """
    parts = tag.strip().split(".")
    if not all(p.isdigit() for p in parts):
        raise VersionError(f"unexpected Corretto tag: {tag!r}")
    if len(parts) == 5:
        d, e = int(parts[3]), int(parts[4])
        if d >= 1 and e >= 10:
            raise VersionError(
                f"ambiguous Corretto tag {tag!r}: joining 4th part {d} and two-digit 5th part {e} "
                f"into {d}{e} can collide with or sort out of order against other tags"
            )
        parts = parts[:3] + [f"{d}{e}"]
    elif len(parts) != 4:
        raise VersionError(f"unexpected Corretto tag: {tag!r}")
    return format(".".join(parts))


def jdk_five_part(version: str) -> str:
    """Map a Liberica, SapMachine or OpenJDK version of up to 5 parts to a package version.

    5 parts ``A.B.C.P.E`` become ``A.B.C.(P*100+E)``, i.e. ``P`` and ``E`` joined
    with ``E`` written as two digits, so the order holds for any ``E`` up to 99.
    4 parts ``A.B.C.D`` are read as ``A.B.C.D.0`` (JEP 322: the same version,
    written without the trailing zero), so they become ``A.B.C.(D*100)``:

    ====================  ==================  =============================================
    upstream              package version     note
    ====================  ==================  =============================================
    ``21.0.13.0.2``       ``21.0.13.2``       Liberica/SapMachine 21, Oct 2026
    ``27.0.1.0.3``        ``27.0.1.3``        OpenJDK 27 respin; ``27.0.1.0.2`` -> ``27.0.1.2``
    ``21.0.10.0.1``       ``21.0.10.1``       SapMachine 21, Feb 2026
    ``25.0.5.1``          ``25.0.5.100``      JDK patch after ``25.0.5.0.3`` -> ``25.0.5.3``
    ``27.0.1.1``          ``27.0.1.100``      OpenJDK 27, Nov 2026
    ``26.0.2.1``          ``26.0.2.100``      OpenJDK 26
    ``21.0.13.1.1``       ``21.0.13.101``     ``P`` = 1: ``1`` + ``01``, above ``21.0.13.1``
    ``21.0.13``           ``21.0.13``         3 parts unchanged (``27`` -> ``27.0.0``)
    ``21.0.13.0.100``     ``VersionError``    ``E`` >= 100 cannot be written in two digits
    ``21.0.13.21474836``  ``VersionError``    ``D*100`` (plus a package fix) exceeds int32
    ====================  ==================  =============================================

    So the package order equals the upstream (JEP 322) order. Non-numeric parts
    or more than 5 parts raise ``VersionError``.
    """
    text = version.strip() if isinstance(version, str) else ""
    if not text or not _NUMERIC.match(text):
        raise VersionError(f"not a numeric dotted version: {version!r}")
    parts = [int(p) for p in text.split(".")]
    if len(parts) > MAX_PARTS + 1:
        raise VersionError(f"more than {MAX_PARTS + 1} parts: {version!r}")
    if len(parts) >= MAX_PARTS:
        p, e = parts[3], (parts[4] if len(parts) == MAX_PARTS + 1 else 0)
        if e >= FIVE_PART_FACTOR:
            raise VersionError(f"5th part {e} of {version!r} is {FIVE_PART_FACTOR} or more; "
                               f"A.B.C.P.E -> A.B.C.(P*{FIVE_PART_FACTOR}+E) needs E <= {FIVE_PART_FACTOR - 1}")
        if p * FIVE_PART_FACTOR + e > MAX_SEGMENT - MAX_PACKAGE_FIX:
            raise VersionError(f"4th part {p} of {version!r} is too large for A.B.C.(P*{FIVE_PART_FACTOR}+E)")
        parts = parts[:3] + [p * FIVE_PART_FACTOR + e]
    return format(parts)


# ----- package fix versions --------------------------------------------------


def _check_fix(fix: int) -> None:
    if isinstance(fix, bool) or not isinstance(fix, int) or not 1 <= fix <= MAX_PACKAGE_FIX:
        raise VersionError(f"package_fix must be an integer 1-{MAX_PACKAGE_FIX}, got {fix!r}")


def _four(version: str) -> list[int]:
    parts = list(parse(version))
    return parts + [0] * (MAX_PARTS - len(parts))


def fix_factor(vendor: str, major: int | None) -> int:
    """The factor ``package_fix`` multiplies the upstream 4th segment by.

    1 for the ``jdk_five_part`` packages (``JDK_FIVE_PART_VENDORS``) except
    Liberica 8, whose 4th segment is the build: their mapped 4th segment
    already holds the vendor's 5th part in its two low digits, so the fix is
    added (``25.0.5.100`` + 1 -> ``25.0.5.101``). ``FIX_FACTOR`` (100) for every
    other vendor (Temurin ``21.0.12.1`` + 1 -> ``21.0.12.101``).
    """
    if vendor in JDK_FIVE_PART_VENDORS and not (vendor == "liberica" and major == 8):
        return 1
    return FIX_FACTOR


def apply_package_fix(upstream: str, fix: int, factor: int = FIX_FACTOR) -> str:
    """``A.B.C[.P]`` + fix ``N`` -> ``A.B.C.(P*factor+N)``.

    Factor 100: ``21.0.12.1`` + 1 -> ``21.0.12.101``; ``8.504.1`` + 1 -> ``8.504.1.1``.
    Factor 1 (``fix_factor``): ``25.0.5.100`` + 1 -> ``25.0.5.101``.
    """
    _check_fix(fix)
    parts = _four(upstream)
    parts[3] = parts[3] * factor + fix
    if parts[3] > MAX_SEGMENT:
        raise VersionError(f"package fix {fix} of {upstream} makes the 4th segment larger than {MAX_SEGMENT}")
    return format(parts)


def strip_package_fix(version: str, fix: int, factor: int = FIX_FACTOR) -> str:
    """Inverse of ``apply_package_fix``: ``21.0.12.101`` (fix 1) -> ``21.0.12.1``;
    with factor 1, ``25.0.5.101`` (fix 1) -> ``25.0.5.100``.

    Raises ``VersionError`` if the version cannot carry the fix (4th segment
    not ending in the fix digits for factor 100, or below the fix for factor 1).
    """
    _check_fix(fix)
    parts = _four(version)
    if parts[3] < fix or (parts[3] - fix) % factor:
        hint = f" (4th segment must end in {fix:02d})" if factor == FIX_FACTOR else ""
        raise VersionError(f"version {version} does not carry package fix {fix}{hint}")
    parts[3] = (parts[3] - fix) // factor
    return format(parts)


def same_line(a: str, b: str) -> bool:
    """True if ``a`` and ``b`` share the first three segments (``A.B.C``)."""
    return _four(a)[:3] == _four(b)[:3]


def target_version(upstream: str, fix: int | None, line: str | None,
                   factor: int = FIX_FACTOR) -> tuple[str, bool]:
    """The version sync should hold for ``upstream``, and whether ``package_fix`` still applies.

    ``line`` is ``package_fix_line``, the ``A.B.C`` the fix was declared for.
    The repo's current version plays no part, so a nuspec that reached a new
    line while the fix was still set (hand edit, or a failed manifest write)
    never gets the fix carried over.

    - no fix: ``(upstream, False)``
    - fix set and ``upstream`` is on ``line``: ``(apply_package_fix(upstream, fix, factor), True)``;
      ``factor`` is ``fix_factor(vendor, major)``
    - fix set and ``upstream`` is on another ``A.B.C``: ``(upstream, False)``;
      the caller clears ``package_fix`` and ``package_fix_line`` from the manifest.
    """
    if not fix:
        return upstream, False
    if not line:
        raise VersionError("package_fix is set without package_fix_line")
    if not same_line(upstream, line):
        return upstream, False
    return apply_package_fix(upstream, fix, factor), True


# ----- version carried by a download URL ------------------------------------------

_V = r"(\d+(?:\.\d+)*)"


def graalvm_tag(m: re.Match) -> str:
    """Package version of a GraalVM CE ``graal-`` release URL (tag and asset name).

    The tag is ``<M>.<I>.<rest>`` and the asset ``graalvm-community-jdk-<M>i<I>-<M>.0.<rest>``:

    - ``graal-25.3.4.1``   / ``25i3-25.0.4.1``   -> ``25.3.4.1``
    - ``graal-25.4.4.1.1`` / ``25i4-25.0.4.1.1`` -> ``25.4.4.1``

    The package version is the tag's first four parts, so a 5th tag part (a
    GraalVM respin) is dropped. ``sources.graalvm.fetch`` takes the version
    from this rule too, so sync and the URL check agree. Tag and asset must
    describe the same build, otherwise ``VersionError``.
    """
    tag, major, iteration, asset = m[1], m[2], m[3], m[4]
    asset_parts = asset.split(".")
    if asset_parts[:2] != [major, "0"] or len(asset_parts) < 3:
        raise VersionError(f"GraalVM asset version {major}i{iteration}-{asset} is not {major}i{iteration}-{major}.0.<update>")
    if tag.split(".") != [major, iteration, *asset_parts[2:]]:
        raise VersionError(f"GraalVM tag graal-{tag} does not match asset {major}i{iteration}-{asset}")
    parts = tag.split(".")
    if len(parts) > MAX_PARTS + 1:
        raise VersionError(f"GraalVM tag graal-{tag} has more than {MAX_PARTS + 1} parts")
    return ".".join(parts[:MAX_PARTS])


# vendor -> [(regex on the URL-decoded URL, mapping of the match to a package version)]
# Each mapping mirrors that vendor's ``sources.<vendor>.normalize`` so the URL
# version is compared in the same form sync writes to the nuspec.
_URL_RULES = {
    "temurin": [
        # release tag jdk8u504-b01 -> 8.504.1 (8.<update>.<build>)
        (re.compile(r"/download/jdk8u(\d+)-b(\d+)/"), lambda m: f"8.{int(m[1])}.{int(m[2])}"),
        # release tag jdk-21.0.12.1+1 -> 21.0.12.1 (build dropped)
        (re.compile(rf"/download/jdk-{_V}\+\d+/"), lambda m: m[1]),
    ],
    # resources/<tag>/: 21.0.12.12.1 -> 21.0.12.121, 8.504.04.1 -> 8.504.4.1
    "corretto": [(re.compile(rf"/resources/{_V}/"), lambda m: corretto_tag(m[1]))],
    # the Zulu package version is the distro version (zulu21.52.203), not the JDK version
    "zulu": [(re.compile(rf"/zulu{_V}-ca-"), lambda m: m[1])],
    "liberica": [
        (re.compile(r"/download/8u(\d+)\+(\d+)/"), lambda m: f"8.0.{int(m[1])}.{int(m[2])}"),
        # 21.0.12.1+1 -> 21.0.12.100; 21.0.13.0.2+5 -> 21.0.13.2 (jdk_five_part)
        (re.compile(rf"/download/{_V}\+\d+/"), lambda m: jdk_five_part(m[1])),
    ],
    # sapmachine-21.0.12.1 -> 21.0.12.100; sapmachine-21.0.13.0.2 -> 21.0.13.2 (jdk_five_part)
    "sapmachine": [(re.compile(rf"/download/sapmachine-{_V}/"), lambda m: jdk_five_part(m[1]))],
    "graalvm": [
        # graal-<tag>/graalvm-community-jdk-<M>i<I>-<M>.0.<rest>_: see graalvm_tag
        (re.compile(rf"/download/graal-{_V}/graalvm-community-jdk-(\d+)i(\d+)-{_V}_"), graalvm_tag),
        # any other graal- tag must itself be a package version (1-4 parts)
        (re.compile(rf"/download/graal-{_V}/"), lambda m: m[1]),
        # jdk-21.0.2 for the old CE builds
        (re.compile(rf"/download/jdk-{_V}/"), lambda m: m[1]),
    ],
    # openjdk-27_windows -> 27.0.0, openjdk-26.0.2_windows -> 26.0.2, openjdk-27.0.1.0.3_windows -> 27.0.1.3,
    # openjdk-27.0.1.1_windows -> 27.0.1.100 (jdk_five_part)
    "openjdk": [(re.compile(rf"/openjdk-{_V}_windows"), lambda m: jdk_five_part(m[1]))],
    "jmc": [(re.compile(rf"/jmc-{_V}_windows"), lambda m: m[1])],
    "mvnd": [(re.compile(rf"/download/v?{_V}/maven-mvnd-"), lambda m: m[1])],
    "wildfly": [(re.compile(rf"/download/{_V}\.Final/"), lambda m: m[1])],
    "lmc": [(re.compile(rf"/lmc/{_V}/"), lambda m: m[1])],
}


def url_version(vendor: str, url: str) -> str:
    """The package version implied by a vendor download URL (normalized).

    Raises ``VersionError`` if the URL carries no version token for that vendor.
    """
    rules = _URL_RULES.get(vendor)
    if rules is None:
        raise VersionError(f"no URL version rule for vendor {vendor!r}")
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    for pattern, mapping in rules:
        m = pattern.search(path)
        if m:
            return format(mapping(m))
    raise VersionError(f"no {vendor} version token found in URL {url}")
