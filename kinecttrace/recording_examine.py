"""Read-only native recording preflight. Never accepts incomplete acquisitions."""
from __future__ import annotations
import json
from pathlib import Path


def _read_json(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path.name}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid object in {path.name}")
    return obj


def examine_recording(path):
    """Report manifest-backed acquisition integrity, without decoding frames."""
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("Recording path is not a directory")
    if source.name == "rgb_evidence":
        rgb = source
        case = None
    elif (source / "kinect" / "rgb_evidence").is_dir():
        rgb = source / "kinect" / "rgb_evidence"
        case = source.parent if source.name.startswith("joint_") else None
    elif source.name.startswith("case_"):
        sessions = sorted(source.glob("joint_*/kinect/rgb_evidence"))
        if len(sessions) != 1:
            raise ValueError(f"Expected exactly one native recording, found {len(sessions)}")
        rgb, case = sessions[0], source
    else:
        raise ValueError("Expected a case, joint recording, or native rgb_evidence directory")
    manifest = _read_json(rgb / "manifest.json")
    summary = _read_json(rgb / "native_writer_summary.json")
    acceptance = _read_json(case / "kinecttrace_acceptance.json") if case and (case / "kinecttrace_acceptance.json").is_file() else None
    fields = ("queue_overflow_frames", "submit_failures", "failed_writes")
    issues = []
    if manifest.get("storage_codec") != "zstd-frame-v1":
        issues.append("UNSUPPORTED_STORAGE_CODEC")
    for label, data in (("manifest", manifest), ("writer_summary", summary)):
        if data.get("status") != "COMPLETE":
            issues.append(label.upper() + "_NOT_COMPLETE")
        for key in fields:
            value = data.get(key, 0)
            if type(value) is not int or value < 0:
                issues.append(label.upper() + "_INVALID_" + key.upper())
            elif value:
                issues.append(label.upper() + "_" + key.upper())
    if manifest.get("index_sha256") != summary.get("index_sha256"):
        issues.append("INDEX_PROVENANCE_MISMATCH")
    if manifest.get("frames") != summary.get("frames"):
        issues.append("FRAME_COUNT_MISMATCH")
    if acceptance:
        outcome = str(acceptance.get("status", "NOT_REPORTED"))
        # Do not infer success from an unknown schema or field.
        if outcome not in ("PASS", "ACCEPTED"):
            issues.append("ACCEPTANCE_NOT_CONFIRMED")
    else:
        outcome = "NOT_AVAILABLE"
        issues.append("ACCEPTANCE_NOT_AVAILABLE")
    print("KINECTTRACE | NATIVE RECORDING EXAMINATION")
    print(f"Source          : {source}")
    print(f"Storage codec   : {manifest.get('storage_codec', 'NOT_RECORDED')}")
    print(f"Manifest        : {manifest.get('status', 'NOT_RECORDED')}")
    print(f"Writer summary  : {summary.get('status', 'NOT_RECORDED')}")
    print(f"Archived frames : {manifest.get('frames', 'NOT_RECORDED')}")
    for key, title in (("queue_overflow_frames", "Queue overflows"),
                       ("submit_failures", "Submit failures"),
                       ("failed_writes", "Failed writes")):
        print(f"{title:<16}: {manifest.get(key, 'NOT_RECORDED')}")
    print(f"Acceptance      : {outcome}")
    print("Frame decoding  : NOT EXECUTED")
    print("USB/FrameTrace  : NOT EXECUTED (requires separately selected evidence)")
    print("Originals       : READ ONLY")
    print("Verdict         : " + ("FAIL_INCOMPLETE_EVIDENCE" if issues else "MANIFEST_GATE_PASS_NOT_FULL_ACCEPTANCE"))
    if issues:
        print("Integrity flags : " + ", ".join(dict.fromkeys(issues)))
    return 2 if issues else 0
