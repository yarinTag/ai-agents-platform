#!/usr/bin/env python3
"""Offline Ed25519 verifier for signed air-gap bundles (AI-67)."""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

BUNDLE_SCHEMA = "ai-agents-platform.airgap-manifest.v1"
BUNDLE_VERSION = "1"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_RESERVED_NAMES = frozenset({"manifest.json", "manifest.sig"})


class BundleVerificationError(ValueError):
    """Raised when an air-gap bundle fails offline integrity or signature verification."""


def _validate_rel_path(rel_path: str) -> str:
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
        raise BundleVerificationError(f"Invalid manifest path: {rel_path!r}.")
    if "\\" in rel_path or rel_path.startswith("/") or re.match(r"^[A-Za-z]:", rel_path):
        raise BundleVerificationError(f"Unsafe manifest path: {rel_path!r}.")
    posix = PurePosixPath(rel_path)
    if not posix.parts or any(part in ("", ".", "..") for part in posix.parts):
        raise BundleVerificationError(f"Path traversal rejected in manifest: {rel_path!r}.")
    normalized = posix.as_posix()
    if normalized != rel_path or normalized in _RESERVED_NAMES:
        raise BundleVerificationError(f"Non-canonical or reserved manifest path: {rel_path!r}.")
    return normalized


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


def _load_public_key(public_key_pem: bytes) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(public_key_pem)
    if not isinstance(key, Ed25519PublicKey):
        raise BundleVerificationError("Verification key must be an Ed25519 public key in PEM format.")
    return key


def _inventory_bundle_files(bundle_dir: Path) -> set[str]:
    try:
        root_stat = os.lstat(bundle_dir)
    except OSError as exc:
        raise BundleVerificationError(f"Bundle directory not accessible: {bundle_dir}.") from exc
    if stat.S_ISLNK(root_stat.st_mode):
        raise BundleVerificationError("Bundle root must not be a symlink.")
    if not stat.S_ISDIR(root_stat.st_mode):
        raise BundleVerificationError("Bundle path is not a directory.")

    actual: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(bundle_dir, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        for dirname in dirnames:
            dpath = current_dir / dirname
            st = os.lstat(dpath)
            if stat.S_ISLNK(st.st_mode):
                raise BundleVerificationError(f"Symlink directory detected in bundle: {dpath}.")
            if not stat.S_ISDIR(st.st_mode):
                raise BundleVerificationError(f"Non-directory entry detected in bundle: {dpath}.")
        for filename in filenames:
            fpath = current_dir / filename
            st = os.lstat(fpath)
            if stat.S_ISLNK(st.st_mode):
                raise BundleVerificationError(f"Symlink file detected in bundle: {fpath}.")
            if not stat.S_ISREG(st.st_mode):
                raise BundleVerificationError(f"Special non-regular file detected in bundle: {fpath}.")
            rel = fpath.relative_to(bundle_dir).as_posix()
            actual.add(rel)
    return actual


def verify_airgap_bundle(
    bundle_dir: str | Path,
    *,
    public_key_pem: bytes,
) -> dict[str, Any]:
    """Verify Ed25519 signature, canonical manifest, exact file inventory, and SHA-256 digests offline."""
    root = Path(bundle_dir)
    pub_key = _load_public_key(public_key_pem)
    raw_pub = pub_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    actual_all = _inventory_bundle_files(root)
    if "manifest.json" not in actual_all or "manifest.sig" not in actual_all:
        raise BundleVerificationError("Bundle is missing manifest.json or manifest.sig.")

    manifest_bytes = (root / "manifest.json").read_bytes()
    sig_raw_text = (root / "manifest.sig").read_bytes().strip()
    try:
        signature = base64.b64decode(sig_raw_text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BundleVerificationError("manifest.sig is not valid base64.") from exc
    if len(signature) != 64:
        raise BundleVerificationError("Ed25519 signature must be exactly 64 bytes.")
    try:
        pub_key.verify(signature, manifest_bytes)
    except InvalidSignature as exc:
        raise BundleVerificationError("Ed25519 signature verification failed for manifest.json.") from exc

    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleVerificationError("manifest.json is not valid UTF-8 JSON.") from exc
    if not isinstance(manifest, dict):
        raise BundleVerificationError("manifest.json root must be a JSON object.")
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if not hmac.compare_digest(manifest_bytes, canonical):
        raise BundleVerificationError("manifest.json is not in canonical JSON form.")
    if manifest.get("schema") != BUNDLE_SCHEMA or manifest.get("bundle_version") != BUNDLE_VERSION:
        raise BundleVerificationError("Unsupported air-gap manifest schema or version.")

    signer_fp = manifest.get("signer_public_key_sha256")
    expected_fp = hashlib.sha256(raw_pub).hexdigest()
    if not isinstance(signer_fp, str) or not signer_fp or not hmac.compare_digest(signer_fp, expected_fp):
        raise BundleVerificationError("Manifest signer_public_key_sha256 is missing or does not match verification key.")

    image_digests = manifest.get("image_digests", {})
    if not isinstance(image_digests, dict):
        raise BundleVerificationError("Manifest image_digests must be an object.")
    for name, digest in image_digests.items():
        if not isinstance(name, str) or not name or not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest):
            raise BundleVerificationError(f"Invalid image digest entry for {name!r}.")

    files = manifest.get("files")
    if not isinstance(files, list):
        raise BundleVerificationError("Manifest 'files' must be a list.")

    expected_entries: dict[str, dict[str, Any]] = {}
    for entry in files:
        if not isinstance(entry, dict):
            raise BundleVerificationError("Manifest file entry must be an object.")
        rel_path = _validate_rel_path(entry.get("path"))
        sha = entry.get("sha256")
        size = entry.get("size_bytes")
        if not isinstance(sha, str) or not _HEX64_RE.fullmatch(sha):
            raise BundleVerificationError(f"Invalid sha256 digest for {rel_path}.")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise BundleVerificationError(f"Invalid size_bytes for {rel_path}.")
        if rel_path in expected_entries:
            raise BundleVerificationError(f"Duplicate manifest entry: {rel_path}.")
        expected_entries[rel_path] = {"sha256": sha, "size_bytes": size}

    actual_artifacts = actual_all - _RESERVED_NAMES
    expected_paths = set(expected_entries.keys())
    missing = sorted(expected_paths - actual_artifacts)
    if missing:
        raise BundleVerificationError(f"Missing bundle artifacts: {missing}.")
    extra = sorted(actual_artifacts - expected_paths)
    if extra:
        raise BundleVerificationError(f"Unexpected extra files in bundle: {extra}.")

    for rel_path, spec in sorted(expected_entries.items()):
        target = root.joinpath(*PurePosixPath(rel_path).parts)
        actual_sha, actual_size = _sha256_file(target)
        if actual_size != spec["size_bytes"]:
            raise BundleVerificationError(f"Size mismatch for {rel_path}.")
        if not hmac.compare_digest(actual_sha, spec["sha256"]):
            raise BundleVerificationError(f"SHA-256 mismatch for {rel_path}.")

    return {
        "verified": True,
        "bundle_dir": str(root),
        "file_count": len(expected_entries),
        "image_digests": dict(sorted(image_digests.items())),
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify an Ed25519-signed air-gap bundle offline.")
    parser.add_argument("--bundle-dir", required=True)
    parser.add_argument("--public-key", required=True, help="Path to Ed25519 public key PEM.")
    args = parser.parse_args(argv)
    try:
        result = verify_airgap_bundle(args.bundle_dir, public_key_pem=Path(args.public_key).read_bytes())
    except BundleVerificationError as exc:
        print(f"VERIFICATION FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
