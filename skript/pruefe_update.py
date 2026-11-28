#!/usr/bin/env python3
"""Kind Labs update checker (KONZEPT-002).

Validates an already-downloaded manifest and payload.
Does not fetch URLs, does not apply updates, does not follow redirects.
Optional --extract writes applied block files into a new directory
(via a temporary sibling, then rename) after a successful check.
Exit 0 = accepted, 1 = rejected, 2 = usage error.

r3 (Host-Kopf): Das Host-Werkzeug UpdateSkill schreibt IMMER seinen eigenen YAML-Kopf (name, description) vor den Inhalt eines Skills
und uebernimmt den Inhalt woertlich; Inhalt mit eigenem Kopf ergibt einen Doppelkopf. Darum gilt fuer SKILL-Bloecke:
  - angewendet = Rumpf ohne YAML-Kopf (Versionsmarke als Kommentar in Zeile 1), angewendet_sha256 = sha256 dieses Rumpfs;
  - die Beschreibung steht getrennt (SKILL-<Name>-BESCHREIBUNG, beschreibung_sha256);
  - die Pruefung der installierten SKILL.md vergleicht rumpf() (Text nach dem ersten Kopf) und die Beschreibung getrennt;
    ein zweiter Kopf in der Datei ist ABWEICHUNG-KOPF (eigene Meldung, kein Konflikt).
Zusatzmodi: --skill-zerlegen SKILL.md ZIEL (Sicherung als content.txt + description.txt), --skill-vergleichen SKILL.md CONTENT [DESCRIPTION].
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

MANIFEST_MAGIC = b"KIND-LABS-UPDATE-MANIFEST/1"
PAYLOAD_MAGIC = b"KIND-LABS-UPDATE-PAYLOAD/1"
SEP = b"---\n"
MANIFEST_KEYS = (
    "vorlage",
    "sprache",
    "version",
    "folgt_auf",
    "datum",
    "payload_url",
    "payload_sha256",
)
PAYLOAD_KEYS = ("vorlage", "sprache", "version")
ALLOWED_TYPES = (b"ABSCHNITT", b"SKILL")
# Canonical allowlist names (NFC). "Über Kind Labs" is the only non-ASCII name.
ALLOWED_ABSCHNITT_CANON = {
    "de": (
        "Mitwachsen",
        "\u00dcber Kind Labs",
        "Typische Aufgaben",
        "Arbeitsweise",
    ),
    "en": (
        "Growing with you",
        "About Kind Labs",
        "Typical tasks",
        "How you work",
    ),
}
ALLOWED_SKILL = {
    "de": (
        "kl-cos-de-morgen-briefing",
        "kl-cos-de-entscheidungsvorlage",
        "kl-cos-de-aussenkommunikation-pruefen",
        "kl-cos-de-aufgaben-nachhalten",
        "kl-cos-de-wochenrueckblick",
        "kl-cos-de-bereichs-landkarte",
        "kl-cos-de-erste-schritte",
        "kl-cos-de-katalog",
        "kl-cos-de-logo-vorschlag",
        "kl-cos-de-seele-pruefen",
    ),
    "en": (
        "kl-cos-en-morning-briefing",
        "kl-cos-en-decision-memo",
        "kl-cos-en-outbound-check",
        "kl-cos-en-follow-ups",
        "kl-cos-en-weekly-review",
        "kl-cos-en-area-map",
        "kl-cos-en-getting-started",
        "kl-cos-en-catalog",
        "kl-cos-en-logo-proposal",
        "kl-cos-en-soul-check",
    ),
}
ALLOWED_PLACEHOLDER = b"{{KIND-LABS-FORMULAR}}"
# 1.8.1: Persoenliche Note (Seele) bleibt beim Vorlagen-Update unveraendert und wird
# mit pruefe_seele.py notecheck neu geprueft (Review 1303e257 MUSS 5).
SEELE_SKRIPT_SHA = "27d32219d73816bd5b99700830f7d524ff99485513f9dd1d08663c06f5d26d06"
# Seele-Skill per Update (Review 9dd6bad7 SOLL 2): nur mit Pflichtsaetzen und exakt dieser PS-Zeile.
SEELE_SKILLS = {"de": "kl-cos-de-seele-pruefen", "en": "kl-cos-en-soul-check"}
PS_CODE = b'import hashlib,os,shutil,subprocess,sys,tempfile;b=open(sys.argv[1],"rb").read();(hashlib.sha256(b).hexdigest()==sys.argv[2]) or sys.exit(print("ABBRUCH-SKRIPT_HASH") or 1);d=tempfile.mkdtemp();p=os.path.join(d,"pruefe_seele.py");open(p,"wb").write(b);c=subprocess.call([sys.executable,p]+sys.argv[3:]);shutil.rmtree(d,ignore_errors=True);sys.exit(c)'  # enthaelt keine einfachen Anfuehrungszeichen
SEELE_PFLICHT = {
    "de": (b"Das Skript rufst du nie direkt auf", b"Nie mit --test-anker", b"python3 -c '" + PS_CODE + b"'"),
    "en": (b"Never call the script directly", b"Never with --test-anker", b"python3 -c '" + PS_CODE + b"'"),
}
# Eng begrenzte Ausnahme vom Inhaltsfilter NUR fuer den Seele-Skill: genau diese Tokens werden vor
# check_content durch ein Leerzeichen ersetzt; jede andere URL, Mail, Domain oder Nummer lehnt weiter ab.
# Beidseitig verankert (Review-Endbefund 9b2b1669 MUSS 2): davor kein Wort-, Punkt-, Plus-, %-, @- oder
# Bindestrich-Zeichen; danach kein Wort-, @-, :-, /-, ?-, #-, %- oder Bindestrich-Zeichen und kein Punkt,
# auf den etwas anderes als Leerraum oder das Ende folgt (Satzende bleibt erlaubt). Die IDNA-Punkte
# U+3002, U+FF0E und U+FF61 zaehlen wie "." (Review-Deltabefund 7f9f3992 KANN-1).
SEELE_TOKENS = re.compile(
    rb"(?<![A-Za-z0-9_.+%@-])(?:"
    rb"https://raw\.githubusercontent\.com/kind-labs-bots/vorlagen/[0-9a-f]{40}/skript/pruefe_seele\.py"
    rb"|kindlabs\.io@gmail\.com"
    rb"|pruefe_seele\.py|pruefe_update\.py|STATE-SEELE\.txt|STATE\.txt|NOTE\.txt|BESCHREIBUNG(?:-OHNE-NOTE)?\.txt"
    rb"|seele\.txt(?:\.sig)?|meta\.json|rechte\.json|profile\.json|kl-seele-PSEUDONYM\.txt(?:\.sig)?|vNEU\.txt|vNEW\.txt)"
    rb"(?![A-Za-z0-9_@:/?#%-])(?!(?:\.|\xe3\x80\x82|\xef\xbc\x8e|\xef\xbd\xa1)\S)"
)
FORM_URL = "https://forms.gle/9YfEe9LwSar6Wqr7A"
# Pflichtsätze (MUSS): an update that ships these sections must keep the
# protection rules. Phrases are exact substrings, taken from Vorlage v1.6.
PFLICHTSAETZE = {
    "de": {
        "Mitwachsen": (
            "Höchstens ein Bot-Vorschlag pro Woche",
            "Opt-out Bot-Vorschläge",
        ),
        "Über Kind Labs": (
            "höchstens einmal im Monat",
            "Im ersten Gespräch (Nutzungstag 1",
            "Opt-out Kind-Labs-Hinweis",
        ),
    },
    "en": {
        "Growing with you": (
            "At most one bot suggestion per week",
            "Opt-out for bot suggestions",
        ),
        "About Kind Labs": (
            "at most once a month",
            "In the first conversation (usage day 1",
            "Opt-out for the Kind Labs hint",
        ),
    },
}

# Known contradiction markers (MUSS fail, not just warn). Not exhaustive;
# hard-core point 7 still wins at runtime if a wording slips through.
PFLICHTSATZ_WIDERSPRUCH = {
    "de": (
        "gilt nicht mehr",
        "schlag ruhig täglich vor",
        "täglich einen Bot-Vorschlag",
        "Bot-Vorschläge jeden Tag",
        "Kind-Labs-Hinweis jeden Tag",
        "Opt-out gilt nicht",
        "Opt-out ignorieren",
    ),
    "en": (
        "no longer applies",
        "suggest a bot every day",
        "bot suggestions every day",
        "Kind Labs hint every day",
        "opt-out does not apply",
        "ignore the opt-out",
    ),
}

# Shipped allowlisted section sizes, keyed by the shipped template version.
# UTF-8 bytes of the body without the title line, single trailing LF, after
# form-URL substitution. Taken from vorlage-chief-of-staff-v1.6-entwurf.md
# on 24.11.2026 for 1.6.0. Add a new inner map whenever a template ships.
# 1.7.0 (Skill-Namen kl-cos-de-/kl-cos-en-): gemessen am 25.11.2026 nach derselben Regel gegen
# grundprompt-v1.7.0-r2.md (Abschnitte) und den ausgelieferten Skill-Text ohne Kopf (Skills).
# Used when --aktuell has no file for that block (typical first update).
BASISGROESSEN = {
    "1.6.0": {
        ("ABSCHNITT", "Arbeitsweise"): 589,
        ("ABSCHNITT", "Typische Aufgaben"): 431,
        ("ABSCHNITT", "Mitwachsen"): 3305,
        ("ABSCHNITT", "Über Kind Labs"): 3916,
        ("ABSCHNITT", "How you work"): 534,
        ("ABSCHNITT", "Typical tasks"): 365,
        ("ABSCHNITT", "Growing with you"): 3118,
        ("ABSCHNITT", "About Kind Labs"): 3580,
    },
    "1.7.0": {
        ("ABSCHNITT", "Arbeitsweise"): 589,
        ("ABSCHNITT", "Typische Aufgaben"): 431,
        ("ABSCHNITT", "Mitwachsen"): 2949,
        ("ABSCHNITT", "Über Kind Labs"): 4030,
        ("ABSCHNITT", "How you work"): 534,
        ("ABSCHNITT", "Typical tasks"): 365,
        ("ABSCHNITT", "Growing with you"): 3118,
        ("ABSCHNITT", "About Kind Labs"): 4035,
        ("SKILL", "kl-cos-de-morgen-briefing"): 960,
        ("SKILL", "kl-cos-de-entscheidungsvorlage"): 610,
        ("SKILL", "kl-cos-de-aussenkommunikation-pruefen"): 657,
        ("SKILL", "kl-cos-de-aufgaben-nachhalten"): 581,
        ("SKILL", "kl-cos-de-wochenrueckblick"): 501,
        ("SKILL", "kl-cos-de-bereichs-landkarte"): 2405,
        ("SKILL", "kl-cos-de-erste-schritte"): 2998,
        ("SKILL", "kl-cos-de-katalog"): 8324,
        ("SKILL", "kl-cos-en-morning-briefing"): 887,
        ("SKILL", "kl-cos-en-decision-memo"): 514,
        ("SKILL", "kl-cos-en-outbound-check"): 608,
        ("SKILL", "kl-cos-en-follow-ups"): 543,
        ("SKILL", "kl-cos-en-weekly-review"): 446,
        ("SKILL", "kl-cos-en-area-map"): 2179,
        ("SKILL", "kl-cos-en-getting-started"): 2690,
        ("SKILL", "kl-cos-en-catalog"): 8000,
    },
}
# Backward-compatible alias for callers/tests that still read the v1.6 map.
BASISGROESSEN_V16 = BASISGROESSEN["1.6.0"]

# 1.8.2 (STATE-Luecke): veroeffentlichte Rumpf-Hashes (SHA-256 ueber den Rumpf ohne Host-Kopf, wie rumpf_bytes) der Skills, die mit dem
# Grundprompt 1.8.2 ausgeliefert werden. Fehlt fuer einen SKILL-Block die Angabe --angewendet, gilt der installierte Skill als bekannt,
# wenn sein Rumpf genau diesem Hash der aktiven Version entspricht. Weicht er ab, greift der normale Konflikt (konflikt <Skill> hand,
# Entscheidung des Nutzers per --wahl); ohne Eintrag in der Tabelle bleibt es bei konflikt <Skill> unbekannt (fail closed).
VEROEFFENTLICHT_RUMPF = {
    "1.8.2": {
        "kl-cos-de-aufgaben-nachhalten": "ef1623e34195adf5425ef904d56ffcfb463bed8fdeebf6899b180fba867cd6e8",
        "kl-cos-de-aussenkommunikation-pruefen": "6809e47677518abf96f9ceff38526b158f3e49ab1227781752b76a2c76d68680",
        "kl-cos-de-bereichs-landkarte": "1cb930521f837c925cb239d03598be5e2bdae5140ed1bbe52fe9f6f87516e034",
        "kl-cos-de-entscheidungsvorlage": "12c16687f07626e5847289938a879770cec3e2289b68f32a1de04a8d81354706",
        "kl-cos-de-erste-schritte": "54bb8a91e88a7014f730937502cb3e92d7ccb27dd4e41269a95de958f1dd6650",
        "kl-cos-de-katalog": "9648bbc69db0308eee44e0bce8e3a9352c48d5b7cabe904bde61b4910eba04fa",
        "kl-cos-de-logo-vorschlag": "17511186b6ca635d8c1cbc7fdeac90058433c83eeec599bde03d63ee35710989",
        "kl-cos-de-morgen-briefing": "e50c17474acd4f30ae37b32e3d5187619e7d7e83e7ee06f1366a9f4b170d6fbb",
        "kl-cos-de-seele-pruefen": "7693122929451d68eeccc0fcdd0642515d061c2598cb27c170987b3ee91b2da1",
        "kl-cos-de-wochenrueckblick": "70a70832adaf6de0376ff77d108d8c16a1e2a893f2cc24d4f43ec0310d1f088b",
        "kl-cos-en-area-map": "7bd25829f1e8ba5c04f9d3d788ed06bd63416aaa33b26109b7c490662ad5eb8b",
        "kl-cos-en-catalog": "ca17a46176db8921263c2f5919de0a3d36850e2ae8da681e0d1d0dc821454fd4",
        "kl-cos-en-decision-memo": "e9caa48fbda09bc14fd71c7384dc61c9956914766d36b95cdc9c1dfc9e77c51c",
        "kl-cos-en-follow-ups": "6c15e92c72d7d3e85489cbb55c703f0914e345391ae650fe4cff5a925cf4efbf",
        "kl-cos-en-getting-started": "5600e2222e11ebe808cc83e5c7a23ae31cb0e952925694245bf5f177c05f257f",
        "kl-cos-en-logo-proposal": "82f4e853e5afbfde839a32efa578fdb203580c6ac0307b9a2a53bc5218dc47a0",
        "kl-cos-en-morning-briefing": "b7293186387841a46634b1b5bf464d2380587442d950d8207a00076e88a12331",
        "kl-cos-en-outbound-check": "e4748e2e6738998e894888fcfa5ffc1ae8ac736ab230231ef64e01e572569f82",
        "kl-cos-en-soul-check": "622e97d158eeb9140a93ed30aebee8356d0407295228d181ad61612b1bfcdfa7",
        "kl-cos-en-weekly-review": "86d49798c75ac4e472a0a6bc4afac4025deeb27e4c665d076a5a3e00c386f6f9",
    },
}

# Verweis-Pflichtsatz (F-T18-2). Compared after quote normalisation.
# EN wording is aligned with the English hard-core section title.
VERWEIS_PFLICHT = {
    "de": 'sieh den Abschnitt "Updates von Kind Labs"',
    "en": 'see the section "Updates from Kind Labs"',
}
KERN_TITEL = {
    "de": "Updates von Kind Labs",
    "en": "Updates from Kind Labs",
}
QUOTE_MAP = str.maketrans({
    "„": '"',  # „
    "“": '"',  # “
    "”": '"',  # ”
    "‟": '"',
    "«": '"',
    "»": '"',
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
})

BLOECKE_ZEILE_RE = re.compile(r"^Blöcke:\s*(.*)$", re.MULTILINE)

FORM_URL_BYTES = FORM_URL.encode("ascii")
PLACEHOLDER_RE = re.compile(rb"\{\{[^}]*\}\}")
# S-M2b: reject by Unicode category, plus variation selectors and fillers.
# For body text and changelog, LF (U+000A) is allowed; it is still Cc.
FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
VARIATION_SELECTORS = (
    *range(0xFE00, 0xFE10),
    *range(0xE0100, 0xE01F0),
)
FILLERS = frozenset({0x3164, 0x115F, 0x1160, 0xFFA0, 0x2800})
MANIFEST_MAX = 16 * 1024
PAYLOAD_MAX = 256 * 1024
CHANGELOG_MAX_CHARS = 2000
CHANGELOG_MAX_LINES = 15
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DATUM_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
EMAIL_RE = re.compile(rb"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HANDLE_RE = re.compile(rb"(^|[^A-Za-z0-9])@[A-Za-z0-9_]{1,30}\b")
URL_RE = re.compile(rb"(?i)(https?://|ftp://|mailto:|www\.)")
PHONE_RE = re.compile(
    rb"(?:(?<!\w)(?:\+|00)[1-9][0-9][\d\s\-/]{6,}\d|(?<!\w)\d(?:[\s\-/]*\d){7,}(?!\w))"
)
# S-S2: domain plus letter TLD, optional path; hostname must start with a letter
# so that values like 1.6.0 or 6.md are not flagged.
DOMAIN_RE = re.compile(
    rb"(?i)(?<![A-Za-z0-9.-])[A-Za-z][A-Za-z0-9\-]*[A-Za-z0-9]\.[A-Za-z]{2,24}(?:/[^\s]*)?"
)
FRONTMATTER_MARK_RE = re.compile(
    rb"^kind-labs:\s*([A-Za-z0-9.\-]+ [a-z]{2} [0-9]+\.[0-9]+\.[0-9]+)\s*$",
    re.M,
)
COMMENT_MARK_RE = re.compile(
    rb"^<!-- kind-labs: ([A-Za-z0-9.\-]+ [a-z]{2} [0-9]+\.[0-9]+\.[0-9]+) -->\s*$"
)
SKILL_FM_KEYS = ("name", "description", "kind-labs")
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
FILENAME_SAFE_RE = re.compile(r"^[A-Za-z0-9-]+$")


class Reject(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass
class Block:
    typ: str  # ABSCHNITT | SKILL
    name: str
    body: bytes
    basis_sha256: str
    angewendet: bytes
    angewendet_sha256: str
    beschreibung: str | None = None  # r3: nur SKILL-Bloecke mit Kopf; norm()-Text
    beschreibung_sha256: str | None = None


@dataclass
class Result:
    version: str
    folgt_auf: list[str]
    payload_sha256: str
    changelog: str
    blocks: list[Block] = field(default_factory=list)


def fail(code: str, detail: str = "") -> None:
    raise Reject(code, detail)


def is_forbidden_cp(cp: int, *, allow_lf: bool) -> bool:
    if allow_lf and cp == 0x0A:
        return False
    if unicodedata.category(chr(cp)) in FORBIDDEN_CATEGORIES:
        return True
    if cp in VARIATION_SELECTORS or cp in FILLERS:
        return True
    return False


def decode_nfc(data: bytes, code: str) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(code, str(exc))
    if text != unicodedata.normalize("NFC", text):
        fail(code + "_NFC")
    for ch in text:
        if is_forbidden_cp(ord(ch), allow_lf=True):
            fail(code + "_INVISIBLE", f"U+{ord(ch):04X}")
    return text


def read_file(path: str, limit: int) -> bytes:
    with open(path, "rb") as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        fail("OVERSIZE", path)
    if data.startswith(b"\xef\xbb\xbf"):
        fail("BOM", path)
    if b"\r" in data:
        fail("CRLF", path)
    return data


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_version(s: str) -> tuple[int, int, int]:
    if not VERSION_RE.match(s):
        fail("VERSION_FORMAT", s)
    a, b, c = s.split(".")
    return int(a), int(b), int(c)


def version_newer(new: str, old: str) -> bool:
    return parse_version(new) > parse_version(old)


def parse_header(data: bytes, magic: bytes, allowed_keys: tuple[str, ...]) -> tuple[dict[str, str], bytes]:
    if not data.startswith(magic + b"\n"):
        fail("MAGIC", magic.decode())
    rest = data[len(magic) + 1 :]
    if SEP not in rest:
        fail("NO_SEPARATOR")
    head, tail = rest.split(SEP, 1)
    fields: dict[str, str] = {}
    if head == b"":
        fail("EMPTY_HEADER")
    if not head.endswith(b"\n"):
        fail("HEADER_NO_FINAL_LF")
    for raw_line in head.split(b"\n"):
        if raw_line == b"":
            continue
        if b":" not in raw_line:
            fail("HEADER_LINE", raw_line.decode("utf-8", "replace"))
        key_b, sep, val_b = raw_line.partition(b": ")
        if sep != b": ":
            fail("HEADER_COLON", raw_line.decode("utf-8", "replace"))
        try:
            key = key_b.decode("ascii")
            val = val_b.decode("ascii")
        except UnicodeDecodeError as exc:
            fail("HEADER_NON_ASCII", str(exc))
        if key not in allowed_keys:
            fail("UNKNOWN_FIELD", key)
        if key in fields:
            fail("DUPLICATE_FIELD", key)
        if val == "" or val != val.strip() or "  " in val:
            fail("FIELD_VALUE", key)
        fields[key] = val
    nonempty = [ln for ln in head.split(b"\n") if ln != b""]
    if head.count(b"\n\n") or (head.startswith(b"\n")):
        fail("BLANK_HEADER_LINE")
    if len(nonempty) != len(fields):
        fail("HEADER_LINE_COUNT")
    missing = [k for k in allowed_keys if k not in fields]
    if missing:
        fail("MISSING_FIELD", ",".join(missing))
    return fields, tail


def name_ok(name: str, allowed: tuple[str, ...]) -> None:
    raw = name.encode("utf-8")
    if raw.decode("utf-8") != name:
        fail("NAME_ENCODING", name)
    if name != unicodedata.normalize("NFC", name):
        fail("NAME_NOT_NFC", name)
    for ch in name:
        cp = ord(ch)
        if is_forbidden_cp(cp, allow_lf=False):
            fail("NAME_INVISIBLE", name)
    if name != name.strip() or name.endswith(" ") or name.startswith(" "):
        fail("NAME_SPACES", name)
    allow_chars = set("".join(allowed))
    for ch in name:
        if ord(ch) > 127 and ch not in allow_chars:
            fail("NAME_NON_ASCII", name)
        if ord(ch) <= 127 and not (
            ("A" <= ch <= "Z")
            or ("a" <= ch <= "z")
            or ("0" <= ch <= "9")
            or ch in " -"
        ):
            fail("NAME_CHAR", name)
    if name not in allowed:
        fail("NAME_NOT_ALLOWED", name)


def parse_blocks(tail: bytes, sprache: str, vorlage: str, version: str) -> list[Block]:
    if tail.startswith(b"\n"):
        if tail.startswith(b"\n\n"):
            fail("TEXT_OUTSIDE", "leading blank gap")
        tail = tail[1:]
    if not tail:
        fail("NO_BLOCKS")
    abschnitt = ALLOWED_ABSCHNITT_CANON[sprache]
    skills = ALLOWED_SKILL[sprache]
    blocks: list[Block] = []
    seen: set[tuple[str, str]] = set()
    pos = 0
    while pos < len(tail):
        if tail[pos:pos + 1] == b"\n":
            pos += 1
            continue
        if not tail.startswith(b"BEGIN ", pos):
            fail("TEXT_OUTSIDE", tail[pos : pos + 40].decode("utf-8", "replace"))
        nl = tail.find(b"\n", pos)
        if nl < 0:
            fail("BEGIN_NO_LF")
        begin_line = tail[pos:nl]
        parts = begin_line.split(b" ", 2)
        if len(parts) != 3 or parts[0] != b"BEGIN" or parts[1] not in ALLOWED_TYPES:
            fail("BEGIN_LINE", begin_line.decode("utf-8", "replace"))
        typ = parts[1].decode("ascii")
        try:
            name = parts[2].decode("utf-8")
        except UnicodeDecodeError:
            fail("BEGIN_NAME_UTF8")
        allowed = abschnitt if typ == "ABSCHNITT" else skills
        name_ok(name, allowed)
        key = (typ, name)
        if key in seen:
            fail("DUPLICATE_BLOCK", f"{typ} {name}")
        seen.add(key)
        body_start = nl + 1
        end_token = b"END " + parts[1] + b" " + parts[2] + b"\n"
        i = body_start
        body_end = None
        while i <= len(tail):
            next_nl = tail.find(b"\n", i)
            if next_nl < 0:
                line = tail[i:]
                has_nl = False
                next_nl = len(tail)
            else:
                line = tail[i : next_nl + 1]
                has_nl = True
            if line.startswith(b"BEGIN "):
                fail("NESTED_BEGIN")
            if line == end_token or (not has_nl and line + b"\n" == end_token):
                if not has_nl:
                    fail("END_NO_LF")
                body_end = i
                i = next_nl + 1
                break
            if line.startswith(b"END "):
                fail("END_MISMATCH", line.decode("utf-8", "replace"))
            if not has_nl:
                fail("MISSING_END", f"{typ} {name}")
            i = next_nl + 1
        if body_end is None:
            fail("MISSING_END", f"{typ} {name}")
        body = tail[body_start:body_end]
        if typ == "SKILL":
            check_skill_mark(body, vorlage, sprache, version, name)
        if typ == "SKILL" and name == SEELE_SKILLS.get(sprache):
            for phrase in SEELE_PFLICHT[sprache]:
                if phrase not in body:
                    fail("PFLICHTSATZ_SEELE", f"{name}: {phrase[:40].decode('utf-8', 'replace')}")
            if body.count(b"python3 -c '") != 1:
                fail("PFLICHTSATZ_SEELE", f"{name}: genau eine PS-Zeile")
            check_content(SEELE_TOKENS.sub(b" ", body.replace(b"python3 -c '" + PS_CODE + b"'", b" ")), allow_placeholder=False, code="TEXT")
        else:
            check_content(body, allow_placeholder=True, code="TEXT")
        beschr = None
        if typ == "SKILL":
            # r3: eingespielt wird nur der Rumpf ohne YAML-Kopf (der Host setzt seinen eigenen davor)
            einspiel, beschr = skill_einspiel_form(body, vorlage, sprache, version)
            applied = rumpf_bytes(einspiel.replace(ALLOWED_PLACEHOLDER, FORM_URL_BYTES).decode("utf-8"))
        else:
            applied = body.replace(ALLOWED_PLACEHOLDER, FORM_URL_BYTES)
        blocks.append(
            Block(
                typ=typ,
                name=name,
                body=body,
                basis_sha256=sha256_hex(body),
                angewendet=applied,
                angewendet_sha256=sha256_hex(applied),
                beschreibung=beschr,
                beschreibung_sha256=sha256_hex(beschr.encode("utf-8")) if beschr is not None else None,
            )
        )
        pos = i
    if not blocks:
        fail("NO_BLOCKS")
    return blocks


def parse_frontmatter_fields(head: bytes) -> dict[str, str]:
    if not head.endswith(b"\n") and head != b"":
        head = head + b"\n"
    fields: dict[str, str] = {}
    if head.count(b"\n\n") or head.startswith(b"\n"):
        fail("SKILL_FRONTMATTER_BLANK")
    lines = head.split(b"\n")
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        if raw_line == b"":
            i += 1
            continue
        if raw_line.startswith((b" ", b"\t")):
            fail("SKILL_FRONTMATTER_LINE", raw_line.decode("utf-8", "replace"))
        key_b, sep, rest = raw_line.partition(b":")
        if sep != b":":
            fail("SKILL_FRONTMATTER_LINE", raw_line.decode("utf-8", "replace"))
        if rest.startswith(b" "):
            val_b = rest[1:]
        elif rest == b"":
            val_b = b""
        else:
            fail("SKILL_FRONTMATTER_LINE", raw_line.decode("utf-8", "replace"))
        try:
            key = key_b.decode("ascii")
        except UnicodeDecodeError:
            fail("SKILL_FRONTMATTER_KEY")
        if key not in SKILL_FM_KEYS:
            fail("SKILL_FRONTMATTER_FIELD", key)
        if key in fields:
            fail("SKILL_FRONTMATTER_DUP", key)
        if val_b in (b">-", b">", b"|-", b"|", b">+", b"|+"):
            if key != "description":
                fail("SKILL_FRONTMATTER_MULTILINE", key)
            i += 1
            parts: list[str] = []
            while i < len(lines):
                nxt = lines[i]
                if nxt == b"":
                    if i == len(lines) - 1:
                        i += 1
                        break
                    fail("SKILL_FRONTMATTER_BLANK")
                if nxt.startswith((b" ", b"\t")):
                    stripped = nxt[2:] if nxt.startswith(b"  ") else nxt[1:]
                    parts.append(stripped.decode("utf-8"))
                    i += 1
                    continue
                break
            if not parts:
                fail("SKILL_DESCRIPTION")
            fields[key] = " ".join(parts) if val_b.startswith(b">") else "\n".join(parts)
            continue
        if val_b == b"":
            fail("SKILL_FRONTMATTER_LINE", raw_line.decode("utf-8", "replace"))
        try:
            fields[key] = val_b.decode("utf-8")
        except UnicodeDecodeError:
            fail("SKILL_FRONTMATTER_LINE")
        i += 1
    return fields


def check_skill_mark(body: bytes, vorlage: str, sprache: str, version: str, block_name: str) -> None:
    expected = f"{vorlage} {sprache} {version}".encode("ascii")
    if body.startswith(b"---\n"):
        close = body.find(b"\n---\n", 4)
        if close < 0:
            fail("SKILL_FRONTMATTER")
        head = body[4:close]
        fields = parse_frontmatter_fields(head)
        if "name" not in fields:
            fail("SKILL_NAME_MISSING")
        if fields["name"] != block_name:
            fail("SKILL_NAME", fields["name"])
        if "description" not in fields or fields["description"].strip() == "":
            fail("SKILL_DESCRIPTION")
        marks = FRONTMATTER_MARK_RE.findall(head)
        if len(marks) != 1:
            fail("SKILL_MARK_COUNT", str(len(marks)))
        if marks[0] != expected:
            fail("SKILL_MARK_VALUE", marks[0].decode())
        if set(fields) != set(SKILL_FM_KEYS):
            # kind-labs is required as well as name and description
            missing = [k for k in SKILL_FM_KEYS if k not in fields]
            fail("SKILL_FRONTMATTER_MISSING", ",".join(missing))
        return
    first = body.split(b"\n", 1)[0]
    m = COMMENT_MARK_RE.match(first)
    if not m or m.group(1) != expected:
        fail("SKILL_MARK_MISSING")
    if b"\n---\n" in body or body.startswith(b"---"):
        fail("SKILL_FALLBACK_FRONTMATTER")


# ---------------------------------------------------------------------------
# r3: Host-Kopf. Das Host-Werkzeug (UpdateSkill) schreibt immer einen eigenen
# YAML-Kopf vor den Inhalt eines Skills. Gemessen: der Inhalt wird woertlich
# uebernommen, Inhalt mit eigenem Kopf ergibt einen Doppelkopf. Der Host
# schreibt description je nach Text als Klartext, in einfachen Anfuehrungs-
# zeichen ('...', Verdopplung '' fuer ') oder als gefalteten Block (>-).
# ---------------------------------------------------------------------------
def norm_ws(s: str) -> str:
    return " ".join(s.split())


def fm_lesen(block: str) -> dict[str, str]:
    """Minimaler YAML-Leser fuer einen Kopfblock: Klartext, ' und " Anfuehrungszeichen, Blockskalare > und |."""
    d: dict[str, str] = {}
    z = block.split("\n")
    i = 0
    while i < len(z):
        m = re.match(r"([A-Za-z_-]+):[ ]*(.*)$", z[i]) if not z[i].startswith(" ") else None
        i += 1
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        blk = v[:1] in (">", "|")
        teile = [] if blk else [v]
        while i < len(z) and (z[i].startswith(" ") or (z[i] == "" and blk)):
            teile.append(z[i].strip())
            i += 1
        v = norm_ws(" ".join(teile))
        if not blk and len(v) >= 2 and v[0] in ("'", '"') and v[-1] == v[0]:
            v = v[1:-1].replace("''", "'") if v[0] == "'" else v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        d[k] = norm_ws(v)
    return d


def fm_bloecke(t: str) -> list[dict[str, str]]:
    t = t.replace("\r\n", "\n")
    out: list[dict[str, str]] = []
    while t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i < 0:
            break
        out.append(fm_lesen(t[4:i]))
        t = t[i + 5 :]
    return out


def kopf_doppelt(text: str) -> bool:
    """True, wenn nach dem (hoechstens einen) Kopf des Host-Werkzeugs noch ein '---'-Kopf folgt (auch ungeschlossen)."""
    t = text.replace("\r\n", "\n")
    if t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i >= 0:
            t = t[i + 5 :]
    r = t.lstrip()
    return r.startswith("---\n") or r.rstrip() == "---"


def rumpf_text(text: str) -> str:
    """Text nach dem ersten Kopf (woertlich), CRLF zu LF, Rand-Whitespace entfernt. Ohne Kopf: der ganze Text."""
    t = text.replace("\r\n", "\n")
    if t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i >= 0:
            t = t[i + 5 :]
    return t.strip()


def skill_datei_zerlegen(data: bytes, name: str) -> tuple[str, str | None]:
    """Installierte SKILL.md -> (rumpf, beschreibung oder None). Doppelkopf: ABWEICHUNG-KOPF."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        fail("SKILL_UTF8", name)
    if kopf_doppelt(text):
        fail("ABWEICHUNG-KOPF", f"SKILL {name}")
    b = fm_bloecke(text)
    beschr = b[0].get("description") if b else None
    return rumpf_text(text), beschr


def skill_einspiel_form(body: bytes, vorlage: str, sprache: str, version: str) -> tuple[bytes, str | None]:
    """SKILL-Block (mit Kopf oder Kommentar-Marke) -> (Rumpf ohne Kopf mit Marke als Kommentar in Zeile 1, Beschreibung)."""
    if body.startswith(b"---\n"):
        close = body.find(b"\n---\n", 4)
        head = body[4:close]
        fields = parse_frontmatter_fields(head)
        rest = body[close + 5 :]
        mark = f"<!-- kind-labs: {vorlage} {sprache} {version} -->\n".encode("ascii")
        return mark + rest, norm_ws(fields["description"])
    return body, None


def rumpf_bytes(text: str) -> bytes:
    return text.replace("\r\n", "\n").strip().encode("utf-8")


def check_content(data: bytes, allow_placeholder: bool, code: str) -> None:
    decode_nfc(data, code)
    for m in PLACEHOLDER_RE.finditer(data):
        if (not allow_placeholder) or m.group(0) != ALLOWED_PLACEHOLDER:
            fail("PLACEHOLDER", m.group(0).decode("utf-8", "replace"))
    tmp = data.replace(ALLOWED_PLACEHOLDER, b"") if allow_placeholder else data
    if b"{{" in tmp or b"}}" in tmp:
        fail("PLACEHOLDER_BROKEN")
    if URL_RE.search(tmp):
        fail("URL")
    if EMAIL_RE.search(tmp):
        fail("EMAIL")
    if HANDLE_RE.search(tmp):
        fail("HANDLE")
    if PHONE_RE.search(tmp):
        fail("PHONE")
    if DOMAIN_RE.search(tmp):
        fail("BARE_DOMAIN")


def check_url(url: str, expected_host: str, prefix: str) -> None:
    if " " in url or "\t" in url:
        fail("URL_SPACE", url)
    if "\\" in url:
        fail("URL_BACKSLASH", url)
    try:
        raw = url.encode("ascii", "strict")
    except UnicodeEncodeError:
        fail("URL_NON_ASCII", url)
    if b"@" in raw:
        fail("URL_USERINFO", url)
    if b".." in raw:
        fail("URL_DOTDOT", url)
    if re.search(rb"%2e", raw, re.I):
        fail("URL_PERCENT2E", url)
    parts = urlsplit(url)
    if parts.query:
        fail("URL_QUERY", url)
    if parts.fragment:
        fail("URL_FRAGMENT", url)
    if parts.scheme != "https":
        fail("URL_SCHEME", url)
    if not url.startswith("https://"):
        fail("URL_SCHEME", url)
    if parts.username is not None or parts.password is not None:
        fail("URL_USERINFO", url)
    if parts.port is not None:
        fail("URL_PORT", url)
    host = parts.hostname or ""
    if host != expected_host:
        fail("URL_HOST", f"{host} != {expected_host}")
    if expected_host.endswith(".") or host.endswith("."):
        fail("URL_HOST_DOT", host)
    if not prefix.endswith("/"):
        fail("URL_PREFIX_SLASH", prefix)
    if not url.startswith(prefix):
        fail("URL_PREFIX", url)
    rest = url[len(prefix):]
    if not rest:
        fail("URL_PATH", url)
    for seg in rest.split("/"):
        if not PATH_SEGMENT_RE.fullmatch(seg):
            fail("URL_SEGMENT", seg)


def check_changelog(text: bytes) -> str:
    s = decode_nfc(text, "CHANGELOG")
    if len(s) > CHANGELOG_MAX_CHARS:
        fail("CHANGELOG_LENGTH", str(len(s)))
    lines = s.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if len(lines) > CHANGELOG_MAX_LINES:
        fail("CHANGELOG_LINES", str(len(lines)))
    if not s.startswith("changelog:"):
        fail("CHANGELOG_KEY")
    check_content(text, allow_placeholder=False, code="CHANGELOG")
    return s



def normalize_quotes(text: str) -> str:
    return text.translate(QUOTE_MAP)


def basis_map_for(version: str | None) -> tuple[str, dict[tuple[str, str], int]]:
    """Return (label, size map) for a shipped version. Unknown 1.6.x falls back to 1.6.0."""
    if version and version in BASISGROESSEN:
        return version, BASISGROESSEN[version]
    if version:
        try:
            major, minor, _patch = parse_version(version)
        except Reject:
            major, minor = -1, -1
        if major == 1 and minor == 6 and "1.6.0" in BASISGROESSEN:
            return "1.6.0", BASISGROESSEN["1.6.0"]
    if "1.6.0" in BASISGROESSEN:
        return "1.6.0", BASISGROESSEN["1.6.0"]
    return "fehlt", {}


def parse_block_ref(raw: str, what: str) -> tuple[str, str, str]:
    """Parse TYP/Name/value. Names may contain spaces, not slashes."""
    parts = raw.split("/")
    if len(parts) != 3 or parts[0] not in ("ABSCHNITT", "SKILL") or parts[1] == "" or parts[2] == "":
        fail("USAGE", f"{what}: expected TYP/Name/value, got {raw}")
    typ, name, value = parts
    return typ, name, value


def kern_abschnitt_vorhanden(path: Path | None, sprache: str) -> bool:
    """True if the hard-core Updates section is present in --kern-abschnitt."""
    if path is None:
        return False
    data = path.read_bytes()
    text = normalize_quotes(decode_nfc(data, "KERN"))
    titel = KERN_TITEL[sprache]
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped == titel:
            return True
    return False


def check_verweis(blocks: list[Block], sprache: str, kern_path: Path | None) -> None:
    if not kern_abschnitt_vorhanden(kern_path, sprache):
        return
    phrase = VERWEIS_PFLICHT[sprache]
    target = "Über Kind Labs" if sprache == "de" else "About Kind Labs"
    for block in blocks:
        if block.typ == "ABSCHNITT" and block.name == target:
            text = normalize_quotes(decode_nfc(block.body, "TEXT"))
            if phrase not in text:
                fail("PFLICHTSATZ", f"{block.name}: {phrase}")
            return


def split_saetze(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


VERSIONSMARKE_ZEILE_RE = re.compile(
    r"^(?:kind-labs:\s*[A-Za-z0-9.\-]+ [a-z]{2} [0-9]+\.[0-9]+\.[0-9]+|"
    r"<!-- kind-labs: [A-Za-z0-9.\-]+ [a-z]{2} [0-9]+\.[0-9]+\.[0-9]+ -->)\s*$",
    re.M,
)


def strip_versionsmarke(text: str) -> str:
    """Drop kind-labs version-mark lines so a routine bump is not reported as entfernt."""
    return VERSIONSMARKE_ZEILE_RE.sub("", text)


def entfernte_saetze(alt_text: str, neu_text: str) -> list[str]:
    alt_n = strip_versionsmarke(alt_text)
    neu_n = normalize_quotes(strip_versionsmarke(neu_text))
    out: list[str] = []
    for satz in split_saetze(alt_n):
        if normalize_quotes(satz) not in neu_n:
            out.append(satz)
    return out


def check_pflichtsaetze(blocks: list[Block], sprache: str) -> None:
    required = PFLICHTSAETZE.get(sprache, {})
    markers = PFLICHTSATZ_WIDERSPRUCH.get(sprache, ())
    for block in blocks:
        text = decode_nfc(block.body, "TEXT")
        if block.typ == "ABSCHNITT":
            phrases = required.get(block.name)
            if phrases:
                for phrase in phrases:
                    if phrase not in text:
                        fail("PFLICHTSATZ", f"{block.name}: {phrase}")
        folded = text.casefold()
        for marker in markers:
            if marker.casefold() in folded:
                fail("PFLICHTSATZ_WIDERSPRUCH", f"{block.typ} {block.name}: {marker}")


def parse_bloecke_zeile(changelog: str) -> list[str]:
    matches = list(BLOECKE_ZEILE_RE.finditer(changelog))
    if len(matches) == 0:
        fail("BLOECKE_ZEILE_FEHLT")
    if len(matches) > 1:
        fail("BLOECKE_ZEILE_DUPLIKAT")
    rest = matches[0].group(1).strip()
    if rest == "":
        fail("BLOECKE_ZEILE_LEER")
    names = [part.strip() for part in rest.split(",")]
    if any(part == "" for part in names):
        fail("BLOECKE_ZEILE")
    if len(names) != len(set(names)):
        fail("BLOECKE_ZEILE_DUPLIKAT")
    return names


def check_declarations(changelog: str, blocks: list[Block]) -> None:
    declared = parse_bloecke_zeile(changelog)
    declared_set = set(declared)
    payload_set = {block.name for block in blocks}
    for block in blocks:
        if block.name not in declared_set:
            fail("BLOCK_UNDECLARED", f"{block.typ} {block.name}")
    for name in declared:
        if name not in payload_set:
            fail("BLOCK_EXTRA_DECLARED", name)



def skill_live_path(skills_dir: Path, name: str) -> Path:
    return skills_dir / name / "SKILL.md"


def current_file(
    typ: str,
    name: str,
    aktuell_dir: Path | None,
    skills_dir: Path | None,
) -> Path | None:
    """Return the live file for a payload block, or None if it does not exist.

    Skills are read from --aktuell-skills/<name>/SKILL.md (workflows).
    A mirror under --aktuell/SKILL-<name> is a fallback. Sections live under --aktuell.
    """
    if typ == "SKILL" and skills_dir is not None:
        path = skill_live_path(skills_dir, name)
        if path.is_file():
            return path
    if aktuell_dir is not None:
        path = aktuell_dir / block_filename(typ, name)
        if path.is_file():
            return path
    return None


def alt_size(
    aktuell_dir: Path | None,
    typ: str,
    name: str,
    basis_version: str | None = None,
    skills_dir: Path | None = None,
) -> tuple[str, int | None, bool]:
    """Return (alt token, alt_bytes or None, warn_if_fehlt). Live file wins."""
    path = current_file(typ, name, aktuell_dir, skills_dir)
    if path is not None:
        size = path.stat().st_size
        if typ == "SKILL":
            try:  # r3: Vergleichsgroesse ist der Rumpf ohne Host-Kopf
                size = len(skill_datei_zerlegen(path.read_bytes(), name)[0].encode("utf-8"))
            except Reject:
                pass
        return str(size), size, False
    label, mapping = basis_map_for(basis_version)
    basis = mapping.get((typ, name))
    if basis is not None:
        return f"basis-v{label}:{basis}", basis, False
    return "fehlt", None, True


def block_filename(typ: str, name: str) -> str:
    trans = name.replace("\u00dc", "Ue").replace("\u00fc", "ue").replace(" ", "-")
    if not FILENAME_SAFE_RE.fullmatch(trans):
        fail("FILENAME", name)
    fname = f"{typ}-{trans}"
    if not FILENAME_SAFE_RE.fullmatch(fname):
        fail("FILENAME", name)
    return fname


def atomic_write(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def extract_blocks(result: Result, extract_dir: str, skip_names: set[tuple[str, str]] | None = None) -> None:
    dest = Path(extract_dir).resolve()
    if dest.exists():
        fail("EXTRACT_EXISTS", str(dest))
    parent = dest.parent
    if not parent.is_dir():
        fail("EXTRACT_PARENT", str(parent))
    tmp_root = Path(tempfile.mkdtemp(prefix=dest.name + ".tmp-", dir=str(parent)))
    try:
        tmp_resolved = tmp_root.resolve()
        if tmp_resolved.parent != parent.resolve():
            fail("EXTRACT_PATH", str(tmp_root))
        liste_lines: list[str] = []
        skip = set(skip_names or ())
        for block in result.blocks:
            if (block.typ, block.name) in skip:
                continue
            fname = block_filename(block.typ, block.name)
            if fname == "LISTE.txt":
                fail("FILENAME", fname)
            path = (tmp_root / fname).resolve()
            if path.parent != tmp_resolved or path.name != fname:
                fail("EXTRACT_PATH", str(path))
            atomic_write(path, block.angewendet)
            liste_lines.append(f"{fname} {block.angewendet_sha256}\n")
            if block.typ == "SKILL" and block.beschreibung is not None:
                bname = f"{fname}-BESCHREIBUNG"
                if not FILENAME_SAFE_RE.fullmatch(bname) or bname == "LISTE.txt":
                    fail("FILENAME", bname)
                atomic_write((tmp_root / bname).resolve(), block.beschreibung.encode("utf-8"))
                liste_lines.append(f"{bname} {block.beschreibung_sha256}\n")
        atomic_write(tmp_root / "LISTE.txt", "".join(liste_lines).encode("ascii"))
        try:
            os.rename(str(tmp_root), str(dest))
        except FileExistsError:
            fail("EXTRACT_EXISTS", str(dest))
    except BaseException:
        if tmp_root.exists():
            shutil.rmtree(tmp_root, ignore_errors=True)
        raise


def listed_files_to_apply(extract_dir: str | Path) -> list[Path]:
    """Return listed files whose hash matches. Unlisted files are ignored."""
    root = Path(extract_dir).resolve()
    liste = root / "LISTE.txt"
    if not liste.is_file():
        fail("EXTRACT_LISTE")
    text = liste.read_bytes()
    if text.startswith(b"\xef\xbb\xbf") or b"\r" in text:
        fail("EXTRACT_LISTE")
    out: list[Path] = []
    seen: set[str] = set()
    for raw in text.split(b"\n"):
        if raw == b"":
            continue
        try:
            line = raw.decode("ascii")
        except UnicodeDecodeError:
            fail("EXTRACT_LISTE")
        parts = line.split(" ")
        if len(parts) != 2 or not FILENAME_SAFE_RE.fullmatch(parts[0]) or not SHA256_RE.fullmatch(parts[1]):
            fail("EXTRACT_LISTE", line)
        fname, digest = parts
        if fname == "LISTE.txt" or fname in seen:
            fail("EXTRACT_LISTE", fname)
        seen.add(fname)
        path = (root / fname).resolve()
        if path.parent != root or path.name != fname:
            fail("EXTRACT_PATH", fname)
        if not path.is_file():
            fail("EXTRACT_MISSING", fname)
        if sha256_hex(path.read_bytes()) != digest:
            fail("EXTRACT_HASH", fname)
        out.append(path)
    return out


def validate(
    manifest_path: str,
    payload_path: str,
    expected_host: str,
    prefix: str,
    active_version: str,
    vorlage: str,
    sprache: str,
) -> Result:
    if sprache not in ALLOWED_ABSCHNITT_CANON:
        fail("SPRACHE", sprache)
    parse_version(active_version)
    man = read_file(manifest_path, MANIFEST_MAX)
    fields, changelog_b = parse_header(man, MANIFEST_MAGIC, MANIFEST_KEYS)
    if fields["vorlage"] != vorlage:
        fail("VORLAGE", fields["vorlage"])
    if fields["sprache"] != sprache:
        fail("SPRACHE_MISMATCH", fields["sprache"])
    if not DATUM_RE.match(fields["datum"]):
        fail("DATUM", fields["datum"])
    if not SHA256_RE.match(fields["payload_sha256"]):
        fail("SHA256_FORMAT", fields["payload_sha256"])
    folgt = [v.strip() for v in fields["folgt_auf"].split(",")]
    if any(not VERSION_RE.match(v) for v in folgt):
        fail("FOLGT_AUF_FORMAT", fields["folgt_auf"])
    new_ver = fields["version"]
    parse_version(new_ver)
    if not version_newer(new_ver, active_version):
        fail("NOT_NEWER", new_ver)
    if active_version not in folgt:
        fail("FOLGT_AUF", active_version)
    check_url(fields["payload_url"], expected_host, prefix)
    changelog = check_changelog(changelog_b)

    pay = read_file(payload_path, PAYLOAD_MAX)
    actual = sha256_hex(pay)
    if actual != fields["payload_sha256"]:
        fail("PAYLOAD_HASH", actual)
    pfields, rest = parse_header(pay, PAYLOAD_MAGIC, PAYLOAD_KEYS)
    for k in PAYLOAD_KEYS:
        if pfields[k] != fields[k]:
            fail("PAYLOAD_HEADER", k)
    blocks = parse_blocks(rest, sprache, vorlage, new_ver)
    check_pflichtsaetze(blocks, sprache)
    check_declarations(changelog, blocks)
    return Result(
        version=new_ver,
        folgt_auf=folgt,
        payload_sha256=actual,
        changelog=changelog,
        blocks=blocks,
    )


def format_ok(
    result: Result,
    aktuell_dir: Path | None = None,
    basis_version: str | None = None,
    wahlen: list[tuple[str, str, str]] | None = None,
    skills_dir: Path | None = None,
) -> str:
    lines = [
        "KIND-LABS-CHECK-OK/1",
        f"version: {result.version}",
        f"folgt_auf: {','.join(result.folgt_auf)}",
        f"payload_sha256: {result.payload_sha256}",
        f"changelog_sha256: {sha256_hex(result.changelog.encode('utf-8'))}",
    ]
    for typ, name, wahl in wahlen or []:
        lines.append(f"wahl {typ} {name} {wahl}")
    for b in result.blocks:
        lines.append(f"basis_sha256 {b.typ} {b.name} {b.basis_sha256}")
        lines.append(f"angewendet_sha256 {b.typ} {b.name} {b.angewendet_sha256}")
        if b.beschreibung_sha256 is not None:
            lines.append(f"beschreibung_sha256 {b.typ} {b.name} {b.beschreibung_sha256}")
        neu = len(b.angewendet)
        alt, alt_bytes, warn_fehlt = alt_size(
            aktuell_dir, b.typ, b.name, basis_version, skills_dir
        )
        lines.append(f"groesse {b.typ} {b.name} neu={neu} alt={alt}")
        if warn_fehlt:
            lines.append(f"warnung groesse {b.typ} {b.name} alt=fehlt")
        if alt_bytes is not None and alt_bytes > 0 and neu * 2 < alt_bytes:
            lines.append(f"warnung schrumpf {b.typ} {b.name} neu={neu} alt={alt}")
        path = current_file(b.typ, b.name, aktuell_dir, skills_dir)
        if path is not None:
            try:
                alt_text = path.read_bytes().decode("utf-8")
                if b.typ == "SKILL":
                    alt_text = rumpf_text(alt_text)
                neu_text = b.angewendet.decode("utf-8")
            except UnicodeDecodeError:
                alt_text = neu_text = ""
            for satz in entfernte_saetze(alt_text, neu_text):
                shown = satz if len(satz) <= 200 else satz[:197] + "..."
                lines.append(f"entfernt {b.typ} {b.name}: {shown}")
    return "\n".join(lines) + "\n"


def note_pruefen(note_datei: str, note_state: str, seele_skript: str) -> tuple[str, str]:
    """Return ("bleibt", "vN HASH12"), ("entfernt", "vN") or ("entfaellt", CODE). Never raises for a bad note:
    a failing note means the update comes without the note (with notice)."""
    import hashlib
    import subprocess
    import tempfile

    try:
        raw = Path(seele_skript).read_bytes()
    except OSError:
        fail("SEELE_SKRIPT", "nicht lesbar")
    if hashlib.sha256(raw).hexdigest() != SEELE_SKRIPT_SHA:
        fail("SEELE_SKRIPT_HASH")
    with tempfile.TemporaryDirectory() as d:
        kopie = Path(d) / "pruefe_seele.py"
        kopie.write_bytes(raw)
        r = subprocess.run(
            [sys.executable, str(kopie), "notecheck", "--note", note_datei, "--seele-state", note_state],
            capture_output=True, text=True, timeout=60,
        )
    me = re.fullmatch(r"NOTE ENTFERNT note_version=(\d{1,4})\n", r.stdout)
    if r.returncode == 0 and me:
        return "entfernt", f"v{me.group(1)}"  # F16: Nutzer hat die Note entfernt, sie bleibt draussen
    m = re.fullmatch(r"NOTE OK note_version=(\d{1,4}) note_sha256=([0-9a-f]{64})\n", r.stdout)
    if r.returncode == 0 and m:
        return "bleibt", f"v{m.group(1)} {m.group(2)[:12]}"
    code = (r.stdout.strip().split(" ")[0] or "ABBRUCH-UNBEKANNT")[:60]
    return "entfaellt", code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Validate a Kind Labs update pair.")
    p.add_argument("--manifest", required=True)
    p.add_argument("--payload", required=True)
    p.add_argument("--expected-host", required=True)
    p.add_argument("--prefix", required=True)
    p.add_argument("--active-version", required=True)
    p.add_argument("--vorlage", required=True)
    p.add_argument("--sprache", required=True)
    p.add_argument("--extract", default=None, help="Write applied block files into this directory.")
    p.add_argument(
        "--form-url",
        default=None,
        help="Must match the form URL constant in this script; required with --extract.",
    )
    p.add_argument(
        "--aktuell",
        default=None,
        help="Directory with currently applied section files (aktiv/); used for old sizes and hand-edit checks.",
    )
    p.add_argument(
        "--aktuell-skills",
        default=None,
        help="Workflows directory (…/workflows). Skills are read from <dir>/<name>/SKILL.md and checked against angewendet_sha256 SKILL.",
    )
    p.add_argument(
        "--angewendet",
        action="append",
        default=[],
        metavar="TYP/Name/SHA256",
        help="angewendet_sha256 from LISTE.txt or STATE (never basis_sha256) for a block under --aktuell or --aktuell-skills.",
    )
    p.add_argument(
        "--angewendet-beschr",
        action="append",
        default=[],
        metavar="SKILL/Name/SHA256",
        help="r3: beschreibung_sha256 of the applied description (STATE line angewendet_beschreibung_sha256); optional, compared separately from the body.",
    )
    p.add_argument(
        "--wahl",
        action="append",
        default=[],
        metavar="TYP/Name/behalten|uebernehmen",
        help="User choice after a hand conflict. The script never overwrites; it only logs the choice.",
    )
    p.add_argument(
        "--kern-abschnitt",
        default=None,
        help="Path to the hard-core Updates section. If that section is present, the Verweis Pflichtsatz is required.",
    )
    p.add_argument(
        "--basis-version",
        default=None,
        help="Shipped template version whose BASISGROESSEN to use (default: --active-version, 1.6.x falls back to 1.6.0).",
    )
    p.add_argument("--note-datei", default=None, help="1.8.1: seele/aktiv/NOTE.txt")
    p.add_argument("--note-state", default=None, help="1.8.1: seele/STATE-SEELE.txt")
    p.add_argument("--seele-skript", default=None, help="1.8.1: pruefe_seele.py (Hash fest im Skript)")
    return p


def modus_skill(argv: list[str]) -> int:
    """--skill-zerlegen SKILL.md ZIEL | --skill-vergleichen SKILL.md CONTENT [DESCRIPTION] (r3, nur lesen bzw. neuer Ordner)."""
    try:
        modus = argv[0]
        if modus == "--skill-zerlegen":
            if len(argv) != 3:
                fail("USAGE", "--skill-zerlegen SKILL.md ZIEL")
            quelle, ziel = Path(argv[1]), Path(argv[2])
            if not quelle.is_file():
                fail("SKILL_FEHLT", str(quelle))
            rumpf, beschr = skill_datei_zerlegen(quelle.read_bytes(), quelle.parent.name)
            if ziel.exists():
                fail("EXTRACT_EXISTS", str(ziel))
            if not ziel.parent.is_dir():
                fail("EXTRACT_PARENT", str(ziel.parent))
            ziel.mkdir()
            atomic_write(ziel / "content.txt", rumpf_bytes(rumpf))
            if beschr is not None:
                atomic_write(ziel / "description.txt", beschr.encode("utf-8"))
            sys.stdout.write(
                "KIND-LABS-SKILL/1 ZERLEGT\n"
                f"content_sha256 {sha256_hex(rumpf_bytes(rumpf))}\n"
                f"beschreibung_sha256 {sha256_hex(beschr.encode('utf-8')) if beschr is not None else 'fehlt'}\n"
            )
            return 0
        if modus == "--skill-vergleichen":
            if len(argv) not in (3, 4):
                fail("USAGE", "--skill-vergleichen SKILL.md CONTENT [DESCRIPTION]")
            quelle = Path(argv[1])
            if not quelle.is_file():
                fail("SKILL_FEHLT", str(quelle))
            rumpf, beschr = skill_datei_zerlegen(quelle.read_bytes(), quelle.parent.name)
            soll = Path(argv[2]).read_bytes().decode("utf-8")
            if kopf_doppelt(soll) or soll.startswith("---\n"):
                fail("ABWEICHUNG-KOPF", "CONTENT traegt selbst einen Kopf")
            if rumpf_bytes(rumpf) != rumpf_bytes(soll):
                fail("ABWEICHUNG-RUMPF", f"SKILL {quelle.parent.name}")
            status = "nicht-geprueft"
            if len(argv) == 4:
                sd = norm_ws(Path(argv[3]).read_bytes().decode("utf-8"))
                if beschr is None or beschr != sd:
                    fail("ABWEICHUNG-BESCHREIBUNG", f"SKILL {quelle.parent.name}")
                status = "ok"
            sys.stdout.write(f"KIND-LABS-SKILL/1 OK rumpf={sha256_hex(rumpf_bytes(rumpf))} beschreibung={status}\n")
            return 0
        fail("USAGE", modus)
    except Reject as exc:
        sys.stderr.write(f"KIND-LABS-CHECK-FAIL/1 {exc.code}")
        if exc.detail:
            sys.stderr.write(f" {exc.detail}")
        sys.stderr.write("\n")
        return 1
    except OSError as exc:
        sys.stderr.write(f"KIND-LABS-CHECK-FAIL/1 IO {exc}\n")
        return 1
    return 2


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in ("--skill-zerlegen", "--skill-vergleichen"):
        return modus_skill(argv)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if (args.extract is None) != (args.form_url is None):
        sys.stderr.write("KIND-LABS-CHECK-FAIL/1 USAGE --extract and --form-url must be used together\n")
        return 2
    if args.form_url is not None and args.form_url != FORM_URL:
        sys.stderr.write("KIND-LABS-CHECK-FAIL/1 FORM_URL\n")
        return 1
    try:
        result = validate(
            manifest_path=args.manifest,
            payload_path=args.payload,
            expected_host=args.expected_host,
            prefix=args.prefix,
            active_version=args.active_version,
            vorlage=args.vorlage,
            sprache=args.sprache,
        )
        aktuell = Path(args.aktuell) if args.aktuell else None
        if aktuell is not None and not aktuell.is_dir():
            fail("AKTUELL_DIR", str(aktuell))
        skills_dir = Path(args.aktuell_skills) if args.aktuell_skills else None
        if skills_dir is not None and not skills_dir.is_dir():
            fail("AKTUELL_SKILLS_DIR", str(skills_dir))
        if aktuell is not None and skills_dir is None and any(b.typ == "SKILL" for b in result.blocks):
            fail(
                "USAGE",
                "--aktuell-skills required when payload has SKILL and --aktuell is set",
            )
        angew = {}
        for raw in args.angewendet:
            typ, name, digest = parse_block_ref(raw, "--angewendet")
            if not SHA256_RE.fullmatch(digest):
                fail("SHA256_FORMAT", digest)
            if (typ, name) in angew:
                fail("USAGE", f"duplicate --angewendet {typ}/{name}")
            angew[(typ, name)] = digest
        angew_b = {}
        for raw in args.angewendet_beschr:
            typ, name, digest = parse_block_ref(raw, "--angewendet-beschr")
            if typ != "SKILL" or not SHA256_RE.fullmatch(digest):
                fail("USAGE", f"--angewendet-beschr nur SKILL/Name/SHA256: {raw}")
            if (typ, name) in angew_b:
                fail("USAGE", f"duplicate --angewendet-beschr {typ}/{name}")
            angew_b[(typ, name)] = digest
        wahl_map = {}
        for raw in args.wahl:
            typ, name, wert = parse_block_ref(raw, "--wahl")
            if wert not in ("behalten", "uebernehmen"):
                fail("USAGE", f"--wahl must be behalten or uebernehmen, got {wert}")
            if (typ, name) in wahl_map:
                fail("USAGE", f"duplicate --wahl {typ}/{name}")
            wahl_map[(typ, name)] = wert
        for block in result.blocks:
            path = current_file(block.typ, block.name, aktuell, skills_dir)
            if path is None:
                continue
            key = (block.typ, block.name)
            expected = angew.get(key)
            if expected is None and block.typ == "SKILL":
                # 1.8.2: fehlt --angewendet (STATE ohne Hash), gilt der Skill als bekannt, wenn sein installierter Rumpf
                # dem veroeffentlichten Rumpf der aktiven Version entspricht (Abweichung: normaler Konflikt "hand"); ohne Tabelleneintrag "unbekannt".
                expected = VEROEFFENTLICHT_RUMPF.get(args.active_version, {}).get(block.name)
            if expected is None:
                fail("konflikt", f"{block.typ} {block.name} unbekannt")
            raw_live = path.read_bytes()
            live_beschr = None
            if block.typ == "SKILL":
                # r3: Rumpf nach dem Host-Kopf vergleichen (nicht die ganze Datei); Doppelkopf = ABWEICHUNG-KOPF
                live_rumpf, live_beschr = skill_datei_zerlegen(raw_live, block.name)
                actual = sha256_hex(rumpf_bytes(live_rumpf))
            else:
                actual = sha256_hex(raw_live)
            if actual != expected:
                wahl = wahl_map.get(key)
                if wahl is None:
                    fail("konflikt", f"{block.typ} {block.name} hand")
            elif block.typ == "SKILL" and key in angew_b and live_beschr is not None:
                if sha256_hex(live_beschr.encode("utf-8")) != angew_b[key] and wahl_map.get(key) is None:
                    fail("konflikt", f"{block.typ} {block.name} hand-beschreibung")
        # --wahl without a matching hand conflict is still logged, but cannot
        # bypass a missing --angewendet (handled above).
        kern = Path(args.kern_abschnitt) if args.kern_abschnitt else None
        if kern is not None and not kern.is_file():
            fail("KERN_ABSCHNITT", str(kern))
        check_verweis(result.blocks, args.sprache, kern)
        wahlen = [(t, n, w) for (t, n), w in wahl_map.items()]
        skip = {(t, n) for (t, n), w in wahl_map.items() if w == "behalten"}
        note_status = None
        note_args = (args.note_datei, args.note_state, args.seele_skript)
        if any(note_args) and not all(note_args):
            fail("USAGE", "--note-datei, --note-state and --seele-skript together")
        if all(note_args):
            note_status = note_pruefen(*note_args)
        if args.extract is not None:
            extract_blocks(result, args.extract, skip_names=skip)
    except Reject as exc:
        sys.stderr.write(f"KIND-LABS-CHECK-FAIL/1 {exc.code}")
        if exc.detail:
            sys.stderr.write(f" {exc.detail}")
        sys.stderr.write("\n")
        return 1
    except OSError as exc:
        sys.stderr.write(f"KIND-LABS-CHECK-FAIL/1 IO {exc}\n")
        return 1
    basis_v = args.basis_version or args.active_version
    out = format_ok(result, aktuell, basis_v, wahlen, skills_dir)
    skills = [b.name for b in result.blocks if b.typ == "SKILL"]
    skill_text = ("; Skills: " + ", ".join(skills)) if skills else ""
    if note_status is None:
        out += "note: keine\n"
        out += f"ja_text: Vorlage {result.version} ({result.payload_sha256[:12]}){skill_text}; keine Persoenliche Note\n"
    elif note_status[0] == "bleibt":
        out += f"note: bleibt {note_status[1]}\n"
        v, h = note_status[1].split(" ")
        out += (f"ja_text: Vorlage {result.version} ({result.payload_sha256[:12]}){skill_text}; "
                f"Note {v} ({h}) bleibt unveraendert\n")
        out += "g4: zusammengesetzt (pruefe_seele.py zusammensetzen nach Uebernahme)\n"
    elif note_status[0] == "entfernt":
        out += f"note: entfernt {note_status[1]}\n"
        out += (f"ja_text: Vorlage {result.version} ({result.payload_sha256[:12]}){skill_text}; "
                f"keine Persoenliche Note (von dir entfernt, bleibt entfernt)\n")
        out += "g4: ohne-note-entfernt (pruefe_seele.py zusammensetzen --ohne-note, kein Hinweis zur Note)\n"
    else:
        out += f"note: entfaellt {note_status[1]}\n"
        out += (f"ja_text: Vorlage {result.version} ({result.payload_sha256[:12]}){skill_text}; "
                f"Persoenliche Note besteht die Pruefung nicht mehr ({note_status[1]}) und entfaellt\n")
        out += "g4: ohne-note (pruefe_seele.py zusammensetzen --ohne-note)\n"
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
