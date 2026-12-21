#!/usr/bin/env python3
"""Kind Labs update checker for Sommelier & Karten-Spezialist (DE) — 1.0.0 (B-02 J2 + Option A + B-04).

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
SKILL_PREFIX = "klsomm-de-"
EXPECTED_HOST = "raw.githubusercontent.com"
EXPECTED_PATH_PREFIX = "/kind-labs-bots/vorlagen/release/vorlagen/sommelier-karten/de/payload/"

SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CORR_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

ALLOWED_SKILLS = frozenset({
    "klsomm-de-erste-schritte",
    "klsomm-de-kartenbau",
    "klsomm-de-pairing",
    "klsomm-de-lieferanten-vorbereitung",
    "klsomm-de-update-pruefen",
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

ALLOWED_CHECK_REQ_KEYS = frozenset({"correlation_id", "cos_agent_id", "trigger", "mode", "note"})
ALLOWED_APPLY_REQ_KEYS = frozenset({
    "correlation_id",
    "cos_agent_id",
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
                    skill_name = norm.split("/")[1]
                    err = validate_skill_content(skill_name, expected_version, content)
                    if err:
                        return None, err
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
        return {"header": header, "kv": kv}, None

    if header == "KIND-LABS-UPDATE-APPLY-REQUEST/1":
        unknown = set(kv) - ALLOWED_APPLY_REQ_KEYS
        if unknown:
            return None, f"REQUEST_UNKNOWN_FIELDS: {sorted(unknown)}"
        for req_key in ALLOWED_APPLY_REQ_KEYS:
            if req_key not in kv or not kv[req_key]:
                return None, f"REQUEST_MISSING_KEY: {req_key}"
            hit = contains_injection(kv[req_key])
            if hit is not None:
                return None, f"PROMPT_INJECTION_DETECTED: {hit!r} in {req_key}"
        corr = kv["correlation_id"]
        if not CORR_ID_RE.match(corr):
            return None, f"REQUEST_BAD_CORRELATION_ID: {corr!r}"
        if kv["cos_agent_id"].strip().lower() != expected_cos_id.strip().lower():
            return None, "SENDER_UNAUTHORIZED: cos_agent_id text field disagrees with configured CoS"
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
    parser.add_argument("--platform-sender-id", help="Sender agent UUID from platform metadata (never from text body)")
    parser.add_argument("--expected-cos-id", help="Configured CoS agent UUID from Organigramm")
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
        )
        if jerr or j2_info is None:
            return abort("J2_REJECTED", jerr or "unknown error")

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


if __name__ == "__main__":
    sys.exit(main())
