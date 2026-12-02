#!/usr/bin/env python3
"""Test the image-layer scan offline: a fake trivy, no Docker, no network."""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import audit, imagescan  # noqa: E402
from ailocal.checks import FAIL, PASS  # noqa: E402
from ailocal.checks import services  # noqa: E402

S = Suite("IMAGE-LAYER SCAN")
check = S.check

LITELLM, SEARXNG, TLS = "ghcr.io/berriai/litellm", "searxng/searxng", "ghostunnel/ghostunnel"
IMAGES = [f"{LITELLM}:v1.111.0@sha256:aa", f"{SEARXNG}:2026.10.17@sha256:bb", f"{TLS}:v1.11.5@sha256:cc"]
#: LiteLLM and SearXNG run; the TLS sidecar is declared and not running.
LIVE = {"images": {LITELLM: ("ailocal-litellm", "sha256:aa"), SEARXNG: ("ailocal-searxng", "sha256:bb"),
                   TLS: ("", "")},
        "image_ids": {LITELLM: "sha256:1111", SEARXNG: "sha256:2222"}}


def vuln(vid, severity, package, fixed="", modified="2026-11-24T12:17:15Z"):
    return {"VulnerabilityID": vid, "Severity": severity, "PkgName": package, "InstalledVersion": "1.0",
            "FixedVersion": fixed, "Title": f"{package} defect", "LastModifiedDate": modified}


def trivy_report(*vulns, schema=2):
    return json.dumps({"SchemaVersion": schema, "ArtifactType": "container_image", "Results": [
        {"Target": "image (wolfi)", "Class": "os-pkgs", "Type": "wolfi", "Vulnerabilities": list(vulns)},
        {"Target": "Python", "Class": "lang-pkgs", "Type": "python-pkg"}]})


def trivy(by_image):
    """Fake `run`: image ID → (exit code, stdout, stderr); records each scan."""
    scanned = []

    def run(cmd, timeout=0):
        if cmd[1] == "version":
            return 0, json.dumps({"Version": "0.76.2", "VulnerabilityDB": {"UpdatedAt": "2026-12-02T12:55:38Z"}}), ""
        scanned.append(cmd)
        return by_image[cmd[-1]]
    run.scanned = scanned
    return run


def scan(run, which=lambda _name: "/opt/homebrew/bin/trivy", live=None):
    """Return the audit document for LIVE, its layers scanned by fake `run`."""
    with mock.patch.object(services, "declared_images", lambda: IMAGES):
        return audit.report(fetch=lambda *_a: (200, []), pin_list=[], live=LIVE if live is None else live,
                            layers=lambda state: imagescan.results(state, run=run, which=which))


S.section("findings")
FOUND = trivy_report(vuln("CVE-2026-2", "HIGH", "openssl", "4.0.4-r0"), vuln("CVE-2026-2", "HIGH", "libssl", "4.0.4-r0"),
                     vuln("CVE-2026-1", "CRITICAL", "certifi", "2026.10.18"), vuln("CVE-2026-3", "HIGH", "zlib"),
                     vuln("CVE-2026-4", "MEDIUM", "busybox", "1.38"), vuln("CVE-2026-5", "LOW", "tar"))
QUIET = trivy_report(vuln("CVE-2026-3", "CRITICAL", "zlib"), vuln("CVE-2026-4", "MEDIUM", "busybox", "1.38"))
run = trivy({"sha256:1111": (0, FOUND, ""), "sha256:2222": (0, QUIET, "")})
doc = scan(run)
got = {r["name"]: (r["kind"], r["result"], r["version"], [(a["id"], a["severity"], a["fixed"]) for a in r["advisories"]])
       for r in doc["results"]}
want = {LITELLM: ("image-layers", audit.AFFECTED, "1.111.0",
                  [("CVE-2026-1", "critical", ["certifi 2026.10.18"]),
                   ("CVE-2026-2", "high", ["libssl 4.0.4-r0", "openssl 4.0.4-r0"])]),
        SEARXNG: ("image-layers", audit.CLEAN, "2026.10.17", [])}
notes = " ".join(n for r in doc["results"] for n in r["notes"])
argv = [c[1:] for c in run.scanned]
check(got == want and doc["status"] == audit.AFFECTED and audit.exit_code(doc) == 1 and doc["schema_version"] == 4
      and "1 high or critical without a fixed package, 1 low, 1 medium" in notes
      and argv == [["image", "--image-src", "docker", "--scanners", "vuln", "--format", "json", "--quiet", i]
                   for i in ("sha256:1111", "sha256:2222")]
      and all("trivy 0.76.2 (vulnerability database updated 2026-12-02T12:55:38Z)" in r["sources"]
              for r in doc["results"]),
      "each running image ID is scanned once, in turn; a high or critical finding with a fixed package makes "
      "the image's layers AFFECTED, one advisory per ID naming every package; the rest are counted, and an "
      "image that is not running has no result", (got, notes, argv))

S.section("never clean without a scan that answered")
OK = (0, trivy_report(), "")
cases = {"trivy is not installed": scan(trivy({}), which=lambda _name: None),
         "trivy exits non-zero": scan(trivy({"sha256:1111": (1, "", "FATAL\tdatabase download failed"), "sha256:2222": OK})),
         "the scan times out": scan(trivy({"sha256:1111": (124, "", "timed out after 600s"), "sha256:2222": OK})),
         "the output is not JSON": scan(trivy({"sha256:1111": (0, "2026-12-02 INFO scanning", ""), "sha256:2222": OK})),
         "the report is another schema": scan(trivy({"sha256:1111": (0, trivy_report(schema=3), ""), "sha256:2222": OK})),
         "the report names no package inventory": scan(trivy({
             "sha256:1111": (0, json.dumps({"SchemaVersion": 2, "Results": []}), ""), "sha256:2222": OK})),
         "docker names no image ID": scan(trivy({"sha256:2222": OK}), live={**LIVE, "image_ids": {SEARXNG: "sha256:2222"}})}
verdicts = {label: (next(r["result"] for r in d["results"] if r["name"] == LITELLM), d["status"], audit.exit_code(d))
            for label, d in cases.items()}
check(set(verdicts.values()) == {(audit.UNVERIFIED, audit.UNVERIFIED, 2)}
      and "brew install trivy" in " ".join(cases["trivy is not installed"]["results"][0]["notes"]),
      "a missing trivy, a failed or timed-out scan, an unreadable report and an unidentified image are each "
      "UNVERIFIED, never CLEAN, and the audit exits 2", verdicts)

S.section("`ailocal check`")
with mock.patch.object(services.shutil, "which", lambda _name: None):
    missing = services.check_image_scanner()
with mock.patch.object(services.shutil, "which", lambda _name: "/opt/homebrew/bin/trivy"):
    present = services.check_image_scanner()
check((missing.status, missing.remediation, present.status) == (FAIL, "brew install trivy", PASS),
      "`ailocal check` fails without trivy and names the install command", (missing, present))

sys.exit(S.report())
