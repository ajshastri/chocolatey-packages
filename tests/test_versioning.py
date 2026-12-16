from pathlib import Path

import pytest

from chocotools import sources, versioning
from chocotools.sources import SourceError, corretto, graalvm, jmc, liberica, mvnd, openjdk, sapmachine, temurin, wildfly, zulu


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("21.52.203.0", "21.52.203"),
        ("27", "27.0.0"),
        ("8.504.04.1", "8.504.4.1"),
        ("25.36.205", "25.36.205"),
        ("8.0.504", "8.0.504"),
        ("1.0", "1.0.0"),
        ("7.56.0.11", "7.56.0.11"),
    ],
)
def test_format(raw, expected):
    assert versioning.format(raw) == expected


def test_format_rejects_more_than_four_parts():
    with pytest.raises(versioning.VersionError):
        versioning.format("21.0.12.1.1")
    with pytest.raises(versioning.VersionError):
        versioning.parse("21.0.10.0.1")


def test_format_drops_trailing_zero_fifth_part_only_if_within_limit():
    assert versioning.format("21.0.12.0.0") == "21.0.12"


@pytest.mark.parametrize("bad", ["", "  ", "abc", "1..2", "1.2-beta", None])
def test_parse_rejects_bad(bad):
    with pytest.raises(versioning.VersionError):
        versioning.parse(bad)


def test_trailing_zero_equality_and_order():
    assert versioning.equal("21.52.203.0", "21.52.203")
    assert versioning.equal("8.502.07.1", "8.502.7.1")
    assert versioning.compare_nuget("8.0.504", "8.472.8") < 0  # the Temurin 8 scheme problem
    assert versioning.compare_nuget("8.504.1", "8.472.8") > 0
    assert versioning.compare_nuget("21.0.12.121", "21.0.12.81") > 0
    assert versioning.compare_nuget("27.0.0", "26.0.2.2") > 0
    assert versioning.compare_nuget("11.0.32.121", "11.0.32.102") > 0


@pytest.mark.parametrize(
    "raw, expected",
    [
        # real 5-part versions (Liberica, SapMachine, OpenJDK, Oct 2026): P = 0
        ("21.0.13.0.2", "21.0.13.2"),
        ("17.0.21.0.2", "17.0.21.2"),
        ("11.0.33.0.2", "11.0.33.2"),
        ("25.0.5.0.2", "25.0.5.2"),
        ("27.0.1.0.2", "27.0.1.2"),
        ("27.0.1.0.3", "27.0.1.3"),
        ("21.0.10.0.1", "21.0.10.1"),
        # P >= 1: E is padded to two digits
        ("21.0.13.1.1", "21.0.13.101"),
        ("21.0.13.1.10", "21.0.13.110"),
        ("21.0.13.0.99", "21.0.13.99"),
        # 4 parts A.B.C.D are read as A.B.C.D.0 (JEP 322): D -> D*100
        ("21.0.12.1", "21.0.12.100"),
        ("25.0.5.1", "25.0.5.100"),  # JDK patch after 25.0.5.0.3 (-> 25.0.5.3), Nov 2026
        ("27.0.1.1", "27.0.1.100"),
        ("26.0.2.1", "26.0.2.100"),
        ("18.0.1.1", "18.0.1.100"),
        ("25.0.5.2", "25.0.5.200"),
        ("21.0.13.1.0", "21.0.13.100"),  # same version as 21.0.13.1
        ("21.0.12.0", "21.0.12"),
        ("21.0.13.21474835", "21.0.13.2147483500"),
        # 5-part with P >= 1
        ("25.0.5.1.1", "25.0.5.101"),
        # 3 parts and fewer pass through format
        ("21.0.13", "21.0.13"),
        ("27", "27.0.0"),
        ("21.0.12.0.0", "21.0.12"),
    ],
)
def test_jdk_five_part(raw, expected):
    assert versioning.jdk_five_part(raw) == expected


@pytest.mark.parametrize(
    "bad, message",
    [
        ("21.0.13.0.100", "5th part 100"),
        ("21.0.13.21474836", "too large"),  # 21474836*100 + a package fix would exceed 2147483647
        ("21.0.13.21474836.0", "too large"),
        ("21.0.13.0.2.1", "more than 5 parts"),
        ("21.0.13.0.x", "not a numeric dotted version"),
        ("", "not a numeric dotted version"),
    ],
)
def test_jdk_five_part_fails_closed(bad, message):
    with pytest.raises(versioning.VersionError, match=message):
        versioning.jdk_five_part(bad)


@pytest.mark.parametrize(
    "repo, upstream",
    [
        ("21.0.12.1", "21.0.13.0.2"),  # liberica21jdk, sapmachine21
        ("17.0.20.1", "17.0.21.0.2"),
        ("11.0.32.1", "11.0.33.0.2"),
        ("27.0.0", "27.0.1.0.3"),  # openjdk
        ("27.0.1.2", "27.0.1.0.3"),  # respin 27.0.1.0.2 -> 27.0.1.0.3
        ("27.0.1", "27.0.1.0.2"),
        ("21.0.13", "21.0.13.0.2"),
        ("21.0.13.99", "21.0.13.1.0"),
        # the 2026-11-17/18 sync failures: repo at X.0.3 (X.3), then upstream JDK patch X.1
        ("21.0.13.3", "21.0.13.1"),
        ("27.0.1.3", "27.0.1.1"),
        ("25.0.5.3", "25.0.5.1"),
        ("17.0.21.3", "17.0.21.1"),
        ("11.0.33.3", "11.0.33.1"),
    ],
)
def test_jdk_five_part_moves_up_from_repo_version(repo, upstream):
    assert versioning.compare_nuget(versioning.jdk_five_part(upstream), repo) > 0


# Real release order per line (GitHub published_at, jdk.java.net; see
# .agents/tasks/durable-five-part-design.md section 1). Liberica builds are the
# ones the repo published or the BellSoft API listed.
REAL_LINES = {
    "sapmachine17": (sapmachine.normalize, ["sapmachine-17.0.20", "sapmachine-17.0.20.1", "sapmachine-17.0.21",
                                            "sapmachine-17.0.21.0.2", "sapmachine-17.0.21.0.3", "sapmachine-17.0.21.1"]),
    "sapmachine21": (sapmachine.normalize, ["sapmachine-21.0.10", "sapmachine-21.0.10.0.1", "sapmachine-21.0.11",
                                            "sapmachine-21.0.12", "sapmachine-21.0.12.1", "sapmachine-21.0.13",
                                            "sapmachine-21.0.13.0.2", "sapmachine-21.0.13.0.3", "sapmachine-21.0.13.1"]),
    "sapmachine25": (sapmachine.normalize, ["sapmachine-25.0.4", "sapmachine-25.0.4.1", "sapmachine-25.0.5",
                                            "sapmachine-25.0.5.0.2", "sapmachine-25.0.5.0.3", "sapmachine-25.0.5.1"]),
    "sapmachine26": (sapmachine.normalize, ["sapmachine-26", "sapmachine-26.0.1", "sapmachine-26.0.2",
                                            "sapmachine-26.0.2.1"]),
    "sapmachine27": (sapmachine.normalize, ["sapmachine-27", "sapmachine-27.0.1", "sapmachine-27.0.1.0.2",
                                            "sapmachine-27.0.1.0.3", "sapmachine-27.0.1.1"]),
    "liberica11": (liberica.normalize, ["11.0.25+11", "11.0.32.1+1", "11.0.33+11", "11.0.33.0.2+5", "11.0.33.0.3+7",
                                        "11.0.33.1+5"]),
    "liberica17": (liberica.normalize, ["17.0.13+12", "17.0.20.1+1", "17.0.21+11", "17.0.21.0.2+5", "17.0.21.0.3+5",
                                        "17.0.21.1+5"]),
    "liberica21": (liberica.normalize, ["21.0.5+11", "21.0.12+10", "21.0.12.1+1", "21.0.13+11", "21.0.13.0.2+5",
                                        "21.0.13.0.3+5", "21.0.13.1+5"]),
    "liberica25": (liberica.normalize, ["25.0.5.0.2+5", "25.0.5.0.3+5", "25.0.5.1+5"]),
    "liberica27": (liberica.normalize, ["27.0.1.1+5"]),
    "openjdk18": (openjdk.normalize, ["18", "18.0.1.1", "18.0.2"]),
    "openjdk26": (openjdk.normalize, ["26", "26.0.1", "26.0.2", "26.0.2.1"]),
    "openjdk27": (openjdk.normalize, ["27", "27.0.1", "27.0.1.0.2", "27.0.1.0.3", "27.0.1.1"]),
    # synthetic, allowed by JEP 322: vendor respins of the JDK patch, then the next patch
    "synthetic": (versioning.jdk_five_part, ["25.0.5.1", "25.0.5.1.1", "25.0.5.1.2", "25.0.5.2", "25.0.5.2.1"]),
}


def _jep322_key(raw: str) -> tuple[int, ...]:
    digits = raw.removeprefix("sapmachine-").split("+")[0]
    parts = [int(p) for p in digits.split(".")]
    return tuple(parts + [0] * (5 - len(parts)))


@pytest.mark.parametrize("line", sorted(REAL_LINES))
def test_jdk_five_part_real_lines_increase(line):
    """Every release maps above the one before it, and the package order is the
    JEP 322 order of the raw versions (A.B.C.D sorts as A.B.C.D.0)."""
    normalize, history = REAL_LINES[line]
    mapped = [normalize(v) for v in history]
    for before, after in zip(mapped, mapped[1:]):
        assert versioning.compare_nuget(after, before) > 0, (line, before, after)
    assert sorted(history, key=_jep322_key) == history
    for v in mapped:
        assert len(versioning.parse(v)) <= versioning.MAX_PARTS


def test_jdk_five_part_four_part_sorts_above_five_part_on_its_line():
    # the 2026-11-17/18 case on every affected line: A.B.C.1 after A.B.C.0.2 and A.B.C.0.3
    for abc in ("11.0.33", "17.0.21", "21.0.13", "25.0.5", "27.0.1"):
        patch = versioning.jdk_five_part(f"{abc}.1")
        assert patch == f"{abc}.100"
        for respin in (f"{abc}.0.2", f"{abc}.0.3", f"{abc}.0.99"):
            assert versioning.compare_nuget(patch, versioning.jdk_five_part(respin)) > 0, respin
    # Liberica publishes two builds of one version; they map to one package version
    assert liberica.normalize("17.0.21.1+5") == liberica.normalize("17.0.21.1+6") == "17.0.21.100"


def test_jdk_five_part_vendors_are_the_vendors_that_use_it():
    """A vendor whose normalize or URL rule calls jdk_five_part needs fix factor 1,
    so it must be in JDK_FIVE_PART_VENDORS (and nothing else may be)."""
    src = Path(sources.__file__).parent
    by_source = {f.stem for f in src.glob("*.py") if "jdk_five_part(" in f.read_text(encoding="utf-8")}
    by_url_rule = {vendor for vendor, rules in versioning._URL_RULES.items()
                   if any("jdk_five_part" in mapping.__code__.co_names for _, mapping in rules)}
    assert by_source == by_url_rule == set(versioning.JDK_FIVE_PART_VENDORS) == {"liberica", "sapmachine", "openjdk"}


def test_strip_helpers():
    assert versioning.strip_v("v1.0.6") == "1.0.6"
    assert versioning.strip_v("1.0.6") == "1.0.6"
    assert versioning.strip_final("41.0.1.Final") == "41.0.1"
    assert versioning.strip_ga("9.1.2-ga") == "9.1.2"
    assert versioning.strip_windows_n("2.56.0.windows.1") == "2.56.0"
    assert versioning.strip_build("21.0.12.1+1") == "21.0.12.1"
    assert versioning.join_parts([21, 52, 203, 0]) == "21.52.203.0"


# ----- per-vendor mappings with the real baseline values ---------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("jdk8u504-b01", "8.504.1"),
        ("jdk8u472-b08", "8.472.8"),
        ("jdk-21.0.12.1+1", "21.0.12.1"),
        ("jdk-25.0.4.1+1", "25.0.4.1"),
        ("jdk-21.0.13+8", "21.0.13"),
        ("jdk-11.0.32.1+1", "11.0.32.1"),
    ],
)
def test_temurin(raw, expected):
    assert temurin.normalize(raw) == expected


def test_temurin_rejects_unknown():
    with pytest.raises(SourceError):
        temurin.normalize("8.0.504+1")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("8u504+1", "8.0.504.1"),
        ("21.0.12.1+1", "21.0.12.100"),  # 4-part read as A.B.C.D.0 (jdk_five_part)
        ("17.0.20.1+1", "17.0.20.100"),
        ("11.0.32.1+1", "11.0.32.100"),
        ("25.0.5.1+5", "25.0.5.100"),
        ("27.0.1.1+5", "27.0.1.100"),
        ("21.0.12+10", "21.0.12"),
        ("21.0.13.0.2+5", "21.0.13.2"),
        ("17.0.21.0.2+5", "17.0.21.2"),
        ("11.0.33.0.2+5", "11.0.33.2"),
        ("25.0.5.0.2+5", "25.0.5.2"),
    ],
)
def test_liberica(raw, expected):
    assert liberica.normalize(raw) == expected


def test_liberica_rejects_fifth_part_of_100():
    with pytest.raises(SourceError, match=r"Liberica version '21\.0\.13\.0\.100'"):
        liberica.normalize("21.0.13.0.100+1")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("21.0.12.12.1", "21.0.12.121"),
        ("11.0.32.12.1", "11.0.32.121"),
        ("17.0.20.12.1", "17.0.20.121"),
        ("25.0.4.10.1", "25.0.4.101"),
        ("21.0.12.8.1", "21.0.12.81"),
        ("8.504.04.1", "8.504.4.1"),
        ("8.502.07.1", "8.502.7.1"),
        ("8.512.08.1", "8.512.8.1"),
        # new-style tags (4th part 0, 1-2 digit 5th part)
        ("21.0.13.0.10", "21.0.13.10"),
        ("17.0.21.0.10", "17.0.21.10"),
        ("11.0.33.0.9", "11.0.33.9"),
        ("25.0.5.0.9", "25.0.5.9"),
    ],
)
def test_corretto(raw, expected):
    assert corretto.normalize(raw) == expected


def test_corretto_rejects_odd_tags():
    with pytest.raises(SourceError):
        corretto.normalize("21.0.12")


@pytest.mark.parametrize("tag", ["21.0.13.1.10", "11.0.9.9.10"])
def test_corretto_rejects_ambiguous_concat(tag):
    # 21.0.13.1.10 and 21.0.13.11.0 would both give 21.0.13.110; 11.0.9.9.10 (910) would sort above 11.0.9.10.1 (101)
    with pytest.raises(versioning.VersionError, match="ambiguous Corretto tag"):
        versioning.corretto_tag(tag)
    with pytest.raises(SourceError, match="ambiguous Corretto tag"):
        corretto.normalize(tag)


def test_zulu():
    assert zulu.normalize([21, 52, 203, 0]) == "21.52.203"
    assert zulu.normalize([8, 96, 0, 205]) == "8.96.0.205"
    assert zulu.normalize([25, 36, 205, 0]) == "25.36.205"


def test_sapmachine():
    assert sapmachine.normalize("sapmachine-21.0.12.1") == "21.0.12.100"  # 4-part read as A.B.C.D.0
    assert sapmachine.normalize("sapmachine-25.0.5.1") == "25.0.5.100"
    assert sapmachine.normalize("sapmachine-11.0.25") == "11.0.25"
    assert sapmachine.normalize("sapmachine-21") == "21.0.0"
    assert sapmachine.normalize("sapmachine-21.0.10.0.1") == "21.0.10.1"
    assert sapmachine.normalize("sapmachine-21.0.13.0.2") == "21.0.13.2"
    assert sapmachine.normalize("sapmachine-17.0.21.0.2") == "17.0.21.2"
    with pytest.raises(SourceError, match="SapMachine version"):
        sapmachine.normalize("sapmachine-21.0.13.0.100")


def test_graalvm():
    assert graalvm.normalize("25.3.4.1") == "25.3.4.1"
    assert graalvm.normalize("25.2.4") == "25.2.4"
    assert graalvm.normalize("21.0.2+13") == "21.0.2"
    with pytest.raises(SourceError):
        graalvm.normalize("17.0.9+9.1")
    with pytest.raises(SourceError):
        graalvm.normalize("25.4.4.1.1")


def test_openjdk():
    assert openjdk.normalize("27") == "27.0.0"
    assert openjdk.normalize("26.0.2.1") == "26.0.2.100"  # 4-part read as A.B.C.D.0
    assert openjdk.normalize("27.0.1.1") == "27.0.1.100"
    assert openjdk.normalize("27.0.1.0.2") == "27.0.1.2"
    assert openjdk.normalize("27.0.1.0.3") == "27.0.1.3"
    with pytest.raises(SourceError, match="OpenJDK version"):
        openjdk.normalize("27.0.1.0.100")


def test_wildfly_mvnd_jmc():
    assert wildfly.normalize("41.0.1.Final") == "41.0.1"
    assert mvnd.normalize("1.0.6") == "1.0.6"
    assert mvnd.normalize("v1.0.6") == "1.0.6"
    assert jmc.normalize("9.1.2-ga") == "9.1.2"
