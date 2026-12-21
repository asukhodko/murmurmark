"""Lossless cold storage for old MurmurMark evidence. Paths and file bytes stay valid."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import time


SPEC = importlib.util.spec_from_file_location("retention_compaction", Path(__file__).with_name("compact-derived-artifacts.py"))
assert SPEC and SPEC.loader
compact = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compact)
MIN_BYTES = 64 * 1024
COMPRESSED = 0x20  # Darwin UF_COMPRESSED
SHA = re.compile(r"[0-9a-f]{64}")
ARCHIVE_DIRS = ("transcript-simple", "transcript-rich", "preprocess")


def inside(root: Path, path: Path) -> bool:
    return path.is_relative_to(root) and ".." not in path.parts and path.resolve() == path


def regular(root: Path, path: Path) -> os.stat_result:
    if not inside(root, path):
        raise ValueError(f"unsafe path: {path}")
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        raise ValueError(f"not a private regular file: {path}")
    return s


def identity(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def clone_id(path: Path) -> int:
    # Darwin sys/attr.h: extended common CLONEID in the fork bitmap.
    attrs = struct.pack("=HH5I", 5, 0, 0, 0, 0, 0, 0x100)
    buf = ctypes.create_string_buffer(12)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.getattrlist(os.fsencode(path), attrs, buf, 12, 0x20):
        raise OSError(ctypes.get_errno(), "filesystem cannot verify clone identity")
    length, value = struct.unpack("=IQ", buf.raw)
    if length != 12 or not value:
        raise ValueError("missing filesystem clone identity")
    return value


def share_blocks(source: Path, dest: Path, original: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.clonefile(os.fsencode(source), os.fsencode(dest), 0):
        raise OSError(ctypes.get_errno(), "clonefile failed")
    # COPYFILE_METADATA (stat, ACL and xattrs), not donor metadata.
    if libc.copyfile(os.fsencode(original), os.fsencode(dest), None, 7):
        raise OSError(ctypes.get_errno(), "cannot preserve destination metadata")


def replace_verified(root, path, stats, apply, expected=None, donor=None, deadline=None):
    before = regular(root, path)
    if donor is None and getattr(before, "st_flags", 0) & COMPRESSED:
        return
    if donor is not None:
        donor_before = regular(root, donor)
        if donor == path or donor_before.st_size != before.st_size:
            raise ValueError("invalid same-content source")
        if sys.platform == "darwin" and clone_id(path) == clone_id(donor):
            return
    stats["candidate_files"] += 1
    stats["candidate_bytes"] += before.st_size
    if not apply:
        return
    if sys.platform != "darwin":
        raise ValueError("transparent storage requires a supported macOS filesystem")
    original_hash = compact.sha256_file(path)
    if expected is not None and original_hash != expected:
        raise ValueError(f"fingerprint changed: {path}")
    with tempfile.TemporaryDirectory(prefix=".mm-storage-", dir=path.parent) as td:
        dest = Path(td) / "payload"
        if donor is None:
            timeout = 90 if deadline is None else max(0.001, deadline - time.monotonic())
            subprocess.run(["/usr/bin/ditto", "--noclone", "--hfsCompression", str(path), str(dest)],
                           check=True, capture_output=True, timeout=timeout)
        else:
            share_blocks(donor, dest, path)
        after = regular(root, dest)
        saving = (before.st_blocks - after.st_blocks) * 512
        if donor is None and (not after.st_flags & COMPRESSED or saving <= 0):
            stats["not_beneficial"] += 1
            return
        if (after.st_mode, after.st_uid, after.st_gid, after.st_flags & ~COMPRESSED,
            after.st_size, after.st_mtime_ns) != (before.st_mode, before.st_uid, before.st_gid,
            before.st_flags & ~COMPRESSED, before.st_size, before.st_mtime_ns) or compact.sha256_file(dest) != original_hash:
            raise ValueError(f"replacement verification failed: {path}")
        if donor is not None and (clone_id(dest) != clone_id(donor)
                                  or identity(regular(root, donor)) != identity(donor_before)):
            raise ValueError("donor changed")
        if identity(regular(root, path)) != identity(before):
            raise ValueError(f"original changed: {path}")
        with dest.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(dest, path)
        stats["changed_files"] += 1
        if donor is None:
            stats["allocated_bytes_saved"] += saving
        else:
            stats["clone_shared_logical_bytes"] += before.st_size


def old_final(session: Path) -> bool:
    if not inside(session, session / "session.json"):
        return False
    manifest = compact.read_json(session / "session.json") or {}
    ended = compact.parse_datetime(manifest.get("ended_at") or manifest.get("stopped_at"))
    return bool(manifest.get("status") in {"completed", "completed_with_warnings"}
                and ended and ended <= datetime.now(timezone.utc) - compact.RETENTION_AGE)


def inactive_non_debug(session):
    if os.path.lexists(session / "session.lock"):
        return False
    for rel, finished in (("derived/meeting-lifecycle/state.json", {"ready", "ready_with_review"}),
                          ("derived/pipeline-run/pipeline_run_state.json",
                           {"passed", "completed", "deferred_budget_exhausted"})):
        path = session / rel
        if not inside(session, path):
            return False
        if path.exists():
            state = compact.read_json(path)
            if not state or state.get("keep_debug_artifacts") or state.get("status") not in finished:
                return False
    return True


def pack_archive(session, stats, apply, deadline=None):
    """Caller owns the lifecycle and compaction locks when applying."""
    receipt = session / "derived/retention/derived_compaction.json"
    if not inside(session, receipt) or not old_final(session):
        return
    data = compact.read_json(receipt) or {}
    verification = data.get("verification") or {}
    if not (data.get("schema") == compact.MANIFEST_SCHEMA and data.get("session") == str(session)
            and data.get("mode") == "transcript_only" and data.get("status") in {"applied", "verified"}
            and verification.get("passed") is True and verification.get("raw_deleted") is True):
        return
    raw, keep = data.get("raw_audio"), data.get("retained_outputs")
    if not raw or not keep or any(not inside(session, session / row["path"]) for row in raw + keep):
        raise ValueError("invalid archive identities")
    if compact.absent_identity_failures(session, raw):
        raise ValueError("archive contains restored raw audio")
    if apply and deadline is None and compact.compare_identities(session, keep):
        raise ValueError("archived transcript or evidence has changed")
    for sub in ARCHIVE_DIRS:
        directory = session / "derived" / sub
        if not inside(session, directory):
            raise ValueError("unsafe diagnostic tree")
        for base, dirs, files in os.walk(directory):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(base) / d).is_symlink())
            for name in sorted(files):
                if deadline is not None and time.monotonic() >= deadline:
                    stats["budget_reached"] = 1
                    return
                path = Path(base) / name
                if path.suffix not in {".json", ".jsonl"} or not path.is_file() or path.is_symlink():
                    continue
                s = path.stat()
                if s.st_nlink != 1:
                    stats["skipped_hardlinks"] += 1
                    continue
                size = s.st_size
                if size >= MIN_BYTES and (deadline is None or size <= 4 * 1024**2):
                    replace_verified(session, path, stats, apply, deadline=deadline)


def validate_fingerprint(session, relative, digest):
    if (not isinstance(relative, str) or Path(relative).is_absolute() or not isinstance(digest, str)
            or not SHA.fullmatch(digest)):
        raise ValueError("invalid file pin identity")
    path = session / relative
    regular(session, path)
    return path


ECHO = Path("derived/preprocess/echo-promotion-v1")


def echo_file_policy(session):
    report = session / ECHO / "session_report.json"
    if not inside(session, report):
        raise ValueError("unsafe echo report")
    data = compact.read_json(report) or {}
    if data.get("schema") != "murmurmark.echo_suppression_promotion_session/v1":
        return None
    selected = (data.get("selection") or {}).get("fingerprint") or {}
    if selected.get("path") != str(ECHO / "selected_mic_for_asr.wav"):
        return None
    pack = {}
    for name, candidate in data["candidates"].items():
        if not re.fullmatch(r"[\w-]+", name):
            raise ValueError("invalid echo candidate")
        for fp in candidate.get("fingerprints", {}).values():
            relative = Path(fp["path"])
            if (relative.parent != Path("candidates") / name
                    or relative.name not in {"mic_for_asr.wav", "engine_native.wav"}):
                continue
            pack[str(ECHO / relative)] = fp["sha256"]
    return {"schema": "murmurmark.artifact_pin/v1", "session": session.name,
            "keep": {selected["path"]: selected["sha256"]}, "pack": pack}


def pinned_windows(session, keep, windows, stats, apply, restore):
    import meeting_working_set as work

    receipt_path = session / work.RECEIPT
    if not inside(session, receipt_path) or work.RECEIPT in keep:
        raise ValueError("unsafe working-set receipt")
    receipt = compact.read_json(receipt_path) if receipt_path.exists() else {"schema": work.SCHEMA, "chunks": {}}
    if not receipt or receipt.get("schema") != work.SCHEMA or not isinstance(receipt.get("chunks"), dict):
        raise ValueError("invalid working-set receipt")
    for rel, row in windows.items():
        wav = session / rel
        if Path(rel).is_absolute() or not work.chunk_path(session, wav) or not isinstance(row, dict):
            raise ValueError("not a primary-ASR PCM window")
        src, digest = row["source"], row["sha256"]
        source = work.source_path(session, src)
        if src not in keep or source is None or not SHA.fullmatch(digest):
            raise ValueError("PCM window needs a pinned canonical source and digest")
        base = wav.with_suffix("")
        for ext in (".json", ".meta.json"):
            regular(session, base.with_suffix(ext))
        meta = compact.read_json(base.with_suffix(".meta.json")) or {}
        key = meta["identity"]
        source_state = regular(session, source)
        proof = {"identity_sha256": work.cache.content_sha256(key),
                 "source": {"path": src, "bytes": source_state.st_size, "sha256": keep[src]}}
        present = wav.exists()
        if not present and receipt["chunks"].get(rel) != proof:
            raise ValueError("missing PCM without matching eviction receipt")
        if present:
            before = regular(session, wav)
            if compact.sha256_file(wav) != digest or not work.cache.validate_chunk_cache(base, key)[0]:
                raise ValueError("changed PCM or inference evidence")
        if present == restore:
            continue
        valid, reason = work.validate_reconstructed_chunk(base, source, key, file_sha256=digest,
                                                         restore=restore and apply)
        if not valid:
            raise ValueError(f"PCM reconstruction failed: {reason}")
        stats["reproducible_windows"] += 1
        if apply and not restore:
            receipt["chunks"][rel] = proof
            work.write_receipt(receipt_path, receipt)
            if identity(regular(session, wav)) != identity(before) or identity(regular(session, source)) != identity(source_state):
                raise ValueError("PCM window or source changed")
            wav.unlink()
            stats["evicted_window_bytes"] += before.st_size
        elif apply:
            stats["restored_windows"] += 1


def pack_pin(session, stats, apply, *, restore=False):
    marker = session / compact.ARTIFACT_PIN
    if not old_final(session):
        return
    if os.path.lexists(marker):
        regular(session, marker)
        policy = compact.read_json(marker) or {}
    else:
        policy = echo_file_policy(session)
        if policy is None:
            return
    keep, pack, windows = policy.get("keep"), policy.get("pack", {}), policy.get("rebuildable", {})
    if (policy.get("schema") != "murmurmark.artifact_pin/v1" or policy.get("session") != session.name
            or not isinstance(keep, dict) or not keep or not isinstance(pack, dict) or not isinstance(windows, dict)
            or set(keep) & (set(pack) | set(windows)) or set(pack) & set(windows)):
        raise ValueError("invalid file pin; preserving entire session")
    manifest = compact.read_json(session / "session.json") or {}
    if compact.raw_files(session, manifest)[1]:
        raise ValueError("pinned raw not intact")
    donors = {}
    for relative, digest in keep.items():
        path = validate_fingerprint(session, relative, digest)
        if compact.sha256_file(path) != digest:
            raise ValueError("pinned input changed")
        if path.suffix.lower() == ".wav":
            donors[digest] = path
    candidates = []
    for relative, digest in pack.items():
        path = validate_fingerprint(session, relative, digest)
        if path.suffix != ".wav" or not path.is_relative_to(session / "derived/preprocess"):
            raise ValueError("only explicitly fingerprinted preprocessing WAVs can be packed")
        candidates.append((path, digest))
    if windows and apply:
        # A stale entry later in a private policy must not partially evict earlier windows.
        if any(compact.sha256_file(path) != digest for path, digest in candidates):
            raise ValueError("pinned candidate changed")
        pinned_windows(session, keep, windows, Counter(), False, restore)
    for path, digest in candidates:
        if not restore:
            replace_verified(session, path, stats, apply, digest, donors.get(digest))
        donors.setdefault(digest, path)
    if windows:
        pinned_windows(session, keep, windows, stats, apply, restore)


def pack_corpus(root, stats, apply):
    directory = root / "_reports/target-me-identifiability-corpus-v1"
    current = directory / "current.json"
    regular(root, current)
    pointer = compact.read_json(current) or {}
    fingerprint = pointer.get("fingerprint", "")
    if (pointer.get("schema") != "murmurmark.target_me_identifiability_current/v1"
            or not SHA.fullmatch(fingerprint) or pointer.get("publication") != "published/" + fingerprint):
        raise ValueError("invalid corpus pointer")
    published = directory / "published"
    generations = [published / fingerprint] + sorted(d for d in published.iterdir() if d.name != fingerprint)
    matches = {}
    cutoff = time.time() - compact.RETENTION_AGE.total_seconds()
    for d in generations:
        manifest = d / "publication_manifest.json"
        if not SHA.fullmatch(d.name) or regular(root, manifest).st_mtime > cutoff:
            continue
        data = compact.read_json(manifest) or {}
        files = data.get("files")
        tree = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        if (data.get("schema") != "murmurmark.target_me_identifiability_publication/v1" or data.get("fingerprint") != d.name
                or not isinstance(files, list) or hashlib.sha256(tree).hexdigest() != data.get("tree_fingerprint")):
            raise ValueError("invalid corpus manifest")
        for row in files:
            if not row["path"].endswith(".wav"):
                continue
            digest = row["sha256"]
            path = validate_fingerprint(d, row["path"], digest)
            s = path.stat()
            if s.st_size != row["bytes"]:
                raise ValueError("corpus file size mismatch")
            if s.st_mtime > cutoff:
                continue
            if digest in matches:
                replace_verified(directory, path, stats, apply, digest, matches[digest])
            else:
                matches[digest] = path


@contextmanager
def session_locks(session):
    lock = session / "derived/retention/derived_compaction.lock"
    if not inside(session, lock):
        raise ValueError("unsafe compaction lock")
    with compact.idle_session(session, session.parent), compact.compaction_lock(session):
        if not inactive_non_debug(session):
            raise ValueError("session is active")
        yield


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("plan", "apply", "restore"))
    ap.add_argument("scope", choices=("archive", "pins", "corpus"))
    ap.add_argument("--session", help="One session directory name, never latest.")
    ap.add_argument("--sessions-root", type=Path, default=Path("sessions"))
    args = ap.parse_args()
    root = args.sessions_root.absolute()
    apply = args.action != "plan"
    if args.action == "restore" and (args.scope != "pins" or not args.session):
        ap.error("restore requires pins --session SESSION_ID")
    if not inside(root, root) or not root.is_dir():
        ap.error("unsafe sessions root")
    if args.session and (not compact.SESSION_NAME_RE.fullmatch(args.session)
                         or Path(args.session).name != args.session or args.scope == "corpus"):
        ap.error("invalid --session")
    if apply and sys.platform != "darwin":
        ap.error("apply requires macOS")
    if apply:
        os.nice(15)
    rows = {}
    errors = {}
    if args.scope == "corpus":
        stats = Counter()
        # Publications are immutable; use a separate writer lock for concurrent maintenance.
        try:
            if apply:
                lock = root / "_reports/target-me-identifiability-corpus-v1/.retention.lock"
                if not inside(root, lock):
                    raise ValueError("unsafe corpus lock")
                with lock.open("a+") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    pack_corpus(root, stats, apply)
            else:
                pack_corpus(root, stats, apply)
        except BlockingIOError:
            stats["busy"] = 1
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors["corpus"] = str(exc)
        rows["corpus"] = stats
    else:
        pins, _ = compact.discover_pins(root, [], strict=True, project_home=Path(__file__).resolve().parents[1])
        sessions = [root / args.session] if args.session else sorted(root.iterdir())
        for session in sessions:
            if not compact.SESSION_NAME_RE.fullmatch(session.name) or not inside(root, session) or not old_final(session):
                continue
            if not inactive_non_debug(session):
                continue
            if (args.scope == "pins") != (session.name in pins):
                continue
            if args.scope == "archive" and not (session / "derived/retention/derived_compaction.json").is_file():
                continue
            if (args.scope == "pins" and not os.path.lexists(session / compact.ARTIFACT_PIN)
                    and not (session / ECHO / "session_report.json").is_file()):
                continue
            operation = pack_archive if args.scope == "archive" else pack_pin
            options = {"restore": args.action == "restore"} if args.scope == "pins" else {}
            stats = Counter()
            try:
                if apply:
                    with session_locks(session):
                        operation(session, stats, True, **options)
                else:
                    operation(session, stats, False, **options)
            except BlockingIOError:
                stats["busy"] = 1
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                errors[session.name] = str(exc)
            if stats:
                rows[session.name] = stats
    total = sum(rows.values(), Counter())
    print(json.dumps({"scope": args.scope, "sessions_or_corpora": len(rows), **total, "errors": errors}))
    if apply:
        report = root / f"_reports/retention-compaction/maintenance/{time.time_ns()}-{args.scope}.json"
        if not inside(root, report):
            raise ValueError("unsafe report path")
        compact.atomic_write_json(report, {"created_at": compact.now(), "action": args.action,
                                           "rows": rows, "totals": total, "errors": errors})
        print(f"report: {report}")
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
