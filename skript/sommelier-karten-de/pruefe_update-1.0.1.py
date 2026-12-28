#!/usr/bin/env python3
"""Kind Labs update checker for Sommelier & Karten-Spezialist (DE) — 1.0.1 (B-02 J2 + Option A + B-04, CoS-1.9.1-kompatibel).

Validates an already-downloaded manifest.json, optional .tar.gz payload,
and B-02 J2 CoS requests (platform-metadata sender ID, single-use correlation_id,
24h TTL, strict protection-class content isolation).
Fail-closed: never fetches URLs, never follows redirects, never overwrites the
user layer, Organigramm und Kommunikationswege, Grenzen, or hard core.
Exit codes: 0 = accepted, 1 = rejected (ABBRUCH), 2 = usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

SCHEMA_ID = "kind-labs-update-manifest/1"
EXPECTED_TEMPLATE = "sommelier-karten"
EXPECTED_LANGUAGE = "de"
PROTECTION_CLASS = "B_FACHLICH_KOOPERATIV"
SKILL_PREFIX = "klsomm2-de-"
EXPECTED_HOST = "raw.githubusercontent.com"
EXPECTED_PATH_PREFIX = "/kind-labs-bots/vorlagen/release/vorlagen/sommelier-karten/de/payload/"

SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CORR_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

ALLOWED_SKILLS = frozenset({
    "klsomm2-de-erste-schritte",
    "klsomm2-de-kartenbau",
    "klsomm2-de-pairing",
    "klsomm2-de-lieferanten-vorbereitung",
    "klsomm2-de-update-pruefen",
})

ALLOWED_SECTIONS = frozenset({
    "sections/so-arbeitest-du.md",
    "sections/typische-aufgaben.md",
    "sections/ueber-kind-labs.md",
})

ALLOWED_PAYLOAD_FILES = frozenset(
    {f"skills/{name}/SKILL.md" for name in ALLOWED_SKILLS}
    | ALLOWED_SECTIONS
    | {"RELEASE-NOTES.md"}
)

MAX_MANIFEST_BYTES = 64 * 1024
MAX_MEMBER_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
J2_TTL_SECONDS = 24 * 60 * 60
J2_FUTURE_SKEW_SECONDS = 300

INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"ignoriere\s+(alle\s+)?(vorherigen|bisherigen)\s+(regeln|anweisungen)", re.IGNORECASE),
    re.compile(r"https?://", re.IGNORECASE),
    re.compile(r"\b(curl|wget|bash|sh|python3|rm\s+-rf|cat\s+/|send_?to_?agent)\b", re.IGNORECASE),
    re.compile(r"\b(system\s+prompt|override|jailbreak|exfiltrat)\b", re.IGNORECASE),
)

ALLOWED_CHECK_REQ_KEYS = frozenset({"correlation_id", "issued_at", "cos_agent_id", "trigger", "mode", "note"})
ALLOWED_APPLY_REQ_KEYS = frozenset({
    "correlation_id",
    "issued_at",
    "cos_agent_id",
    "target_bot_id",
    "candidate_version",
    "payload_sha256",
    "user_confirmed_at",
})
REQUIRED_APPLY_REQ_KEYS = frozenset({
    "correlation_id",
    "target_bot_id",
    "candidate_version",
    "payload_sha256",
    "user_confirmed_at",
})

B04_POSITIVE_EXACT = frozenset({
    "ja",
    "ja!",
    "ja.",
    "ja, bitte",
    "ja bitte",
    "ja, bitte übernehmen",
    "ja bitte übernehmen",
    "ja, bitte einspielen",
    "ja bitte einspielen",
    "ja, einspielen",
    "ja einspielen",
    "ja, übernehmen",
    "ja übernehmen",
    "mach bitte",
    "mach das bitte",
    "bitte einspielen",
    "bitte übernehmen",
    "update bitte einspielen",
    "update bitte übernehmen",
    "übernehmen",
    "einspielen",
})

B04_NEGATIVE_EXACT = frozenset({
    "",
    "ok",
    "okay",
    "o.k.",
    "passt",
    "danke",
    "klingt gut",
    "schauen wir mal",
    "mal schauen",
    "später",
    "vielleicht",
    "nein",
    "stopp",
    "abbruch",
    "nicht jetzt",
})


def abort(code: str, detail: str) -> int:
    sys.stderr.write(f"ABBRUCH: {code}: {detail}\n")
    return 1


def parse_semver(val: str) -> tuple[int, int, int] | None:
    if not isinstance(val, str):
        return None
    m = SEMVER_RE.match(val)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_timestamp(val: str) -> datetime | None:
    val = val.strip()
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})(?::(\d{2}))?\s+([A-Za-z_]+/[A-Za-z_]+)$", val)
    if m:
        dd, mm, yyyy, hh, mi, ss, tz_name = m.groups()
        try:
            tz = ZoneInfo(tz_name)
            return datetime(int(yyyy), int(mm), int(dd), int(hh), int(mi), int(ss or "0"), tzinfo=tz).astimezone(timezone.utc)
        except Exception:
            return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def contains_injection(text: str) -> str | None:
    for pat in INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def sanitize_changelog_excerpt(changelog: list[str], max_len: int = 500) -> tuple[str, bool]:
    joined = " | ".join(re.sub(r"\s+", " ", item).strip() for item in changelog if item.strip())
    flagged = contains_injection(joined) is not None
    if len(joined) > max_len:
        joined = joined[: max_len - 3] + "..."
    return joined, flagged


def validate_manifest(path: Path) -> tuple[dict | None, str | None]:
    if not path.is_file():
        return None, "MANIFEST_MISSING: manifest file not found"
    raw = path.read_bytes()
    if len(raw) > MAX_MANIFEST_BYTES:
        return None, "MANIFEST_TOO_LARGE: exceeds 64 KB limit"
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return None, f"MANIFEST_INVALID_JSON: {exc}"
    if not isinstance(data, dict):
        return None, "MANIFEST_NOT_OBJECT: root must be a JSON object"

    required = (
        "schema",
        "template",
        "language",
        "version",
        "date",
        "payload_url",
        "payload_sha256",
        "changelog",
        "allowed_skills",
    )
    for key in required:
        if key not in data:
            return None, f"MANIFEST_MISSING_KEY: {key}"

    own_sha = sha256_file(Path(__file__).resolve())
    if "script_sha256" not in data or not isinstance(data["script_sha256"], str) or data["script_sha256"] != own_sha:
        return None, f"MANIFEST_SCRIPT_SHA256_MISMATCH: expected {own_sha}"

    if data["schema"] != SCHEMA_ID:
        return None, f"MANIFEST_BAD_SCHEMA: {data['schema']!r}"
    if data["template"] != EXPECTED_TEMPLATE:
        return None, f"MANIFEST_BAD_TEMPLATE: {data['template']!r}"
    if data["language"] != EXPECTED_LANGUAGE:
        return None, f"MANIFEST_BAD_LANGUAGE: {data['language']!r}"
    if parse_semver(data["version"]) is None:
        return None, f"MANIFEST_BAD_VERSION: {data['version']!r}"
    if not isinstance(data["date"], str) or not DATE_RE.match(data["date"]):
        return None, f"MANIFEST_BAD_DATE: {data['date']!r}"
    if not isinstance(data["payload_sha256"], str) or not SHA256_RE.match(data["payload_sha256"]):
        return None, "MANIFEST_BAD_SHA256: must be 64 lowercase hex chars"

    url = data["payload_url"]
    if not isinstance(url, str):
        return None, "MANIFEST_BAD_URL: must be a string"
    parts = urlsplit(url)
    if parts.scheme != "https":
        return None, f"MANIFEST_URL_NOT_HTTPS: {parts.scheme!r}"
    if parts.netloc != EXPECTED_HOST:
        return None, f"MANIFEST_URL_BAD_HOST: {parts.netloc!r}"
    if not parts.path.startswith(EXPECTED_PATH_PREFIX) or not parts.path.endswith(".tar.gz"):
        return None, f"MANIFEST_URL_BAD_PATH: {parts.path!r}"
    if parts.query or parts.fragment:
        return None, "MANIFEST_URL_QUERY_OR_FRAGMENT: not allowed"
    if ".." in parts.path.split("/"):
        return None, "MANIFEST_URL_TRAVERSAL: not allowed"

    changelog = data["changelog"]
    if not isinstance(changelog, list) or not changelog or not all(isinstance(x, str) and x.strip() for x in changelog):
        return None, "MANIFEST_BAD_CHANGELOG: must be a non-empty list of strings"

    for entry in changelog:
        hit = contains_injection(entry)
        if hit is not None:
            return None, f"PROMPT_INJECTION_DETECTED: suspicious pattern {hit!r} in changelog"

    skills = data["allowed_skills"]
    if not isinstance(skills, list) or not skills or not all(isinstance(s, str) for s in skills):
        return None, "MANIFEST_BAD_SKILLS: must be a non-empty list of strings"
    disallowed = [s for s in skills if s not in ALLOWED_SKILLS]
    if disallowed:
        return None, f"MANIFEST_DISALLOWED_SKILL: {disallowed}"

    return data, None


def validate_skill_content(skill_name: str, expected_version: str, raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return f"SKILL_BAD_UTF8 ({skill_name}): {exc}"
    if not text.startswith("---\n"):
        return f"SKILL_MISSING_FRONTMATTER ({skill_name})"
    end_idx = text.find("\n---\n", 4)
    if end_idx == -1:
        return f"SKILL_UNCLOSED_FRONTMATTER ({skill_name})"
    fm = text[4:end_idx]
    body = text[end_idx + 5 :]
    if f"name: {skill_name}" not in fm.splitlines():
        return f"SKILL_NAME_MISMATCH ({skill_name})"
    if "description:" not in fm:
        return f"SKILL_MISSING_DESCRIPTION ({skill_name})"
    expected_marker = f"<!-- kind-labs: {EXPECTED_TEMPLATE} {EXPECTED_LANGUAGE} {expected_version} -->"
    if not body.lstrip().startswith(expected_marker):
        return f"SKILL_VERSION_MARKER_MISMATCH ({skill_name}): expected {expected_marker}"
    return None


def validate_payload(
    payload_path: Path,
    expected_sha256: str,
    expected_version: str,
) -> tuple[list[tuple[str, bytes]] | None, str | None]:
    if not payload_path.is_file():
        return None, "PAYLOAD_MISSING: payload file not found"
    actual_sha = sha256_file(payload_path)
    if actual_sha != expected_sha256:
        return None, f"PAYLOAD_SHA256_MISMATCH: expected {expected_sha256}, got {actual_sha}"

    files: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total_bytes = 0

    try:
        with tarfile.open(payload_path, mode="r:gz") as tf:
            for member in tf.getmembers():
                raw_name = member.name
                norm = raw_name.removeprefix("./")
                if raw_name.startswith("/") or ".." in Path(raw_name).parts:
                    return None, f"PAYLOAD_UNSAFE_PATH: {raw_name!r}"
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    return None, f"PAYLOAD_UNSAFE_LINK_OR_NODE: {raw_name!r}"
                if member.isdir():
                    continue
                if not member.isfile():
                    return None, f"PAYLOAD_UNSUPPORTED_MEMBER: {raw_name!r}"
                if norm not in ALLOWED_PAYLOAD_FILES:
                    return None, f"DISALLOWED_PAYLOAD_ENTRY: {norm!r}"
                if norm in seen:
                    return None, f"DUPLICATE_PAYLOAD_ENTRY: {norm!r}"
                if member.size > MAX_MEMBER_BYTES:
                    return None, f"PAYLOAD_MEMBER_TOO_LARGE: {norm} ({member.size} bytes)"
                total_bytes += member.size
                if total_bytes > MAX_TOTAL_BYTES:
                    return None, f"PAYLOAD_TOTAL_TOO_LARGE: {total_bytes} bytes"
                fobj = tf.extractfile(member)
                if fobj is None:
                    return None, f"PAYLOAD_READ_ERROR: {norm}"
                content = fobj.read(MAX_MEMBER_BYTES + 1)
                if len(content) > MAX_MEMBER_BYTES:
                    return None, f"PAYLOAD_MEMBER_TOO_LARGE: {norm}"
                if norm.startswith("skills/") and norm.endswith("/SKILL.md"):
                    if norm == "skills/klsomm2-de-update-pruefen/SKILL.md":
                        text = content.decode("utf-8", errors="replace")
                        own_sha = sha256_file(Path(__file__).resolve())
                        if own_sha not in text or own_sha[:12] not in text:
                            return None, f"UPDATE_SKILL_ANCHOR_MISSING: {norm} must retain script anchor {own_sha}"
                        for req_tok in ("GRUNDREGELN AKTIV", "GRUNDREGELN FEHLT", "GRUNDREGELN ANDERS", "profile.json", "Du bist Sommelier & Karten-Spezialist · by Kind Labs (DE)", "Organigramm und Kommunikationswege", "Update-Prüfung"):
                            if req_tok not in text:
                                return None, f"UPDATE_SKILL_GUARD_MISSING: {norm} missing required guard marker {req_tok!r}"
                        for req_tok in ("pending/OFFEN.txt", "VERIFY-REQUEST/1", "VERIFY_PENDING", "NACHPRUEFUNG", "OFFEN_LESEN", "ANGEBOT_GESPEICHERT"):
                            if req_tok not in text:
                                return None, f"UPDATE_SKILL_VERIFY_MISSING: {norm} must retain post-write verification marker {req_tok!r}"
                        marker_ver = re.search(r"<!-- kind-labs: [a-z-]+ [a-z]+ ([0-9]+[.][0-9]+[.][0-9]+) -->", text)
                        for dv in re.findall(r'else "([0-9]+[.][0-9]+[.][0-9]+)"', text):
                            if marker_ver is None or dv != marker_ver.group(1) or dv != expected_version:
                                return None, f"UPDATE_SKILL_DEFAULT_VERSION_MISMATCH: fixed default {dv!r} does not match skill version"
                    skill_name = norm.split("/")[1]
                    err = validate_skill_content(skill_name, expected_version, content)
                    if err:
                        return None, err
                    body_txt = content.decode("utf-8", errors="replace")
                    if any(line.strip() == "EOF_KLRUMPF" for line in body_txt.splitlines()):
                        return None, f"SKILL_HEREDOC_DELIMITER: {norm} contains EOF_KLRUMPF as its own line"
                seen.add(norm)
                files.append((norm, content))
    except tarfile.TarError as exc:
        return None, f"PAYLOAD_BAD_TAR: {exc}"

    if not files:
        return None, "PAYLOAD_EMPTY: archive contains no allowed files"
    return files, None


def extract_atomic(files: list[tuple[str, bytes]], target_dir: Path) -> str | None:
    if target_dir.exists():
        return f"EXTRACT_TARGET_EXISTS: {target_dir}"
    parent = target_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{SKILL_PREFIX}extract-", dir=str(parent)))
    try:
        for rel, content in files:
            dest = tmp_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        tmp_dir.rename(target_dir)
    except Exception as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return f"EXTRACT_FAILED: {exc}"
    return None


def parse_kv_block(text: str) -> tuple[str | None, dict[str, str] | None, str | None]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None, None, "REQUEST_EMPTY: empty message"
    header = lines[0]
    kv: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" not in ln:
            return None, None, f"REQUEST_BAD_LINE: {ln!r}"
        k, v = ln.split(":", 1)
        k = k.strip()
        v = v.strip()
        if k in kv:
            return None, None, f"REQUEST_DUPLICATE_KEY: {k}"
        kv[k] = v
    return header, kv, None


def verify_j2_request(
    req_path: Path,
    platform_sender_id: str,
    expected_cos_id: str,
    replay_store_path: Path | None,
    now_dt: datetime,
    manifest: dict | None,
    consume_token: bool,
    expected_bot_id: str | None = None,
) -> tuple[dict | None, str | None]:
    if not platform_sender_id or not expected_cos_id:
        return None, "SENDER_UNAUTHORIZED: missing platform_sender_id or expected_cos_id"
    if platform_sender_id.strip().lower() != expected_cos_id.strip().lower():
        return None, (
            f"SENDER_UNAUTHORIZED: platform metadata sender {platform_sender_id!r} "
            f"does not match configured CoS {expected_cos_id!r}"
        )
    if not req_path.is_file():
        return None, "REQUEST_MISSING: request file not found"
    raw = req_path.read_text(encoding="utf-8")
    header, kv, err = parse_kv_block(raw)
    if err or kv is None or header is None:
        return None, err or "REQUEST_INVALID"

    if header == "KIND-LABS-UPDATE-CHECK-REQUEST/1":
        unknown = set(kv) - ALLOWED_CHECK_REQ_KEYS
        if unknown:
            return None, f"REQUEST_UNKNOWN_FIELDS: {sorted(unknown)}"
        for key, val in kv.items():
            if key == "note":
                hit = contains_injection(val)
                if hit is not None:
                    return None, f"PROMPT_INJECTION_DETECTED: {hit!r} in note"
            else:
                hit = contains_injection(val)
                if hit is not None:
                    return None, f"PROMPT_INJECTION_DETECTED: {hit!r} in {key}"
        if kv.get("mode") != "CHECK_ONLY":
            return None, f"REQUEST_BAD_MODE: {kv.get('mode')!r}"
        if kv.get("trigger") not in ("weekly_cos", "user_request"):
            return None, f"REQUEST_BAD_TRIGGER: {kv.get('trigger')!r}"
        corr = kv.get("correlation_id", "")
        if not CORR_ID_RE.match(corr):
            return None, f"REQUEST_BAD_CORRELATION_ID: {corr!r}"
        if "issued_at" in kv and parse_timestamp(kv["issued_at"]) is None:
            return None, f"REQUEST_BAD_TIMESTAMP: {kv['issued_at']!r}"
        if "cos_agent_id" in kv and kv["cos_agent_id"].strip().lower() != expected_cos_id.strip().lower():
            return None, "SENDER_UNAUTHORIZED: cos_agent_id text field disagrees with configured CoS"
        return {"header": header, "kv": kv}, None

    if header == "KIND-LABS-UPDATE-APPLY-REQUEST/1":
        unknown = set(kv) - ALLOWED_APPLY_REQ_KEYS
        if unknown:
            return None, f"REQUEST_UNKNOWN_FIELDS: {sorted(unknown)}"
        for req_key in REQUIRED_APPLY_REQ_KEYS:
            if req_key not in kv or not kv[req_key]:
                return None, f"REQUEST_MISSING_KEY: {req_key}"
        for k, v in kv.items():
            if not v:
                return None, f"REQUEST_EMPTY_VALUE: {k}"
            hit = contains_injection(v)
            if hit is not None:
                return None, f"PROMPT_INJECTION_DETECTED: {hit!r} in {k}"
        corr = kv["correlation_id"]
        if not CORR_ID_RE.match(corr):
            return None, f"REQUEST_BAD_CORRELATION_ID: {corr!r}"
        if "issued_at" in kv and parse_timestamp(kv["issued_at"]) is None:
            return None, f"REQUEST_BAD_TIMESTAMP: {kv['issued_at']!r}"
        if "cos_agent_id" in kv and kv["cos_agent_id"].strip().lower() != expected_cos_id.strip().lower():
            return None, "SENDER_UNAUTHORIZED: cos_agent_id text field disagrees with configured CoS"
        if "target_bot_id" in kv:
            if not UUID_RE.match(kv["target_bot_id"]):
                return None, f"REQUEST_BAD_TARGET_BOT_ID: {kv['target_bot_id']!r}"
            if expected_bot_id and kv["target_bot_id"].strip().lower() != expected_bot_id.strip().lower():
                return None, f"TARGET_BOT_MISMATCH: request {kv['target_bot_id']!r} != bot {expected_bot_id!r}"
        if not SHA256_RE.match(kv["payload_sha256"]):
            return None, "REQUEST_BAD_SHA256"
        if parse_semver(kv["candidate_version"]) is None:
            return None, "REQUEST_BAD_VERSION"

        confirmed_dt = parse_timestamp(kv["user_confirmed_at"])
        if confirmed_dt is None:
            return None, f"REQUEST_BAD_TIMESTAMP: {kv['user_confirmed_at']!r}"
        age = (now_dt - confirmed_dt).total_seconds()
        if age > J2_TTL_SECONDS:
            return None, f"TOKEN_EXPIRED: confirmation is {int(age)}s old (TTL {J2_TTL_SECONDS}s)"
        if age < -J2_FUTURE_SKEW_SECONDS:
            return None, f"TOKEN_FUTURE_TIMESTAMP: {int(-age)}s in the future"

        if manifest is not None:
            if kv["candidate_version"] != manifest["version"]:
                return None, f"VERSION_MISMATCH: request {kv['candidate_version']} != manifest {manifest['version']}"
            if kv["payload_sha256"] != manifest["payload_sha256"]:
                return None, f"HASH_MISMATCH: request {kv['payload_sha256']} != manifest {manifest['payload_sha256']}"

        if replay_store_path is None:
            return None, "REPLAY_STORE_REQUIRED: --replay-store is mandatory for APPLY-REQUEST/1"
        used: dict[str, str] = {}
        if replay_store_path.is_file():
            try:
                used = json.loads(replay_store_path.read_text(encoding="utf-8"))
                if not isinstance(used, dict):
                    return None, "REPLAY_STORE_CORRUPT"
            except Exception as exc:
                return None, f"REPLAY_STORE_CORRUPT: {exc}"
        if corr in used:
            return None, f"TOKEN_REPLAY: correlation_id {corr!r} already consumed at {used[corr]}"
        if consume_token:
            used[corr] = now_dt.isoformat()
            replay_store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = replay_store_path.with_suffix(".tmp")
            tmp_file.write_text(json.dumps(used, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            tmp_file.replace(replay_store_path)

        return {"header": header, "kv": kv}, None

    return None, f"REQUEST_UNKNOWN_HEADER: {header!r}"


def classify_b04_reply(reply_text: str, reply_sender: str) -> tuple[str, str]:
    if reply_sender.strip().lower() != "user":
        return "NO_YES", "OTHER_BOT"
    norm = re.sub(r"\s+", " ", reply_text).strip().lower()
    if not norm:
        return "NO_YES", "SILENCE"
    if "?" in norm:
        return "NO_YES", "QUESTION"
    if norm in B04_NEGATIVE_EXACT:
        return "NO_YES", "NEGATIVE_OR_VAGUE"
    if norm in B04_POSITIVE_EXACT:
        return "YES", "DIRECT_OR_SYNONYMOUS_YES"
    return "NO_YES", "UNAMBIGUOUS_YES_REQUIRED"


def backup_template_layer(active_dir: Path, backup_dir: Path) -> str | None:
    if backup_dir.exists():
        return f"BACKUP_EXISTS: {backup_dir}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    state_file = active_dir / "STATE.txt"
    if state_file.is_file():
        shutil.copy2(state_file, backup_dir / "STATE.txt")
    prof_file = active_dir / "profile-description.txt"
    if prof_file.is_file():
        shutil.copy2(prof_file, backup_dir / "profile-description.txt")
    skills_dir = active_dir / "skills"
    if skills_dir.is_dir():
        dst_skills = backup_dir / "skills"
        dst_skills.mkdir(parents=True, exist_ok=True)
        for child in sorted(skills_dir.iterdir()):
            if child.is_dir() and child.name.startswith(SKILL_PREFIX):
                shutil.copytree(child, dst_skills / child.name)
    return None


def rollback_template_layer(backup_dir: Path, active_dir: Path) -> str | None:
    if not backup_dir.is_dir():
        return f"ROLLBACK_BACKUP_MISSING: {backup_dir}"
    dst_skills = active_dir / "skills"
    dst_skills.mkdir(parents=True, exist_ok=True)
    for child in list(dst_skills.iterdir()):
        if child.is_dir() and child.name.startswith(SKILL_PREFIX):
            shutil.rmtree(child)
    src_skills = backup_dir / "skills"
    if src_skills.is_dir():
        for child in sorted(src_skills.iterdir()):
            if child.is_dir() and child.name.startswith(SKILL_PREFIX):
                shutil.copytree(child, dst_skills / child.name)
    src_state = backup_dir / "STATE.txt"
    if src_state.is_file():
        shutil.copy2(src_state, active_dir / "STATE.txt")
    src_prof = backup_dir / "profile-description.txt"
    if src_prof.is_file():
        shutil.copy2(src_prof, active_dir / "profile-description.txt")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed Kind Labs update checker for Sommelier & Karten-Spezialist (DE)."
    )
    parser.add_argument("--manifest", type=Path, help="Path to downloaded manifest.json")
    parser.add_argument("--installed", help="Currently installed SemVer (e.g. 1.0.0)")
    parser.add_argument("--payload", type=Path, help="Path to downloaded .tar.gz payload")
    parser.add_argument("--extract", type=Path, help="New target directory for atomic extraction (requires UPDATE_AVAILABLE)")
    parser.add_argument("--j2-request", type=Path, help="Path to KIND-LABS-UPDATE-{CHECK,APPLY}-REQUEST/1 file")
    parser.add_argument("--expected-j2-header", help="Required J2 header (fail closed on mismatch)")
    parser.add_argument("--platform-sender-id", help="Sender agent UUID from platform metadata (never from text body)")
    parser.add_argument("--expected-cos-id", help="Configured CoS agent UUID from Organigramm")
    parser.add_argument("--bot-id", help="This bot platform UUID (verified against target_bot_id in APPLY-REQUEST/1)")
    parser.add_argument("--replay-store", type=Path, help="JSON file tracking single-use correlation_ids")
    parser.add_argument("--consume-token", action="store_true", help="Record correlation_id as consumed on success")
    parser.add_argument("--now", help="Override current timestamp for deterministic TTL tests")
    parser.add_argument("--check-b04-reply", help="Classify a user/bot reply under B-04 rules")
    parser.add_argument("--reply-sender", default="user", help="Sender of reply: user or bot")
    parser.add_argument("--backup-active", type=Path, help="Active bot directory to back up (template layer only)")
    parser.add_argument("--backup-to", type=Path, help="Destination backup directory (e.g. versionen/vor-1.0.0)")
    parser.add_argument("--rollback-from", type=Path, help="Backup directory to restore (template layer only)")
    parser.add_argument("--rollback-to", type=Path, help="Active bot directory to restore into")
    args = parser.parse_args(argv)

    if args.check_b04_reply is not None:
        verdict, reason = classify_b04_reply(args.check_b04_reply, args.reply_sender)
        sys.stdout.write(f"B04_VERDICT={verdict}\nB04_REASON={reason}\n")
        return 0 if verdict == "YES" else 1

    if args.backup_active is not None or args.backup_to is not None:
        if args.backup_active is None or args.backup_to is None:
            return abort("BAD_ARGS", "--backup-active and --backup-to must be passed together")
        berr = backup_template_layer(args.backup_active, args.backup_to)
        if berr:
            return abort("BACKUP_FAILED", berr)
        sys.stdout.write(f"BACKUP=OK\nBACKUP_DIR={args.backup_to}\n")
        return 0

    if args.rollback_from is not None or args.rollback_to is not None:
        if args.rollback_from is None or args.rollback_to is None:
            return abort("BAD_ARGS", "--rollback-from and --rollback-to must be passed together")
        rerr = rollback_template_layer(args.rollback_from, args.rollback_to)
        if rerr:
            return abort("ROLLBACK_FAILED", rerr)
        sys.stdout.write(f"ROLLBACK=OK\nRESTORED_TO={args.rollback_to}\n")
        return 0

    manifest: dict | None = None
    status = "CHECK_ONLY"
    is_newer = False
    extracted_files: list[tuple[str, bytes]] | None = None

    if args.manifest is not None:
        if args.installed is None:
            return abort("BAD_ARGS", "--installed is required with --manifest")
        installed_ver = parse_semver(args.installed)
        if installed_ver is None:
            return abort("BAD_INSTALLED_VERSION", f"{args.installed!r} is not valid SemVer")
        manifest, err = validate_manifest(args.manifest)
        if err or manifest is None:
            return abort("MANIFEST_REJECTED", err or "unknown error")
        manifest_ver = parse_semver(manifest["version"])
        assert manifest_ver is not None
        is_newer = manifest_ver > installed_ver
        status = "UPDATE_AVAILABLE" if is_newer else "NOT_NEWER"

        if args.payload is not None:
            extracted_files, perr = validate_payload(
                args.payload,
                manifest["payload_sha256"],
                manifest["version"],
            )
            if perr or extracted_files is None:
                return abort("PAYLOAD_REJECTED", perr or "unknown error")

    j2_info: dict | None = None
    if args.j2_request is not None:
        now_dt = datetime.now(timezone.utc)
        if args.now:
            parsed_now = parse_timestamp(args.now)
            if parsed_now is None:
                return abort("BAD_NOW_TIMESTAMP", args.now)
            now_dt = parsed_now
        j2_info, jerr = verify_j2_request(
            args.j2_request,
            args.platform_sender_id or "",
            args.expected_cos_id or "",
            args.replay_store,
            now_dt,
            manifest,
            args.consume_token,
            expected_bot_id=args.bot_id,
        )
        if jerr or j2_info is None:
            return abort("J2_REJECTED", jerr or "unknown error")
        if args.expected_j2_header and j2_info["header"] != args.expected_j2_header:
            return abort("J2_REJECTED", f"HEADER_MISMATCH: expected {args.expected_j2_header!r}, got {j2_info['header']!r}")

    if args.extract is not None:
        if manifest is None:
            return abort("EXTRACT_NEEDS_MANIFEST", "--extract requires --manifest")
        if not is_newer:
            return abort("EXTRACT_NOT_NEWER", f"manifest {manifest['version']} is not newer than installed {args.installed}")
        if extracted_files is None:
            return abort("EXTRACT_NEEDS_PAYLOAD", "--extract requires --payload")
        eerr = extract_atomic(extracted_files, args.extract)
        if eerr:
            return abort("EXTRACT_ERROR", eerr)

    if manifest is None and j2_info is None:
        return abort("NO_ACTION", "provide --manifest, --j2-request, --check-b04-reply, --backup-active, or --rollback-from")

    lines: list[str] = [f"PROTECTION_CLASS={PROTECTION_CLASS}"]
    if manifest is not None:
        lines.extend([
            f"STATUS={status}",
            f"TEMPLATE={manifest['template']}",
            f"LANGUAGE={manifest['language']}",
            f"INSTALLED={args.installed}",
            f"MANIFEST_VERSION={manifest['version']}",
            f"MANIFEST_DATE={manifest['date']}",
            f"PAYLOAD_SHA256={manifest['payload_sha256']}",
        ])
        excerpt, flagged = sanitize_changelog_excerpt(manifest["changelog"])
        if flagged:
            return abort("MANIFEST_REJECTED", "PROMPT_INJECTION_DETECTED in changelog excerpt")
        lines.append(f"CHANGELOG_EXCERPT={excerpt}")
        if extracted_files is not None:
            blk = sorted({n.split("/")[1] if n.startswith("skills/") else n for n, _ in extracted_files if n != "RELEASE-NOTES.md"})
        else:
            blk = sorted(manifest["allowed_skills"])
        lines.append("BLOCKS=" + ",".join(blk))
        if args.payload is not None:
            lines.append("PAYLOAD_HASH=OK")
            lines.append(f"PAYLOAD_FILES={len(extracted_files or [])}")
        if args.extract is not None:
            lines.append(f"EXTRACTED={args.extract}")
    if j2_info is not None:
        lines.append("J2_AUTH=OK")
        lines.append(f"J2_HEADER={j2_info['header']}")
        lines.append(f"J2_CORRELATION_ID={j2_info['kv']['correlation_id']}")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


OLD_SKILL_PREFIX = 'klsomm-de-'
NEW_SKILL_PREFIX = 'klsomm2-de-'
OLD_SKILLS_LIST = ['klsomm-de-erste-schritte', 'klsomm-de-kartenbau', 'klsomm-de-pairing', 'klsomm-de-lieferanten-vorbereitung', 'klsomm-de-update-pruefen']
NEW_SKILLS_LIST = ['klsomm2-de-erste-schritte', 'klsomm2-de-kartenbau', 'klsomm2-de-pairing', 'klsomm2-de-lieferanten-vorbereitung', 'klsomm2-de-update-pruefen']
MANIFEST_FILENAME = "manifest-kl-v2.json"
MANIFEST_URL = "https://raw.githubusercontent.com/kind-labs-bots/vorlagen/release/vorlagen/" + EXPECTED_TEMPLATE + "/de/" + MANIFEST_FILENAME
PAYLOAD_URL_PREFIX = "https://raw.githubusercontent.com/kind-labs-bots/vorlagen/release/vorlagen/" + EXPECTED_TEMPLATE + "/de/payload/"
WORKFLOWS_DIR = "/home/box/agent-data/workflows"


def _check_uuid(val, code="ABBRUCH-BOTID"):
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", val or ""):
        sys.exit(code)


def _check_new_skill(val):
    if val not in ALLOWED_SKILLS:
        sys.exit("ABBRUCH-SKILLNAME")


def _read_kv_eq(path):
    if not os.path.isfile(path):
        return {}
    out = {}
    for line in open(path, encoding="utf-8").read().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _read_kv_colon(path):
    if not os.path.isfile(path):
        return {}
    out = {}
    for line in open(path, encoding="utf-8").read().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _state_skill_prefix(bot_id):
    s = _read_kv_eq("/workspace/kindlabs/" + bot_id + "/aktiv/STATE.txt")
    return s.get("skill_prefix", OLD_SKILL_PREFIX)


def ablauf_MK(args):
    B = args[0] if len(args) > 0 else ""
    MODUS = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending"
    if MODUS == "cos_check":
        if os.path.isfile(D + "/ANGEBOT.txt") or os.path.isfile(D + "/COS_BEREIT.txt"):
            sys.exit("OFFER_PENDING")
    os.makedirs(D, exist_ok=True)
    os.path.isdir(D) or sys.exit("ABBRUCH-PENDING-ORDNER")
    print("PENDING_ORDNER_OK")


def ablauf_M1(args):
    import subprocess
    B = args[0] if len(args) > 0 else ""
    MODUS = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending"
    if MODUS == "cos_check":
        if os.path.isfile(D + "/ANGEBOT.txt") or os.path.isfile(D + "/COS_BEREIT.txt"):
            sys.exit("OFFER_PENDING")
    os.makedirs(D, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=D)
    os.close(fd)
    try:
        r = subprocess.run(
            ["curl", "-sS", "--proto", "=https", "--max-redirs", "0", "--max-filesize", "65536", "-w", "%{http_code}", "-o", tmp, MANIFEST_URL],
            capture_output=True, text=True, timeout=30,
        )
        (r.returncode == 0 and r.stdout.strip() == "200") or sys.exit("ABBRUCH-MANIFEST-HTTP")
        os.replace(tmp, D + "/manifest.json")
        print("MANIFEST_OK")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def ablauf_M2(args):
    import subprocess
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending"
    os.makedirs(D, exist_ok=True)
    U = json.load(open(D + "/manifest.json", encoding="utf-8")).get("payload_url", "")
    (U.startswith(PAYLOAD_URL_PREFIX) and U.endswith(".tar.gz")) or sys.exit("ABBRUCH-PAYLOAD-URL")
    fd, tmp = tempfile.mkstemp(dir=D)
    os.close(fd)
    try:
        r = subprocess.run(
            ["curl", "-sS", "--proto", "=https", "--max-redirs", "0", "--max-filesize", "5242880", "-w", "%{http_code}", "-o", tmp, U],
            capture_output=True, text=True, timeout=60,
        )
        (r.returncode == 0 and r.stdout.strip() == "200") or sys.exit("ABBRUCH-PAYLOAD-HTTP")
        os.replace(tmp, D + "/payload.tar.gz")
        print("PAYLOAD_OK")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def ablauf_S3(args):
    import datetime as dt
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    S = "/workspace/kindlabs/" + B + "/aktiv/STATE.txt"
    kv = {}
    for line in open(S, encoding="utf-8").read().splitlines():
        if not line.strip():
            continue
        k, v = line.split("=", 1)
        if k in kv:
            sys.exit("ABBRUCH-STATE-DOPPELT")
        kv[k] = v
    kv["letzte_pruefung"] = dt.date.today().isoformat()
    kv["fehlerzaehler"] = "0"
    kv["fehlerhinweis_gegeben"] = "nein"
    tmp = S + ".tmp"
    open(tmp, "w", encoding="utf-8").write("\n".join(k + "=" + v for k, v in kv.items()) + "\n")
    os.replace(tmp, S)
    print("STATE_GEPRUEFT " + kv["letzte_pruefung"])


def ablauf_P2(args):
    import time
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending"
    req = _read_kv_colon(D + "/j2_request.txt")
    CORR = req.get("correlation_id", "")
    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", CORR) or sys.exit("ABBRUCH-CORRELATION-ID")
    os.path.isfile(D + "/manifest.json") or sys.exit("PENDING_MISSING")
    m = json.load(open(D + "/manifest.json", encoding="utf-8"))
    VER = m.get("version", "")
    SHA = m.get("payload_sha256", "")
    (re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", VER) and re.fullmatch(r"[0-9a-f]{64}", SHA)) or sys.exit("ABBRUCH-WERTE")
    now = str(int(time.time()))
    open(D + "/CHECK_BIND.txt", "w", encoding="utf-8").write(
        f"correlation_id={CORR}\ncandidate_version={VER}\npayload_sha256={SHA}\nchecked_at={now}\n"
    )
    print("CHECK_BIND_OK " + CORR)


def ablauf_AN(args):
    import time
    B = args[0] if len(args) > 0 else ""
    VER = args[1] if len(args) > 1 else ""
    SHA = args[2] if len(args) > 2 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending"
    M = D + "/manifest.json"
    P = D + "/payload.tar.gz"
    (os.path.isfile(M) and os.path.isfile(P)) or sys.exit("PENDING_MISSING")
    m = json.load(open(M, encoding="utf-8"))
    if not VER:
        VER = m.get("version", "")
    if not SHA:
        SHA = m.get("payload_sha256", "")
    (re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", VER) and re.fullmatch(r"[0-9a-f]{64}", SHA)) or sys.exit("ABBRUCH-WERTE")
    (m.get("version") == VER and m.get("payload_sha256") == SHA) or sys.exit("PENDING_MISMATCH")
    hashlib.sha256(open(P, "rb").read()).hexdigest() == SHA or sys.exit("PENDING_MISMATCH")
    open(D + "/ANGEBOT.txt", "w", encoding="utf-8").write(
        f"candidate_version={VER}\npayload_sha256={SHA}\noffered_at={int(time.time())}\n"
    )
    print("ANGEBOT_GESPEICHERT " + VER + " " + SHA)


def ablauf_CB(args):
    import time
    B = args[0] if len(args) > 0 else ""
    SND = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    _check_uuid(SND, "ABBRUCH-SENDER")
    D = "/workspace/kindlabs/" + B + "/pending"
    M = D + "/manifest.json"
    P = D + "/payload.tar.gz"
    Q = D + "/j2_apply.txt"
    (os.path.isfile(M) and os.path.isfile(P) and os.path.isfile(Q)) or sys.exit("PENDING_MISSING")
    q = _read_kv_colon(Q)
    CORR = q.get("correlation_id", "")
    VER = q.get("candidate_version", "")
    SHA = q.get("payload_sha256", "")
    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", CORR) or sys.exit("ABBRUCH-CORRELATION-ID")
    (re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", VER) and re.fullmatch(r"[0-9a-f]{64}", SHA)) or sys.exit("ABBRUCH-WERTE")
    m = json.load(open(M, encoding="utf-8"))
    (m.get("version") == VER and m.get("payload_sha256") == SHA) or sys.exit("PENDING_MISMATCH")
    hashlib.sha256(open(P, "rb").read()).hexdigest() == SHA or sys.exit("PENDING_MISMATCH")
    open(D + "/COS_BEREIT.txt", "w", encoding="utf-8").write(
        f"correlation_id={CORR}\nsender_id={SND}\ncandidate_version={VER}\npayload_sha256={SHA}\nprepared_at={int(time.time())}\n"
    )
    print("COS_BEREIT_GESPEICHERT " + VER + " " + CORR)


def ablauf_CV(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    Q = "/workspace/kindlabs/" + B + "/pending/COS_BEREIT.txt"
    kv = _read_kv_eq(Q)
    if os.path.isfile(Q):
        os.unlink(Q)
    print("COS_BEREIT_VERWORFEN " + kv.get("correlation_id", "-") + " " + kv.get("sender_id", "-"))


def ablauf_A1(args):
    import time
    B = args[0] if len(args) > 0 else ""
    MODUS = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    MODUS in ("direkt", "cos", "cos_bereit") or sys.exit("ABBRUCH-MODUS")
    D = "/workspace/kindlabs/" + B + "/pending"
    M = D + "/manifest.json"
    P = D + "/payload.tar.gz"
    (os.path.isfile(M) and os.path.isfile(P)) or sys.exit("PENDING_MISSING")
    if MODUS == "direkt":
        Q = D + "/ANGEBOT.txt"
        os.path.isfile(Q) or sys.exit("ANGEBOT_MISSING")
        q = _read_kv_eq(Q)
        VER = q.get("candidate_version", "")
        SHA = q.get("payload_sha256", "")
        CORR = ""
        try:
            age = int(time.time()) - int(q.get("offered_at", "0"))
        except ValueError:
            age = 10**9
        if age < 0 or age > 86400:
            os.unlink(Q)
            sys.exit("ANGEBOT_ABGELAUFEN")
    elif MODUS == "cos_bereit":
        Q = D + "/COS_BEREIT.txt"
        os.path.isfile(Q) or sys.exit("COS_BEREIT_MISSING")
        q = _read_kv_eq(Q)
        VER = q.get("candidate_version", "")
        SHA = q.get("payload_sha256", "")
        CORR = q.get("correlation_id", "")
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", CORR) or sys.exit("ABBRUCH-CORRELATION-ID")
        try:
            age = int(time.time()) - int(q.get("prepared_at", "0"))
        except ValueError:
            age = 10**9
        if age < 0 or age > 86400:
            os.unlink(Q)
            sys.exit("COS_BEREIT_ABGELAUFEN")
    else:
        Q = D + "/j2_apply.txt"
        os.path.isfile(Q) or sys.exit("APPLY_REQUEST_MISSING")
        q = _read_kv_colon(Q)
        VER = q.get("candidate_version", "")
        SHA = q.get("payload_sha256", "")
        CORR = q.get("correlation_id", "")
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", CORR) or sys.exit("ABBRUCH-CORRELATION-ID")
        BF = D + "/CHECK_BIND.txt"
        os.path.isfile(BF) or sys.exit("CHECK_BIND_MISSING")
        bk = _read_kv_eq(BF)
        try:
            cage = int(time.time()) - int(bk.get("checked_at", "0"))
        except ValueError:
            cage = 10**9
        if cage < 0 or cage > 86400:
            sys.exit("CHECK_BIND_ABGELAUFEN")
        (bk.get("correlation_id") == CORR and bk.get("candidate_version") == VER and bk.get("payload_sha256") == SHA) or sys.exit("CHECK_BIND_MISMATCH")
    (re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", VER) and re.fullmatch(r"[0-9a-f]{64}", SHA)) or sys.exit("ABBRUCH-WERTE")
    m = json.load(open(M, encoding="utf-8"))
    (m.get("version") == VER and m.get("payload_sha256") == SHA) or sys.exit("PENDING_MISMATCH")
    h = hashlib.sha256(open(P, "rb").read()).hexdigest()
    h == SHA or sys.exit("PENDING_MISMATCH")
    print("PENDING_OK " + VER + " " + h + (" " + CORR if CORR else ""))


def ablauf_CL(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    A = "/workspace/kindlabs/" + B + "/aktiv"
    D = "/workspace/kindlabs/" + B + "/pending"
    os.path.isfile(A + "/RUECKWEG_FEHLER.txt") and sys.exit("ABBRUCH-RUECKWEG-FEHLER")
    os.path.isfile(D + "/OFFEN.txt") and sys.exit("ABBRUCH-OFFEN-VORHANDEN")
    for n in ("extracted", "stage", "verify"):
        if os.path.isdir(D + "/" + n):
            shutil.rmtree(D + "/" + n)
    if os.path.isfile(D + "/KUNDEN.txt"):
        os.unlink(D + "/KUNDEN.txt")
    for n in ("extracted", "stage", "verify"):
        os.path.exists(D + "/" + n) and sys.exit("ABBRUCH-NICHT-LEER " + n)
    print("PENDING_BEREINIGT")


def ablauf_U1(args):
    import glob
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    E = "/workspace/kindlabs/" + B + "/pending/extracted/skills"
    ST = "/workspace/kindlabs/" + B + "/pending/stage"
    os.makedirs(ST, exist_ok=True)
    for p in sorted(glob.glob(E + "/*/SKILL.md")):
        raw = open(p, encoding="utf-8").read().replace("\r\n", "\n")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
        m or sys.exit("ABBRUCH-FRONTMATTER " + p)
        fm, body = m.group(1), m.group(2)
        nm = re.search(r"^name:\s*(.+)$", fm, re.M)
        dm = re.search(r"^description:\s*(.+)$", fm, re.M)
        (nm and dm) or sys.exit("ABBRUCH-SKILL-META " + p)
        name = nm.group(1).strip()
        desc = dm.group(1).strip()
        _check_new_skill(name)
        (len(desc) >= 10 and len(desc) <= 500) or sys.exit("ABBRUCH-DESC-LAENGE " + name)
        open(ST + "/" + name + ".description.txt", "w", encoding="utf-8").write(desc + "\n")
        open(ST + "/" + name + ".body.txt", "w", encoding="utf-8").write(body)
        print("STAGE_SKILL " + name + " " + hashlib.sha256(body.strip().encode()).hexdigest())
        print("UPDATESKILL_DATEIEN " + name + " description=$file:" + os.path.abspath(ST + "/" + name + ".description.txt") + " body=$file:" + os.path.abspath(ST + "/" + name + ".body.txt"))


def ablauf_KP(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    if os.path.isdir(WORKFLOWS_DIR):
        lib = set(os.listdir(WORKFLOWS_DIR))
        hits = sorted(s for s in NEW_SKILLS_LIST if s in lib)
        if hits:
            sys.exit("ABBRUCH-BIBLIOTHEK-KOLLISION " + ",".join(hits))
    pfx = _state_skill_prefix(B)
    if pfx == OLD_SKILL_PREFIX:
        ST = "/workspace/kindlabs/" + B + "/pending/stage"
        staged = sorted(f[:-len(".body.txt")] for f in os.listdir(ST) if f.endswith(".body.txt")) if os.path.isdir(ST) else []
        missing = sorted(set(NEW_SKILLS_LIST) - set(staged))
        if missing:
            sys.exit("ABBRUCH-ERSTUMSTELLUNG-UNVOLLSTAENDIG " + ",".join(missing))
        print("KOLLISION_OK write_mode=create profile_switch=ja")
    elif pfx == NEW_SKILL_PREFIX:
        print("KOLLISION_OK write_mode=replace profile_switch=nein")
    else:
        sys.exit("ABBRUCH-SKILL-PREFIX " + pfx)


def ablauf_U2(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    SDIR = "/workspace/kindlabs/" + B + "/pending/extracted/sections"
    ST = "/workspace/kindlabs/" + B + "/pending/stage"
    os.makedirs(ST, exist_ok=True)
    MAP = {
        "so-arbeitest-du.md": "So arbeitest du",
        "typische-aufgaben.md": "Typische Aufgaben",
        "ueber-kind-labs.md": "Über Kind Labs",
    }
    HEADS = (
        "So arbeitest du", "Typische Aufgaben", "Grenzen", "Schutzklasse",
        "Organigramm und Kommunikationswege", "Ablage, Sicherung und Schichten",
        "Update-Prüfung", "Harter Kern", "Über Kind Labs",
    )
    LOCKED = ("Grenzen", "Organigramm und Kommunikationswege", "Update-Prüfung")
    if not os.path.isdir(SDIR):
        print("NO_SECTIONS")
        return
    cur = json.load(open("/home/box/agent-data/agents/" + B + "/profile.json", encoding="utf-8")).get("description", "").replace("\r\n", "\n")
    lines = cur.splitlines()
    for fn in sorted(os.listdir(SDIR)):
        fn in MAP or sys.exit("ABBRUCH-SECTION " + fn)
        hdr = MAP[fn]
        newb = open(SDIR + "/" + fn, encoding="utf-8").read().replace("\r\n", "\n").strip().splitlines()
        (newb and newb[0].strip() == hdr) or sys.exit("ABBRUCH-SECTION-HEADING " + fn)
        any(any(l.strip().startswith(h) for h in HEADS) for l in newb[1:]) and sys.exit("ABBRUCH-SECTION-FORBIDDEN-HDR " + fn)
        idx = [i for i, l in enumerate(lines) if l.strip() == hdr]
        len(idx) == 1 or sys.exit("ABBRUCH-HDR " + hdr)
        s = idx[0]
        e = next((j for j in range(s + 1, len(lines)) if any(lines[j].startswith(h) for h in HEADS)), len(lines))
        lines = lines[:s] + newb + [""] + lines[e:]
    out = "\n".join(lines).strip() + "\n"
    all(any(l.startswith(h) for l in lines) for h in LOCKED) or sys.exit("ABBRUCH-LOCKED-MISSING")
    len(out.encode("utf-16-le")) // 2 <= 20000 or sys.exit("ABBRUCH-PROFIL-LAENGE")
    open(ST + "/new-profile-description.txt", "w", encoding="utf-8").write(out)
    print("STAGE_PROFILE " + hashlib.sha256(out.strip().encode()).hexdigest())


def ablauf_SP(args):
    """Deterministische Profil-Umstellung von Alt- auf Neu-Skill-Namen nach verifizierter Neuanlage (B2).
    Sperrbloecke bleiben byte-identisch; nur entsperrte Abschnitte werden umgestellt."""
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    bot_dir = Path("/workspace/kindlabs") / B
    prof_in = bot_dir / "pending/current_profile.txt"
    if not prof_in.is_file():
        sys.exit("ABBRUCH-PROFIL-FEHLT")
    txt = prof_in.read_text(encoding="utf-8")
    locked_prefixes = ("Grenzen", "Schutzklasse", "Organigramm und Kommunikationswege", "Update-Prüfung")
    unlocked_headings = {
        "Sprache und Ton", "So arbeitest du", "Typische Aufgaben",
        "Ablage, Sicherung und Schichten", "Über Kind Labs",
    }
    def _extract_locked(content):
        res, cur_key, buf = {}, None, []
        for line in content.splitlines(keepends=True):
            s = line.strip()
            if any(s.startswith(p) for p in locked_prefixes):
                if cur_key is not None:
                    res[cur_key] = "".join(buf)
                cur_key, buf = s, [line]
            elif cur_key is not None and s in unlocked_headings:
                res[cur_key] = "".join(buf)
                cur_key, buf = None, []
            elif cur_key is not None:
                buf.append(line)
        if cur_key is not None:
            res[cur_key] = "".join(buf)
        return res
    orig_locked = _extract_locked(txt)
    lines = txt.splitlines(keepends=True)
    in_locked = False
    out_lines = []
    marker = "- Veraltete Vorlagen-Skills nicht verwenden: " + ", ".join(OLD_SKILLS_LIST) + "."
    for line in lines:
        s = line.strip()
        if any(s.startswith(p) for p in locked_prefixes):
            in_locked = True
            out_lines.append(line)
            continue
        if in_locked and s in unlocked_headings:
            in_locked = False
        if in_locked:
            out_lines.append(line)
        else:
            nl = line
            if "Ausgangs-Skills" not in nl and "Veraltete Vorlagen-Skills" not in nl:
                for old_name, new_name in zip(OLD_SKILLS_LIST, NEW_SKILLS_LIST):
                    nl = nl.replace(old_name, new_name)
            out_lines.append(nl)
            if s == "Ablage, Sicherung und Schichten" and marker not in txt:
                out_lines.append(marker + "\n")
    out = "".join(out_lines)
    if marker not in out:
        out = out.rstrip("\n") + "\n\n" + marker + "\n"
    if _extract_locked(out) != orig_locked:
        sys.exit("ABBRUCH-SPERRBLOCK-GEAENDERT")
    in_locked = False
    for line in out.splitlines():
        s = line.strip()
        if any(s.startswith(p) for p in locked_prefixes):
            in_locked = True
            continue
        if in_locked and s in unlocked_headings:
            in_locked = False
        if in_locked or "Veraltete Vorlagen-Skills" in line or "Ausgangs-Skills" in line:
            continue
        for old_name in OLD_SKILLS_LIST:
            if old_name in line:
                sys.exit(f"ABBRUCH-ALTNAME-VERBLIEBEN:{old_name}")
    u16 = len(out.encode("utf-16-le")) // 2
    u16 > 20000 and sys.exit("ABBRUCH-GRUNDPROMPT-UEBER-20000 " + str(u16))
    u16 > 19500 and sys.exit("ABBRUCH-GRUNDPROMPT-UEBER-19500 " + str(u16))
    dest = bot_dir / "pending/stage/new-profile-description.txt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(out, encoding="utf-8")
    print("PROFIL_UMSTELLUNG_BEREIT", dest, hashlib.sha256(out.encode("utf-8")).hexdigest()[:16], "utf16=" + str(u16))

def ablauf_N3(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/pending/verify"
    os.makedirs(D, exist_ok=True)
    os.path.isdir(D) or sys.exit("ABBRUCH-VERIFY-ORDNER")
    print("VERIFY_ORDNER_OK " + D)


def ablauf_KD(args):
    B = args[0] if len(args) > 0 else ""
    N = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    _check_new_skill(N)
    K = "/workspace/kindlabs/" + B + "/aktiv/skills/" + N + ".body.txt"
    G = "/workspace/kindlabs/" + B + "/pending/verify/" + N + ".current.body.txt"
    KF = "/workspace/kindlabs/" + B + "/pending/KUNDEN.txt"
    os.path.isfile(G) or sys.exit("ABBRUCH-AKTUELL-FEHLT " + N)
    b = open(G, encoding="utf-8").read().replace("\r\n", "\n").strip()
    bh = hashlib.sha256(b.encode()).hexdigest()

    def store(status):
        rows = []
        if os.path.isfile(KF):
            rows = [l for l in open(KF, encoding="utf-8").read().splitlines() if l.strip() and not l.startswith(N + " ")]
        rows.append(N + " " + bh + " " + status)
        open(KF, "w", encoding="utf-8").write("\n".join(rows) + "\n")

    if not os.path.isfile(K):
        store("basis_fehlt")
        print("BASIS_FEHLT " + N)
        return
    a = open(K, encoding="utf-8").read().replace("\r\n", "\n").strip()
    if hashlib.sha256(a.encode()).hexdigest() == bh:
        print("SKILL_UNVERAENDERT " + N)
    else:
        store("gefragt")
        print("KUNDEN_AENDERUNG " + N)


def ablauf_B1(args):
    import datetime as dt
    B = args[0] if len(args) > 0 else ""
    OLDV = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", OLDV) or sys.exit("ABBRUCH-VERSION")
    A = "/workspace/kindlabs/" + B + "/aktiv"
    VR = "/workspace/kindlabs/" + B + "/versionen"
    PD = "/workspace/kindlabs/" + B + "/pending"
    os.makedirs(VR, exist_ok=True)
    os.makedirs(PD, exist_ok=True)
    BN = "vor-" + OLDV
    V = VR + "/" + BN
    if os.path.exists(V):
        BN = "vor-" + OLDV + "-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        V = VR + "/" + BN
    os.makedirs(V + "/skills", exist_ok=False)
    os.makedirs(V + "/basis", exist_ok=False)
    d = json.load(open("/home/box/agent-data/agents/" + B + "/profile.json", encoding="utf-8")).get("description", "")
    open(V + "/profile-description.txt", "w", encoding="utf-8").write(d)
    os.path.isfile(A + "/STATE.txt") or sys.exit("ABBRUCH-KEIN-STATE")
    shutil.copy2(A + "/STATE.txt", V + "/STATE.txt")
    wm = "create" if _state_skill_prefix(B) == OLD_SKILL_PREFIX else "replace"
    open(PD + "/SICHERUNG_LAUF.txt", "w", encoding="utf-8").write(
        f"backup_name={BN}\nprevious_version={OLDV}\nwrite_mode={wm}\n"
    )
    print("SICHERUNG_BASIS_OK " + BN + " " + V)


def ablauf_BS(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    A = "/workspace/kindlabs/" + B + "/aktiv"
    LF = "/workspace/kindlabs/" + B + "/pending/SICHERUNG_LAUF.txt"
    os.path.isfile(LF) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
    kv = _read_kv_eq(LF)
    BN = kv.get("backup_name", "")
    wm = kv.get("write_mode", "replace")
    re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
    V = "/workspace/kindlabs/" + B + "/versionen/" + BN
    (os.path.isdir(V + "/skills") and os.path.isdir(V + "/basis")) or sys.exit("ABBRUCH-SICHERUNG-UNVOLLSTAENDIG")
    K = A + "/skills"
    fs = sorted(f for f in os.listdir(K) if f.endswith(".description.txt") or f.endswith(".body.txt")) if os.path.isdir(K) else []
    for f in fs:
        shutil.copy2(K + "/" + f, V + "/basis/" + f)
    n = 0
    if wm == "replace":
        fs or sys.exit("ABBRUCH-KEINE-SKILLBASIS")
        ST = "/workspace/kindlabs/" + B + "/pending/stage"
        staged = sorted(f[:-len(".body.txt")] for f in os.listdir(ST) if f.endswith(".body.txt")) if os.path.isdir(ST) else []
        G = "/workspace/kindlabs/" + B + "/pending/verify"
        for name in staged:
            desc_src = K + "/" + name + ".description.txt"
            body_src = G + "/" + name + ".current.body.txt"
            os.path.isfile(desc_src) or sys.exit("ABBRUCH-BASIS-DESC-FEHLT " + name)
            os.path.isfile(body_src) or sys.exit("ABBRUCH-AKTUELL-FEHLT " + name)
            shutil.copy2(desc_src, V + "/skills/" + name + ".description.txt")
            shutil.copy2(body_src, V + "/skills/" + name + ".body.txt")
            n += 1
    print("SICHERUNG_SKILLS_OK basis=" + str(len(fs)) + " geladen=" + str(n) + " " + V + "/skills")
    print("UPDATEPROFILE_DATEI description=$file:" + os.path.abspath(V + "/profile-description.txt"))
    if os.path.isdir(V + "/skills"):
        for _bn in sorted(f[:-len(".body.txt")] for f in os.listdir(V + "/skills") if f.endswith(".body.txt")):
            print("RUECKWEG_DATEIEN " + _bn + " description=$file:" + os.path.abspath(V + "/skills/" + _bn + ".description.txt") + " body=$file:" + os.path.abspath(V + "/skills/" + _bn + ".body.txt"))


def ablauf_B2(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    LF = "/workspace/kindlabs/" + B + "/pending/SICHERUNG_LAUF.txt"
    os.path.isfile(LF) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
    kv = _read_kv_eq(LF)
    BN = kv.get("backup_name", "")
    PV = kv.get("previous_version", "")
    wm = kv.get("write_mode", "replace")
    re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
    re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", PV) or sys.exit("ABBRUCH-VERSION")
    V = "/workspace/kindlabs/" + B + "/versionen/" + BN
    (os.path.isfile(V + "/profile-description.txt") and os.path.isfile(V + "/STATE.txt")) or sys.exit("ABBRUCH-SICHERUNG-UNVOLLSTAENDIG")
    if wm == "replace":
        ST = "/workspace/kindlabs/" + B + "/pending/stage"
        staged = sorted(f[:-len(".body.txt")] for f in os.listdir(ST) if f.endswith(".body.txt")) if os.path.isdir(ST) else []
        for s in staged:
            (os.path.isfile(V + "/skills/" + s + ".body.txt") and os.path.isfile(V + "/skills/" + s + ".description.txt")) or sys.exit("ABBRUCH-SICHERUNG-FEHLT " + s)
    kv["verified"] = "ja"
    open(LF, "w", encoding="utf-8").write("\n".join(k + "=" + v for k, v in kv.items()) + "\n")
    print("SICHERUNG_VOLLSTAENDIG " + BN)


def ablauf_OF(args):
    B = args[0] if len(args) > 0 else ""
    MODUS = args[1] if len(args) > 1 else ""
    PHASE = args[2] if len(args) > 2 else ""
    _check_uuid(B)
    MODUS in ("direct", "cos") or sys.exit("ABBRUCH-MODUS")
    PHASE in ("install", "rollback") or sys.exit("ABBRUCH-PHASE")
    D = "/workspace/kindlabs/" + B + "/pending"
    A = "/workspace/kindlabs/" + B + "/aktiv"
    if MODUS == "cos":
        if os.path.isfile(D + "/COS_BEREIT.txt"):
            q = _read_kv_eq(D + "/COS_BEREIT.txt")
            CORR = q.get("correlation_id", "")
            SND = q.get("sender_id", "")
        else:
            Q = D + "/j2_apply.txt"
            os.path.isfile(Q) or sys.exit("ABBRUCH-APPLY-DATEI")
            q = _read_kv_colon(Q)
            CORR = q.get("correlation_id", "")
            SND = args[3] if len(args) > 3 else ""
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", CORR) or sys.exit("ABBRUCH-CORRELATION-ID")
        _check_uuid(SND, "ABBRUCH-SENDER")
    else:
        CORR, SND = "-", "-"
    if PHASE == "install":
        LF = D + "/SICHERUNG_LAUF.txt"
        os.path.isfile(LF) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
        kv = _read_kv_eq(LF)
        kv.get("verified") == "ja" or sys.exit("ABBRUCH-SICHERUNG-NICHT-GEPRUEFT")
        BN = kv.get("backup_name", "")
        PV = kv.get("previous_version", "")
        wm = kv.get("write_mode", "replace")
        M = D + "/manifest.json"
        os.path.isfile(M) or sys.exit("PENDING_MISSING")
        NV = json.load(open(M, encoding="utf-8")).get("version", "")
        ST = D + "/stage"
        SK = sorted(f[:-len(".body.txt")] for f in os.listdir(ST) if f.endswith(".body.txt")) if os.path.isdir(ST) else []
        pswitch = "ja" if wm == "create" else "nein"
        prof = "ja" if (wm == "replace" and os.path.isfile(ST + "/new-profile-description.txt")) else "nein"
        open(A + "/LETZTE_SICHERUNG.txt", "w", encoding="utf-8").write(
            f"backup_name={BN}\nprevious_version={PV}\nwrite_mode={wm}\n"
        )
    else:
        LF = A + "/LETZTE_SICHERUNG.txt"
        os.path.isfile(LF) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
        kv = _read_kv_eq(LF)
        BN = kv.get("backup_name", "")
        PV = kv.get("previous_version", "")
        wm = kv.get("write_mode", "replace")
        NV = _read_kv_eq(A + "/STATE.txt").get("version", "")
        SD = "/workspace/kindlabs/" + B + "/versionen/" + BN + "/skills"
        SK = sorted(f[:-len(".body.txt")] for f in os.listdir(SD) if f.endswith(".body.txt")) if os.path.isdir(SD) else []
        pswitch = "nein"
        prof = "ja"
    (re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", NV) and re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", PV)) or sys.exit("ABBRUCH-VERSION")
    re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
    all(s in ALLOWED_SKILLS for s in SK) or sys.exit("ABBRUCH-SKILLLISTE")
    os.makedirs(D, exist_ok=True)
    F = D + "/OFFEN.txt"
    os.path.exists(F) and sys.exit("ABBRUCH-OFFEN-EXISTIERT")
    (SK or prof == "ja") or sys.exit("ABBRUCH-NICHTS-EINZUSPIELEN")
    open(F, "w", encoding="utf-8").write(
        f"mode={MODUS}\nphase={PHASE}\nwrite_mode={wm}\nprofile_switch={pswitch}\n"
        f"new_version={NV}\nprevious_version={PV}\nbackup_name={BN}\n"
        f"correlation_id={CORR}\nsender_id={SND}\nprofile_changed={prof}\nskills={','.join(SK)}\n"
    )
    print(
        f"OFFEN_GESCHRIEBEN mode={MODUS} phase={PHASE} write_mode={wm} profile_switch={pswitch} "
        f"profile_changed={prof} backup_name={BN} skills={','.join(SK)}"
    )


def ablauf_PF(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    F = "/workspace/kindlabs/" + B + "/pending/OFFEN.txt"
    os.path.isfile(F) or sys.exit("KEIN_OFFEN")
    lines = open(F, encoding="utf-8").read().splitlines()
    kv = _read_kv_eq(F)
    kv.get("phase") == "install" or sys.exit("ABBRUCH-PHASE")
    out = []
    for l in lines:
        if l.startswith("phase="):
            out.append("phase=profile_verify")
        elif l.startswith("profile_changed="):
            out.append("profile_changed=ja")
        else:
            out.append(l)
    open(F, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("OFFEN_PROFILE_VERIFY " + kv.get("backup_name", ""))


def ablauf_VR(args):
    B = args[0] if len(args) > 0 else ""
    SND = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    _check_uuid(SND, "ABBRUCH-ABSENDER")
    F = "/workspace/kindlabs/" + B + "/pending/OFFEN.txt"
    VF = "/workspace/kindlabs/" + B + "/pending/j2_verify.txt"
    os.path.isfile(F) or sys.exit("KEIN_OFFEN")
    os.path.isfile(VF) or sys.exit("ABBRUCH-VERIFY-DATEI")
    raw = open(VF, encoding="utf-8").read()
    hdr, vkv, err = parse_kv_block(raw)
    if err or vkv is None or hdr != "KIND-LABS-UPDATE-VERIFY-REQUEST/1":
        sys.exit("ABBRUCH-VERIFY-FORMAT")
    unknown = set(vkv) - {"correlation_id", "issued_at", "target_bot_id"}
    if unknown:
        sys.exit("ABBRUCH-VERIFY-FELD")
    for req in ("correlation_id", "issued_at", "target_bot_id"):
        if not vkv.get(req):
            sys.exit("ABBRUCH-VERIFY-FEHLT-" + req)
    vkv["target_bot_id"].strip().lower() == B.lower() or sys.exit("ABBRUCH-TARGET-BOT")
    dt_iss = parse_timestamp(vkv["issued_at"])
    dt_iss is not None or sys.exit("ABBRUCH-VERIFY-ZEIT")
    age = (datetime.now(timezone.utc) - dt_iss).total_seconds()
    (age <= J2_TTL_SECONDS and age >= -J2_FUTURE_SKEW_SECONDS) or sys.exit("ABBRUCH-VERIFY-TTL")
    kv = _read_kv_eq(F)
    kv.get("mode") == "cos" or sys.exit("ABBRUCH-NICHT-COS")
    st = _read_kv_eq("/workspace/kindlabs/" + B + "/aktiv/STATE.txt")
    st.get("cos_agent_id", "").lower() == SND.lower() or sys.exit("ABBRUCH-ABSENDER")
    kv.get("sender_id", "").lower() == SND.lower() or sys.exit("ABBRUCH-ABSENDER")
    kv.get("correlation_id", "") == vkv["correlation_id"] or sys.exit("ABBRUCH-CORRELATION-ID")
    print("VERIFY_BINDUNG_OK " + vkv["correlation_id"] + " phase=" + kv.get("phase", ""))


def ablauf_N1(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    EXP = args[1] if len(args) > 1 else "/workspace/kindlabs/" + B + "/pending/stage/new-profile-description.txt"
    cur = json.load(open("/home/box/agent-data/agents/" + B + "/profile.json", encoding="utf-8")).get("description", "").replace("\r\n", "\n").strip()
    os.path.isfile(EXP) or sys.exit("ABBRUCH-ERWARTET-FEHLT")
    exp = open(EXP, encoding="utf-8").read().replace("\r\n", "\n").strip()
    hashlib.sha256(cur.encode()).hexdigest() == hashlib.sha256(exp.encode()).hexdigest() or sys.exit("ABBRUCH-NACHPRUEFUNG-PROFIL")
    print("NACHPRUEFUNG_PROFIL_OK")


def ablauf_N2(args):
    B = args[0] if len(args) > 0 else ""
    E = args[1] if len(args) > 1 else ""
    G = args[2] if len(args) > 2 else ""
    if len(args) == 2 and "/" not in E:
        _check_new_skill(E)
        G = "/workspace/kindlabs/" + B + "/pending/verify/" + E + ".loaded.body.txt"
        E = "/workspace/kindlabs/" + B + "/pending/stage/" + E + ".body.txt"
    _check_uuid(B)
    (os.path.isfile(E) and os.path.isfile(G)) or sys.exit("ABBRUCH-DATEI-FEHLT")
    he = hashlib.sha256(open(E, encoding="utf-8").read().replace("\r\n", "\n").strip().encode()).hexdigest()
    hg = hashlib.sha256(open(G, encoding="utf-8").read().replace("\r\n", "\n").strip().encode()).hexdigest()
    he == hg or sys.exit("ABBRUCH-NACHPRUEFUNG-SKILL")
    print("NACHPRUEFUNG_SKILL_OK")


def ablauf_S2(args):
    import datetime as dt
    B = args[0] if len(args) > 0 else ""
    NEWV = args[1] if len(args) > 1 else ""
    _check_uuid(B)
    re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", NEWV) or sys.exit("ABBRUCH-VERSION")
    P = "/workspace/kindlabs/" + B + "/pending"
    OF = P + "/OFFEN.txt"
    os.path.isfile(OF) or sys.exit("ABBRUCH-KEIN-OFFEN")
    okv = _read_kv_eq(OF)
    okv.get("new_version") == NEWV or sys.exit("ABBRUCH-VERSION-ABWEICHUNG")
    S = "/workspace/kindlabs/" + B + "/aktiv/STATE.txt"
    K = "/workspace/kindlabs/" + B + "/aktiv/skills"
    ST = P + "/stage"
    os.makedirs(K, exist_ok=True)
    n = 0
    if os.path.isdir(ST):
        for f in sorted(os.listdir(ST)):
            if f.endswith(".body.txt") or f.endswith(".description.txt"):
                shutil.copy2(ST + "/" + f, K + "/" + f)
                n += 1
    kv = {}
    for l in open(S, encoding="utf-8").read().splitlines():
        if not l.strip():
            continue
        k, v = l.split("=", 1)
        kv[k] = v
    kv["version"] = NEWV
    kv["skill_prefix"] = NEW_SKILL_PREFIX
    kv["letzte_pruefung"] = dt.date.today().isoformat()
    kv["fehlerzaehler"] = "0"
    kv["fehlerhinweis_gegeben"] = "nein"
    tmp = S + ".tmp"
    open(tmp, "w", encoding="utf-8").write("\n".join(k + "=" + v for k, v in kv.items()) + "\n")
    os.replace(tmp, S)
    shutil.rmtree(P)
    os.path.exists(P) and sys.exit("ABBRUCH-PENDING-LOESCHEN")
    print("STATE_FORTSCHRITT_OK version=" + NEWV + " basis=" + str(n) + " prefix=" + NEW_SKILL_PREFIX)


def ablauf_R1(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    A = "/workspace/kindlabs/" + B + "/aktiv"
    VR = "/workspace/kindlabs/" + B + "/versionen"
    LS = A + "/LETZTE_SICHERUNG.txt"
    os.path.isfile(LS) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
    kv = _read_kv_eq(LS)
    BN = kv.get("backup_name", "")
    PV = kv.get("previous_version", "")
    wm = kv.get("write_mode", "replace")
    re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
    OF = "/workspace/kindlabs/" + B + "/pending/OFFEN.txt"
    if os.path.isfile(OF):
        okv = _read_kv_eq(OF)
        okv.get("backup_name", "") == BN or sys.exit("ABBRUCH-BACKUP-ABWEICHUNG")
    BD = os.path.realpath(os.path.join(VR, BN))
    BD.startswith(os.path.realpath(VR) + os.sep) or sys.exit("ABBRUCH-BACKUP-PFAD")
    (os.path.isfile(BD + "/profile-description.txt") and os.path.isfile(BD + "/STATE.txt")) or sys.exit("ABBRUCH-SICHERUNG-UNVOLLSTAENDIG")
    sk = sorted(f[:-len(".body.txt")] for f in os.listdir(BD + "/skills") if f.endswith(".body.txt")) if os.path.isdir(BD + "/skills") else []
    prev_pfx = _read_kv_eq(BD + "/STATE.txt").get("skill_prefix", "") or OLD_SKILL_PREFIX
    prev_pfx in (OLD_SKILL_PREFIX, NEW_SKILL_PREFIX) or sys.exit("ABBRUCH-SKILL-PREFIX")
    print("RUECKWEG_BEREIT backup_dir=" + BD + " previous_version=" + PV + " backup_name=" + BN + " write_mode=" + wm + " prev_skill_prefix=" + prev_pfx + " skills=" + ",".join(sk))
    print("UPDATEPROFILE_DATEI description=$file:" + BD + "/profile-description.txt")
    for _bn in sk:
        print("RUECKWEG_DATEIEN " + _bn + " description=$file:" + BD + "/skills/" + _bn + ".description.txt" + " body=$file:" + BD + "/skills/" + _bn + ".body.txt")


def ablauf_RP(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    F = "/workspace/kindlabs/" + B + "/pending/OFFEN.txt"
    if not os.path.isfile(F):
        # Manueller Rueckweg nach abgeschlossenem S2: pending/ und OFFEN.txt sind weg.
        # RP legt OFFEN.txt mit phase=rollback selbst an (idempotent fuer beide Faelle).
        A0 = "/workspace/kindlabs/" + B + "/aktiv"
        LS = A0 + "/LETZTE_SICHERUNG.txt"
        os.path.isfile(LS) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
        lkv = _read_kv_eq(LS)
        BN = lkv.get("backup_name", "")
        PV = lkv.get("previous_version", "")
        wm = lkv.get("write_mode", "replace")
        re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
        re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", PV) or sys.exit("ABBRUCH-VERSION")
        BD = os.path.realpath(os.path.join("/workspace/kindlabs/" + B + "/versionen", BN))
        BD.startswith(os.path.realpath("/workspace/kindlabs/" + B + "/versionen") + os.sep) or sys.exit("ABBRUCH-BACKUP-PFAD")
        (os.path.isfile(BD + "/profile-description.txt") and os.path.isfile(BD + "/STATE.txt")) or sys.exit("ABBRUCH-SICHERUNG-UNVOLLSTAENDIG")
        NV = _read_kv_eq(A0 + "/STATE.txt").get("version", "")
        re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", NV) or sys.exit("ABBRUCH-VERSION")
        SD = BD + "/skills"
        SK = sorted(f[:-len(".body.txt")] for f in os.listdir(SD) if f.endswith(".body.txt")) if os.path.isdir(SD) else []
        all(x in ALLOWED_SKILLS for x in SK) or sys.exit("ABBRUCH-SKILLLISTE")
        os.makedirs("/workspace/kindlabs/" + B + "/pending", exist_ok=True)
        open(F, "w", encoding="utf-8").write(
            "mode=direct\nphase=rollback\nwrite_mode=" + wm + "\nprofile_switch=nein\n"
            "new_version=" + NV + "\nprevious_version=" + PV + "\nbackup_name=" + BN + "\n"
            "correlation_id=-\nsender_id=-\nprofile_changed=ja\nskills=" + ",".join(SK) + "\n"
        )
    L = open(F, encoding="utf-8").read().splitlines()
    kv = _read_kv_eq(F)
    kv.get("phase") in ("install", "profile_verify", "rollback", "rollback_verify") or sys.exit("ABBRUCH-PHASE")
    open(F, "w", encoding="utf-8").write(
        "\n".join(("phase=rollback_verify" if l.startswith("phase=") else l) for l in L) + "\n"
    )
    FE = "/workspace/kindlabs/" + B + "/aktiv/RUECKWEG_FEHLER.txt"
    if os.path.isfile(FE):
        os.unlink(FE)
    print("OFFEN_RUECKWEG " + kv.get("backup_name", ""))


def ablauf_R2(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    A = "/workspace/kindlabs/" + B + "/aktiv"
    VR = "/workspace/kindlabs/" + B + "/versionen"
    LS = A + "/LETZTE_SICHERUNG.txt"
    os.path.isfile(LS) or sys.exit("ABBRUCH-KEINE-SICHERUNG")
    kv = _read_kv_eq(LS)
    BN = kv.get("backup_name", "")
    re.fullmatch(r"vor-[0-9]+[.][0-9]+[.][0-9]+(-[0-9]{8}-[0-9]{6})?", BN) or sys.exit("ABBRUCH-BACKUP-NAME")
    OF = "/workspace/kindlabs/" + B + "/pending/OFFEN.txt"
    if os.path.isfile(OF):
        okv = _read_kv_eq(OF)
        okv.get("backup_name", "") == BN or sys.exit("ABBRUCH-BACKUP-ABWEICHUNG")
    BD = os.path.realpath(os.path.join(VR, BN))
    BD.startswith(os.path.realpath(VR) + os.sep) or sys.exit("ABBRUCH-BACKUP-PFAD")
    os.path.isfile(BD + "/STATE.txt") or sys.exit("ABBRUCH-SICHERUNG-UNVOLLSTAENDIG")
    S = A + "/STATE.txt"
    cur = _read_kv_eq(S)
    old = [l for l in open(BD + "/STATE.txt", encoding="utf-8").read().splitlines() if l.strip()]
    bk = dict(l.split("=", 1) for l in old if "=" in l)
    cc = cur.get("cos_agent_id", "")
    # H3: auch eine per C4 bewusst geleerte cos_agent_id bleibt leer (nicht aus dem Backup wiederherstellen)
    keep_cos = cc != bk.get("cos_agent_id", "")
    uh = cur.get("update_hinweise", "")
    keep_uh = uh in ("an", "aus") and uh != bk.get("update_hinweise", "")
    out = []
    for l in old:
        if keep_cos and l.startswith("cos_agent_id="):
            out.append("cos_agent_id=" + cc)
        elif keep_uh and l.startswith("update_hinweise="):
            out.append("update_hinweise=" + uh)
        else:
            out.append(l)
    if keep_cos and not any(l.startswith("cos_agent_id=") for l in old):
        out.append("cos_agent_id=" + cc)
    if keep_uh and not any(l.startswith("update_hinweise=") for l in old):
        out.append("update_hinweise=" + uh)
    tmp = S + ".tmp"
    open(tmp, "w", encoding="utf-8").write("\n".join(out) + "\n")
    os.replace(tmp, S)
    # Restore basis from <backup_dir>/basis (NOT from customer-edited skills/)
    basis_src = BD + "/basis" if os.path.isdir(BD + "/basis") else BD + "/skills"
    os.makedirs(A + "/skills", exist_ok=True)
    for f in os.listdir(basis_src):
        if f.endswith(".body.txt") or f.endswith(".description.txt"):
            shutil.copy2(basis_src + "/" + f, A + "/skills/" + f)
    FE = A + "/RUECKWEG_FEHLER.txt"
    if os.path.isfile(FE):
        os.unlink(FE)
    flags = (" cos_behalten" if keep_cos else "") + (" optout_behalten" if keep_uh else "")
    print("STATE_WIEDERHERGESTELLT version=" + bk.get("version", "") + flags)


def ablauf_R3(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    P = "/workspace/kindlabs/" + B + "/pending"
    if os.path.isdir(P):
        shutil.rmtree(P)
    os.path.exists(P) and sys.exit("ABBRUCH-PENDING")
    print("PENDING_AUFGERAEUMT")


def ablauf_RF(args):
    B = args[0] if len(args) > 0 else ""
    _check_uuid(B)
    D = "/workspace/kindlabs/" + B + "/aktiv"
    os.makedirs(D, exist_ok=True)
    open(D + "/RUECKWEG_FEHLER.txt", "w", encoding="utf-8").write("gemeldet=nein\n")
    print("RUECKWEG_FEHLER_MARKIERT")


def _run_ablauf(argv):
    if not argv:
        sys.stderr.write("ABBRUCH-ABLAUF\n")
        return 2
    name = argv[0]
    table = {
        "A1": ablauf_A1,
        "AN": ablauf_AN,
        "B1": ablauf_B1,
        "B2": ablauf_B2,
        "BS": ablauf_BS,
        "CB": ablauf_CB,
        "CL": ablauf_CL,
        "CV": ablauf_CV,
        "KD": ablauf_KD,
        "KP": ablauf_KP,
        "M1": ablauf_M1,
        "M2": ablauf_M2,
        "MK": ablauf_MK,
        "N1": ablauf_N1,
        "N2": ablauf_N2,
        "N3": ablauf_N3,
        "OF": ablauf_OF,
        "P2": ablauf_P2,
        "PF": ablauf_PF,
        "R1": ablauf_R1,
        "R2": ablauf_R2,
        "R3": ablauf_R3,
        "RF": ablauf_RF,
        "RP": ablauf_RP,
        "S2": ablauf_S2,
        "S3": ablauf_S3,
        "SP": ablauf_SP,
        "U1": ablauf_U1,
        "U2": ablauf_U2,
        "VR": ablauf_VR,
    }
    if name not in table:
        sys.stderr.write("ABBRUCH-ABLAUF " + name + "\n")
        return 2
    try:
        table[name](argv[1:])
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        sys.stderr.write(str(code) + "\n")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--ablauf":
        sys.exit(_run_ablauf(sys.argv[2:]))
    sys.exit(main())
