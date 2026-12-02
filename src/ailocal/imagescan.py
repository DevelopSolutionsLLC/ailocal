"""Scan the layers of each running service image with trivy.

trivy reads an image's package inventory, not call paths: a finding proves a
package version is present, never that the defect is reachable. A HIGH or
CRITICAL finding with a fixed package is raised and makes the image's layer
result `affected`; the rest are counted in a note (docs/decisions.md 020).
A missing scanner, a failed scan or an unreadable report is `unverified`.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .audit import Result

#: `kind` of a layer result, apart from the `image` pin of the same repository.
KIND = "image-layers"
#: Severities raised when a fixed package exists; trivy's own spelling.
RAISED = ("CRITICAL", "HIGH")
#: Covers a cold vulnerability-database download; a warm scan takes seconds.
SCAN_TIMEOUT = 600
INSTALL = "brew install trivy"

Run = Callable[..., tuple[int, str, str]]


class ScanError(RuntimeError):
    """An image that could not be scanned; becomes UNVERIFIED, never CLEAN."""


def _exec(cmd: list[str], timeout: int = SCAN_TIMEOUT) -> tuple[int, str, str]:
    """Return (exit code, stdout, stderr): 124 on timeout, 127 if not run."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    except OSError as exc:
        return 127, "", str(exc)
    return p.returncode, p.stdout or "", p.stderr or ""


def parse(text: str) -> dict:
    """Return the raised advisories and the counts of what was not raised.

    Raises:
        ScanError: The text is not a trivy image report, or it names no
            package inventory, which says nothing about the layers.
    """
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise ScanError(f"trivy printed no JSON report ({type(exc).__name__})") from exc
    if not isinstance(doc, dict) or doc.get("SchemaVersion") != 2:
        raise ScanError("trivy's report is not schema 2; this trivy is not supported")
    targets = doc.get("Results")
    if not isinstance(targets, list) or not targets:
        raise ScanError("trivy found no package inventory in the image")
    raised: dict[str, dict] = {}
    unfixed = 0
    lower: dict[str, int] = {}
    for target in targets:
        for v in target.get("Vulnerabilities") or []:
            severity = str(v.get("Severity") or "UNKNOWN").upper()
            fixed = str(v.get("FixedVersion") or "")
            if severity not in RAISED:
                lower[severity.lower()] = lower.get(severity.lower(), 0) + 1
                continue
            if not fixed:
                unfixed += 1
                continue
            name, installed = str(v.get("PkgName") or ""), str(v.get("InstalledVersion") or "")
            adv = raised.setdefault(str(v.get("VulnerabilityID") or ""), {
                "id": str(v.get("VulnerabilityID") or ""), "aliases": [],
                "summary": f"{name} {installed}: {v.get('Title') or 'no title'}",
                "fixed": [], "severity": severity.lower(),
                "modified": str(v.get("LastModifiedDate") or ""), "malicious": False,
                "packages": []})
            package = {"name": name, "installed": installed, "fixed": fixed,
                       "type": str(target.get("Type") or "")}
            if package not in adv["packages"]:
                adv["packages"].append(package)
                adv["fixed"] = sorted({*adv["fixed"], f"{name} {fixed}"})
    order = {s.lower(): i for i, s in enumerate(RAISED)}
    return {"advisories": sorted(raised.values(), key=lambda a: (order[a["severity"]], a["id"])),
            "unfixed": unfixed, "lower": lower}


def scan(image_id: str, exe: str, run: Run = _exec) -> dict:
    """Scan one local image by ID; ScanError when trivy does not answer."""
    rc, out, err = run([exe, "image", "--image-src", "docker", "--scanners", "vuln",
                        "--format", "json", "--quiet", image_id])
    if rc != 0:
        tail = (err or out).strip().splitlines()[-1:] or ["no output"]
        raise ScanError(f"trivy exited {rc}: {tail[0][:200]}")
    return parse(out)


def scanner(exe: str, run: Run = _exec) -> str:
    """Return `trivy <version> (vulnerability database updated <time>)`."""
    rc, out, _ = run([exe, "version", "--format", "json"], 30)
    try:
        doc = json.loads(out) if rc == 0 else {}
    except ValueError:
        doc = {}
    updated = (doc.get("VulnerabilityDB") or {}).get("UpdatedAt") or "at an unread time"
    return f"trivy {doc.get('Version') or 'of an unread version'} (vulnerability database updated {updated})"


def results(live: dict, run: Run = _exec,
            which: Callable[[str], str | None] = shutil.which) -> list[Result]:
    """Return one layer result per running declared image, scanned in turn.

    An image with no running container has no result: nothing of it runs here.
    """
    from . import audit
    from .checks import services
    from .update import _split
    exe = which("trivy")
    label = ""
    out = []
    for ref in services.declared_images():
        repo, tag, digest = _split(ref)
        name, got = live.get("images", {}).get(repo, ("", ""))
        if not name:
            continue
        image_id = live.get("image_ids", {}).get(repo, "")
        r = audit.Result(repo, KIND, f"{name} {image_id[:19]}".strip(),
                         audit._tag_version(tag) if got == digest else "",
                         f"{name} image layers", queried_at=audit._now())
        if got != digest:
            r.notes.append("the running image is not the declared digest; scanned as it runs")
        out.append(r)
        if not image_id:
            r.result = audit.UNVERIFIED
            r.notes.append(f"not scanned: `docker inspect {name}` named no image ID")
            continue
        if not exe:
            r.result = audit.UNVERIFIED
            r.notes.append(f"not scanned: trivy is not installed; `{INSTALL}`")
            continue
        try:
            s = scan(image_id, exe, run)
        except ScanError as exc:
            r.result = audit.UNVERIFIED
            r.notes.append(f"not scanned: {exc}")
            continue
        label = label or scanner(exe, run)
        r.sources.append(label)
        r.advisories = s["advisories"]
        r.result = audit.AFFECTED if r.advisories else audit.CLEAN
        quiet = [f"{s['unfixed']} high or critical without a fixed package"] if s["unfixed"] else []
        quiet += [f"{n} {severity}" for severity, n in sorted(s["lower"].items())]
        r.notes.append(f"{len(r.advisories)} raised (high or critical, fixed package published); "
                       f"not raised: {', '.join(quiet) or 'none'}")
    return out
