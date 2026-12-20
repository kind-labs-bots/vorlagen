#!/usr/bin/env python3
"""Kind Labs update checker for Social Media Pro (DE) — 1.8.3 standard.

Validates an already-downloaded manifest.json and optional .tar.gz payload.
Fail-closed: never fetches URLs, never follows redirects, never applies updates
directly, never overwrites the user layer or hard core.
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
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA_ID = "kind-labs-update-manifest/1"
EXPECTED_TEMPLATE = "social-media-pro"
EXPECTED_LANGUAGE = "de"
EXPECTED_HOST = "raw.githubusercontent.com"
EXPECTED_PATH_PREFIX = "/kind-labs-bots/vorlagen/release/vorlagen/social-media-pro/de/payload/"

SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

ALLOWED_SKILLS = frozenset({
    "klmkt-de-erste-schritte",
    "klmkt-de-instagram-entwurf",
    "klmkt-de-redaktionsplan",
    "klmkt-de-budget-und-reichweite",
    "klmkt-de-freigabe-vor-versand",
    "klmkt-de-update-pruefen",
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
    body = text[end_idx + 5:]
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
    tmp_dir = Path(tempfile.mkdtemp(prefix=".klmkt-extract-", dir=str(parent)))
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed Kind Labs update checker for Social Media Pro (DE)."
    )
    parser.add_argument("--manifest", required=True, type=Path, help="Path to downloaded manifest.json")
    parser.add_argument("--installed", required=True, help="Currently installed SemVer (e.g. 1.0.0)")
    parser.add_argument("--payload", type=Path, help="Path to downloaded .tar.gz payload")
    parser.add_argument("--extract", type=Path, help="New target directory for atomic extraction (requires UPDATE_AVAILABLE)")
    args = parser.parse_args(argv)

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

    extracted_files: list[tuple[str, bytes]] | None = None
    if args.payload is not None:
        extracted_files, perr = validate_payload(
            args.payload,
            manifest["payload_sha256"],
            manifest["version"],
        )
        if perr or extracted_files is None:
            return abort("PAYLOAD_REJECTED", perr or "unknown error")

    if args.extract is not None:
        if not is_newer:
            return abort("EXTRACT_NOT_NEWER", f"manifest {manifest['version']} is not newer than installed {args.installed}")
        if extracted_files is None:
            return abort("EXTRACT_NEEDS_PAYLOAD", "--extract requires --payload")
        eerr = extract_atomic(extracted_files, args.extract)
        if eerr:
            return abort("EXTRACT_ERROR", eerr)

    lines = [
        f"STATUS={status}",
        f"TEMPLATE={manifest['template']}",
        f"LANGUAGE={manifest['language']}",
        f"INSTALLED={args.installed}",
        f"MANIFEST_VERSION={manifest['version']}",
        f"MANIFEST_DATE={manifest['date']}",
        f"PAYLOAD_SHA256={manifest['payload_sha256']}",
    ]
    if args.payload is not None:
        lines.append("PAYLOAD_HASH=OK")
        lines.append(f"PAYLOAD_FILES={len(extracted_files or [])}")
    if args.extract is not None:
        lines.append(f"EXTRACTED={args.extract}")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
