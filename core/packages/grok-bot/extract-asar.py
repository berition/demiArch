#!/usr/bin/env python3
"""Extract, pack, or inject a file into an Electron asar archive."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

_BLOCK_SIZE = 4 * 1024 * 1024


def _validate_entry_name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError(f"unsafe asar entry name: {name!r}")
    if name in (".", ".."):
        raise ValueError(f"unsafe asar entry name: {name!r}")
    if "/" in name or "\\" in name or "\x00" in name or os.path.isabs(name):
        raise ValueError(f"unsafe asar entry name: {name!r}")
    return name


def _safe_dest_path(dest: Path, dest_resolved: Path, rel: str) -> Path:
    if dest.is_symlink():
        raise ValueError(f"refusing symlink destination root: {dest}")
    cur = dest
    if rel:
        for part in rel.split("/"):
            _validate_entry_name(part)
            cur = cur / part
            if cur.is_symlink():
                raise ValueError(f"refusing symlink in destination: {cur}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(dest_resolved):
        raise ValueError(f"asar path escapes destination: {rel!r}")
    return cur


def _read_header(blob: bytes) -> tuple[dict, int]:
    pickle_size = struct.unpack_from("<I", blob, 4)[0]
    header_buf = blob[8 : 8 + pickle_size]
    json_len = struct.unpack_from("<I", header_buf, 4)[0]
    header = json.loads(header_buf[8 : 8 + json_len])
    return header, 8 + pickle_size


def _walk_extract(
    node: dict,
    prefix: str,
    dest: Path,
    dest_resolved: Path,
    blob: bytes,
    data_offset: int,
) -> None:
    if not isinstance(node, dict):
        raise ValueError(f"malformed asar node at {prefix!r}")
    if "link" in node:
        raise ValueError(f"refusing symlink entry in asar: {prefix!r}")
    files = node.get("files")
    if files is not None:
        if not isinstance(files, dict):
            raise ValueError(f"malformed asar directory at {prefix!r}")
        target = _safe_dest_path(dest, dest_resolved, prefix) if prefix else dest
        if target.is_symlink():
            raise ValueError(f"refusing symlink directory: {target}")
        target.mkdir(parents=True, exist_ok=True)
        for name, child in files.items():
            _validate_entry_name(name)
            child_prefix = f"{prefix}/{name}" if prefix else name
            _walk_extract(child, child_prefix, dest, dest_resolved, blob, data_offset)
        return

    path = _safe_dest_path(dest, dest_resolved, prefix)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing symlink file target: {path}")
    if node.get("unpacked"):
        return
    offset = int(node["offset"])
    size = int(node["size"])
    if offset < 0 or size < 0 or data_offset + offset + size > len(blob):
        raise ValueError(f"asar entry out of bounds: {prefix!r}")
    start = data_offset + offset
    path.write_bytes(blob[start : start + size])
    if node.get("executable"):
        os.chmod(path, 0o755)


def extract(asar_path: Path, dest: Path) -> None:
    if dest.is_symlink():
        raise ValueError(f"refusing symlink destination: {dest}")
    blob = asar_path.read_bytes()
    header, data_offset = _read_header(blob)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    _walk_extract(header, "", dest, dest_resolved, blob, data_offset)


def unpacked_paths(asar_path: Path) -> set[str]:
    blob = asar_path.read_bytes()
    header, _ = _read_header(blob)
    found: set[str] = set()

    def walk(node: dict, prefix: str) -> None:
        if "link" in node:
            raise ValueError(f"refusing symlink entry in asar: {prefix!r}")
        files = node.get("files")
        if files is not None:
            for name, child in files.items():
                _validate_entry_name(name)
                walk(child, f"{prefix}/{name}" if prefix else name)
            return
        if node.get("unpacked"):
            found.add(prefix)

    walk(header, "")
    return found


def _integrity(data: bytes) -> dict:
    blocks = [
        hashlib.sha256(data[i : i + _BLOCK_SIZE]).hexdigest()
        for i in range(0, max(len(data), 1), _BLOCK_SIZE)
    ]
    if not data:
        blocks = [hashlib.sha256(b"").hexdigest()]
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": _BLOCK_SIZE,
        "blocks": blocks,
    }


def _pickle_string(payload: bytes) -> bytes:
    body = struct.pack("<I", len(payload)) + payload
    body += b"\x00" * ((4 - (len(body) % 4)) % 4)
    return struct.pack("<I", len(body)) + body


def pack(src: Path, asar_path: Path, unpacked: set[str]) -> None:
    files_header: dict = {"files": {}}
    blobs: list[bytes] = []
    offset = 0

    def ensure_dir(parts: list[str]) -> dict:
        node = files_header
        for part in parts:
            node = node["files"].setdefault(part, {"files": {}})
        return node

    for path in sorted(src.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(src).as_posix()
        data = path.read_bytes()
        entry: dict = {"size": len(data), "integrity": _integrity(data)}
        parent = ensure_dir(rel.split("/")[:-1]) if "/" in rel else files_header
        if rel in unpacked:
            entry["unpacked"] = True
        else:
            entry["offset"] = str(offset)
            blobs.append(data)
            offset += len(data)
        parent["files"][path.name] = entry

    header_json = json.dumps(files_header, separators=(",", ":")).encode()
    header_pickle = _pickle_string(header_json)
    prefix = struct.pack("<II", 4, len(header_pickle))
    asar_path.write_bytes(prefix + header_pickle + b"".join(blobs))


def _copy_tree_no_symlinks(src: Path, dest: Path, dest_resolved: Path) -> None:
    if src.is_symlink():
        raise ValueError(f"refusing symlink unpacked directory: {src}")
    for root, dirs, files in os.walk(src, followlinks=False):
        root_path = Path(root)
        rel_root = root_path.relative_to(src)
        rel_prefix = "" if rel_root == Path(".") else rel_root.as_posix()
        for dname in dirs:
            _validate_entry_name(dname)
            src_dir = root_path / dname
            if src_dir.is_symlink():
                raise ValueError(f"refusing symlink in unpacked tree: {src_dir}")
            rel_dir = f"{rel_prefix}/{dname}" if rel_prefix else dname
            target_dir = _safe_dest_path(dest, dest_resolved, rel_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
        for fname in files:
            _validate_entry_name(fname)
            src_file = root_path / fname
            if src_file.is_symlink():
                raise ValueError(f"refusing symlink in unpacked tree: {src_file}")
            rel_file = f"{rel_prefix}/{fname}" if rel_prefix else fname
            target_file = _safe_dest_path(dest, dest_resolved, rel_file)
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_file, target_file)
            shutil.copymode(src_file, target_file)


def inject_tray(asar_path: Path, unpacked_dir: Path, tray_path: Path) -> None:
    """Keep the asar packed. Add a main-process wrapper and rewrite package.json."""
    # makepkg symlinks local source=() files into $srcdir/, so follow a symlink
    # on tray_path and verify the resolved target is a regular file.
    tray_resolved = tray_path.resolve(strict=True)
    if not tray_resolved.is_file():
        raise ValueError(f"tray file is not a regular file: {tray_path}")
    keep_unpacked = unpacked_paths(asar_path)
    with tempfile.TemporaryDirectory(prefix="asar-inject-") as tmp:
        dest = Path(tmp) / "app"
        extract(asar_path, dest)
        dest_resolved = dest.resolve()
        if unpacked_dir.exists() or unpacked_dir.is_symlink():
            if unpacked_dir.is_symlink():
                raise ValueError(f"refusing symlink unpacked directory: {unpacked_dir}")
            if unpacked_dir.is_dir():
                _copy_tree_no_symlinks(unpacked_dir, dest, dest_resolved)
        tray_dest = _safe_dest_path(dest, dest_resolved, "dist/electron-main/linux-tray.cjs")
        tray_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tray_path, tray_dest)
        pkg_path = _safe_dest_path(dest, dest_resolved, "package.json")
        data = json.loads(pkg_path.read_text())
        data["main"] = "dist/electron-main/linux-tray.cjs"
        pkg_path.write_text(json.dumps(data, indent=2) + "\n")
        pack(dest, asar_path, keep_unpacked)


def main() -> int:
    if len(sys.argv) == 3:
        extract(Path(sys.argv[1]), Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 5 and sys.argv[1] == "inject-tray":
        inject_tray(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        return 0
    print(
        "usage:\n"
        f"  {sys.argv[0]} <archive.asar> <dest-dir>\n"
        f"  {sys.argv[0]} inject-tray <archive.asar> <asar.unpacked> <linux-tray.cjs>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
