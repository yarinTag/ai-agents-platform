#!/usr/bin/env python3
"""Deterministic Ed25519-signed air-gap bundle builder (AI-67)."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BUNDLE_SCHEMA = "ai-agents-platform.airgap-manifest.v1"
BUNDLE_VERSION = "1"
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_CATEGORY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_RESERVED_NAMES = frozenset({"manifest.json", "manifest.sig"})


class BundleBuildError(ValueError):
    """Raised when an air-gap bundle source violates safety or integrity requirements."""


def _validate_rel_path(rel_path: str) -> PurePosixPath:
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
        raise BundleBuildError(f"Invalid relative bundle path: {rel_path!r}.")
    if "\\" in rel_path or rel_path.startswith("/") or re.match(r"^[A-Za-z]:", rel_path):
        raise BundleBuildError(f"Non-portable or absolute path rejected: {rel_path!r}.")
    posix = PurePosixPath(rel_path)
    parts = posix.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise BundleBuildError(f"Path traversal segment rejected: {rel_path!r}.")
    return posix


def _assert_not_symlink_path(path: Path) -> None:
    current = path
    while True:
        try:
            st = os.lstat(current)
        except OSError as exc:
            raise BundleBuildError(f"Source path cannot be inspected: {path}.") from exc
        if stat.S_ISLNK(st.st_mode):
            raise BundleBuildError(f"Symlink rejected: {current}.")
        parent = current.parent
        if parent == current:
            break
        current = parent


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _iter_safe_files(source_root: Path) -> list[tuple[PurePosixPath, Path]]:
    _assert_not_symlink_path(source_root)
    root_stat = os.lstat(source_root)
    if stat.S_ISREG(root_stat.st_mode):
        rel = _validate_rel_path(source_root.name)
        return [(rel, source_root)]
    if not stat.S_ISDIR(root_stat.st_mode):
        raise BundleBuildError(f"Source is neither a regular file nor directory: {source_root}.")
    collected: list[tuple[PurePosixPath, Path]] = []
    for dirpath, dirnames, filenames in os.walk(source_root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        dirnames.sort()
        filenames.sort()
        for dirname in dirnames:
            dpath = current_dir / dirname
            st = os.lstat(dpath)
            if stat.S_ISLNK(st.st_mode):
                raise BundleBuildError(f"Symlink directory rejected: {dpath}.")
            if not stat.S_ISDIR(st.st_mode):
                raise BundleBuildError(f"Non-directory entry rejected: {dpath}.")
        for filename in filenames:
            fpath = current_dir / filename
            st = os.lstat(fpath)
            if stat.S_ISLNK(st.st_mode):
                raise BundleBuildError(f"Symlink file rejected: {fpath}.")
            if not stat.S_ISREG(st.st_mode):
                raise BundleBuildError(f"Special non-regular file rejected: {fpath}.")
            rel_str = fpath.relative_to(source_root).as_posix()
            collected.append((_validate_rel_path(rel_str), fpath))
    return collected


def _load_ed25519_private_key(private_key_pem: bytes, password: bytes | None = None) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(private_key_pem, password=password)
    if not isinstance(key, Ed25519PrivateKey):
        raise BundleBuildError("Signing key must be an Ed25519 private key in PEM format.")
    return key


def _normalize_image_digests(image_digests: dict[str, str] | None) -> dict[str, str]:
    if not image_digests:
        return {}
    normalized: dict[str, str] = {}
    for name, digest in image_digests.items():
        if not isinstance(name, str) or not name.strip():
            raise BundleBuildError("Image digest key must be a non-empty string.")
        if not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest.strip()):
            raise BundleBuildError(f"Invalid image digest for '{name}': expected sha256:<64 hex>.")
        normalized[name.strip()] = digest.strip()
    return dict(sorted(normalized.items()))


def build_airgap_bundle(
    output_dir: str | Path,
    *,
    sources: list[tuple[str, str | Path]],
    private_key_pem: bytes,
    image_digests: dict[str, str] | None = None,
    password: bytes | None = None,
) -> dict[str, Any]:
    """Copy verified artifacts into output_dir and write canonical manifest.json + Ed25519 manifest.sig."""
    if not sources:
        raise BundleBuildError("At least one source (category, path) pair is required.")
    out_path = Path(output_dir)
    if out_path.exists():
        if os.path.islink(out_path):
            raise BundleBuildError(f"Output directory must not be a symlink: {out_path}.")
        if not out_path.is_dir():
            raise BundleBuildError(f"Output path exists and is not a directory: {out_path}.")
        if any(out_path.iterdir()):
            raise BundleBuildError(f"Output directory must be empty before building: {out_path}.")
    out_resolved = out_path.resolve()
    signing_key = _load_ed25519_private_key(private_key_pem, password=password)
    pub_raw = signing_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    normalized_digests = _normalize_image_digests(image_digests)

    planned: list[tuple[str, PurePosixPath, Path]] = []
    seen_dest: set[str] = set()
    for category, raw_src in sources:
        cat = category.strip().lower()
        if not _CATEGORY_RE.match(cat):
            raise BundleBuildError(f"Invalid artifact category name: {category!r}.")
        src_path = Path(raw_src)
        _assert_not_symlink_path(src_path)
        src_resolved = src_path.resolve()
        if out_resolved == src_resolved or src_resolved in out_resolved.parents:
            raise BundleBuildError("Output directory must not be inside a source directory.")
        for rel, full_src in _iter_safe_files(src_path):
            dest_rel = _validate_rel_path(f"{cat}/{rel.as_posix()}")
            dest_key = dest_rel.as_posix()
            dest_fold = dest_key.lower()
            if dest_fold in _RESERVED_NAMES or dest_fold in seen_dest:
                raise BundleBuildError(f"Duplicate or reserved bundle path: {dest_key}.")
            seen_dest.add(dest_fold)
            planned.append((cat, dest_rel, full_src))

    planned.sort(key=lambda item: item[1].as_posix())
    out_path.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for cat, dest_rel, full_src in planned:
        dest_file = out_path.joinpath(*dest_rel.parts)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(full_src, dest_file)
        sha256_hex, size_bytes = _sha256_file(dest_file)
        entries.append({
            "category": cat,
            "path": dest_rel.as_posix(),
            "sha256": sha256_hex,
            "size_bytes": size_bytes,
        })

    manifest = {
        "bundle_version": BUNDLE_VERSION,
        "files": entries,
        "image_digests": normalized_digests,
        "schema": BUNDLE_SCHEMA,
        "signer_public_key_sha256": hashlib.sha256(pub_raw).hexdigest(),
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    signature = signing_key.sign(manifest_bytes)
    (out_path / "manifest.json").write_bytes(manifest_bytes)
    (out_path / "manifest.sig").write_bytes(base64.b64encode(signature) + b"\n")
    return {
        "bundle_dir": str(out_path),
        "file_count": len(entries),
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "signer_public_key_sha256": manifest["signer_public_key_sha256"],
    }


def _parse_kv(raw: str, flag_name: str) -> tuple[str, str]:
    if "=" not in raw:
        raise BundleBuildError(f"{flag_name} expects KEY=VALUE, got {raw!r}.")
    k, v = raw.split("=", 1)
    if not k.strip() or not v.strip():
        raise BundleBuildError(f"{flag_name} expects non-empty KEY=VALUE, got {raw!r}.")
    return k.strip(), v.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a deterministic Ed25519-signed air-gap bundle.")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--private-key", required=True, help="Path to Ed25519 private key PEM.")
    parser.add_argument("--helm-dir", help="Helm chart directory.")
    parser.add_argument("--migrations-dir", help="Migration SQL directory.")
    parser.add_argument("--wheels-dir", help="Offline Python wheels directory.")
    parser.add_argument("--artifact", action="append", default=[], help="CATEGORY=PATH entry.")
    parser.add_argument("--image-digest", action="append", default=[], help="NAME=sha256:<64hex> entry.")
    args = parser.parse_args(argv)

    sources: list[tuple[str, str | Path]] = []
    if args.helm_dir:
        sources.append(("helm", args.helm_dir))
    if args.migrations_dir:
        sources.append(("migrations", args.migrations_dir))
    if args.wheels_dir:
        sources.append(("wheels", args.wheels_dir))
    try:
        for item in args.artifact:
            sources.append(_parse_kv(item, "--artifact"))
        digests = dict(_parse_kv(item, "--image-digest") for item in args.image_digest)
        key_pem = Path(args.private_key).read_bytes()
        result = build_airgap_bundle(args.output_dir, sources=sources, private_key_pem=key_pem, image_digests=digests)
    except BundleBuildError as exc:
        print(f"BUILD FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
