#!/usr/bin/env python3
"""Test advisory audit and release selection offline; writes nothing.

A fake fetcher stands in for OSV, the registries and GitHub.
"""
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import audit, update  # noqa: E402
from ailocal.checks import services  # noqa: E402
from ailocal import version_policy as vp  # noqa: E402

S = Suite("AUDIT")
check = S.check


def fetcher(osv=None, status=None, github=None, down=()):
    """Fake fetcher.

    Args:
        osv: package → vulns.
        status: URL fragment → HTTP status.
        github: repo → advisories.
        down: URL fragments that fail.
    """
    osv, status, github = osv or {}, status or {}, github or {}

    def fetch(url, body=None):
        if any(d in url for d in down):
            raise audit.Unavailable("simulated outage")
        if url == audit._OSV:
            return 200, {"vulns": osv.get(body["package"]["name"], [])}
        for repo, advisories in github.items():
            if f"/repos/{repo}/security-advisories" in url:
                return 200, advisories
        for frag, code in status.items():
            if frag in url:
                return code, None
        return (200, []) if "/security-advisories" in url else (200, {"info": {"yanked": False}})
    return fetch


LITELLM = audit.Pin("ghcr.io/berriai/litellm", "image", "1.106.2", "compose", github="BerriAI/litellm", pypi="litellm")
NET = audit.Pin("golang.org/x/net", "go", "0.60.0", "patch.toml")


def ghsa(rng):
    return {"ghsa_id": "GHSA-test", "cve_id": "CVE-2026-1", "summary": "s", "severity": "high",
            "vulnerabilities": [{"vulnerable_version_range": rng, "patched_versions": "1.107.1"}]}


def gh(*advisories, **kw):
    return audit.check(LITELLM, fetcher(github={"BerriAI/litellm": list(advisories)}, **kw))


S.section("advisory audit")
unread = {"OSV outage": audit.check(NET, fetcher(down=("osv.dev",))).result,
          "unparseable range": gh(ghsa("< 1.106.x-weird")).result,
          "listing truncated at 100": gh(*[ghsa("<1.0")] * 100).result,
          "no advisory source": audit.check(audit.Pin("example/unmapped", "image", "1.0.0", "compose"), fetcher()).result}
codes = {"clean": audit.exit_code(audit.report(fetch=fetcher(), pin_list=[LITELLM, NET])),
         "only unverified": audit.exit_code(audit.report(fetch=fetcher(down=("osv.dev",)), pin_list=[NET])),
         "yank beside an outage": audit.exit_code(audit.report(
             fetch=fetcher(status={"pypi.org": 404}, down=("osv.dev",)), pin_list=[LITELLM, NET]))}


def llama(rng, patched, build="b13683", status="ahead"):
    """Return the verdict on one advisory of llama.cpp for a build."""
    def fetch(url, body=None):
        return 200, {"status": status} if f"/compare/c78fb90...{build}" in url else [{"ghsa_id": "G", "vulnerabilities": [
            {"vulnerable_version_range": rng, "patched_versions": patched}]}]
    return audit.check(audit.Pin("llama-server", "release", build, "t", github="ggml-org/llama.cpp"), fetch).result


builds = [llama(*case) for case in (
    ("<= b8145", ">= b8146"), ("All versions before patch", ">= b9000"), ("<= 55d4206c8", ">= c78fb90"), ("<= b7991", ""),
    ("<= b8145", ">= b8146", "b8000"), ("<= b8145", ">= b14000"), ("<= 55d4206c8", ">= c78fb90", "b13683", "behind"),
    ("< 0.9.9", ""), ("<= b8145, <= b14000", ""), ("<= 2026.12.30", ">= c78fb90", "b13683", "diverged"))]
check(builds == [audit.CLEAN] * 4 + [audit.AFFECTED] * 3 + [audit.UNVERIFIED] * 3
      and set(unread.values()) == {audit.UNVERIFIED}
      and codes == {"clean": 0, "only unverified": 2, "yank beside an outage": 1},
      "an advisory answer that could not be read whole is UNVERIFIED, never CLEAN; exit status: "
      "clean 0, unverified 2, and an observed yank outranks a later outage; a numbered build is compared with an "
      "advisory's builds and its fix (#282)", (unread, codes, builds))
r = audit.check(LITELLM, fetcher(osv={"litellm": [{"id": "MAL-2026-2144", "summary": "stealer", "affected": []}]}))
hit = gh(ghsa(">= 1.100.0, < 1.107.1"))
check(r.result == audit.AFFECTED and r.advisories[0]["malicious"]
      and hit.result == audit.AFFECTED and hit.advisories[0]["fixed"] == ["1.107.1"]
      and {gh(ghsa(rng)).result for rng in (">= 1.104.0rc1, < 1.104.0rc2", "< 1.99.0")} == {audit.CLEAN}
      and [audit.in_range(v, ">= 1.113.0.dev1, < 1.113.0rc2")
           for v in ("1.113.0", "1.113.0rc1", "1.113.0.dev2", "1.112.9")] == [False, True, True, False],
      "a malicious record is AFFECTED and flagged; a publisher range is matched by PEP 440 order, "
      "`.devN` included: inside is AFFECTED with its fix, outside is CLEAN", (r, hit))

S.section("the running Ollama binary (#199)")


def varint(n):
    out = b""
    while n >= 0x80:
        out, n = out + bytes([n & 0x7F | 0x80]), n >> 7
    return out + bytes([n])


def go_binary(path, release, modinfo):
    """Write a file with a Go 1.18+ build info header at a 16-byte boundary."""
    info = b"\x30\x77\xaf\x0c" * 4 + modinfo.encode() + b"\xf9\x32\x43\x31" * 4
    path.write_bytes(b"\0" * 48 + b"\xff Go buildinf:\x08\x02" + b"\0" * 16
                     + varint(len(release)) + release.encode() + varint(len(info)) + info)
    return str(path)


with tempfile.TemporaryDirectory() as tmp:
    MODINFO = ("path\tgithub.com/ollama/ollama/cmd\nmod\tgithub.com/ollama/ollama\tv0.40.22\t\n"
               "dep\tgolang.org/x/net\tv0.63.0\th1:a=\ndep\texample.org/old\tv1.0.0\th1:b=\n"
               "=>\texample.org/fork\tv1.0.1\th1:c=\n" + "dep\tgolang.org/x/pad\tv0.1.0\th1:d=\n" * 20)
    binary = go_binary(Path(tmp) / "ollama", "go1.26.11", MODINFO)
    live = {"ollama": "0.40.22", "ollama_binary": binary, "images": {}}
    with mock.patch.object(services, "declared_images", lambda: []), \
            mock.patch("ailocal.policy.uses_ollama", return_value=True):
        linked = [p for p in audit.pins(lambda: live) if p.declared_in.endswith(" (linked)")]
        missing = [p for p in audit.pins(lambda: {**live, "ollama_binary": str(Path(tmp) / "absent")})
                   if "linked" in p.declared_in]
    net = {"golang.org/x/net": [{"id": "GO-2026-7051", "summary": "idna", "affected": []}]}
    found = audit.check(linked[1], fetcher(osv=net, status={"proxy.golang.org": 404}))
got = ([(p.name, p.version) for p in linked[:4]], found.result, found.sources,
       [(p.version, audit.check(p, fetcher()).result) for p in missing])
check(got == ([("stdlib", "1.26.11"), ("golang.org/x/net", "0.63.0"), ("example.org/fork", "1.0.1"),
               ("golang.org/x/pad", "0.1.0")], audit.AFFECTED, ["osv.dev (Go)"],
              [("", audit.UNVERIFIED)]),
      "the daemon's binary is audited module by module, a replacement in place of its "
      "original, never through the proxy's publication record; an unreadable binary is "
      "UNVERIFIED", got)

S.section("image interpreters (#125)")
LITELLM_IMAGE = "ghcr.io/berriai/litellm"
IMAGES = [f"{LITELLM_IMAGE}:v1.106.5@sha256:aa", "searxng/searxng:2026.10.17@sha256:bb"]
ran: list[list[str]] = []


def docker(cmd, timeout=0, env=None):
    """Answer like Docker: containers run 3.13.17; only `pulled` is local."""
    ran.append(cmd)
    ok = cmd[1] == "exec" or "pulled" in cmd
    return subprocess.CompletedProcess(cmd, 0 if ok else 1, "Python 3.13.17\n" if ok else "", "")


with mock.patch.multiple(services, _run=docker, declared_images=lambda: IMAGES,
                         http_json=mock.Mock(side_effect=services.Unreachable),
                         _running_digest=lambda repo: ("ailocal-litellm", "sha256:aa")
                         if repo == LITELLM_IMAGE else ("", "")):
    doc = audit.report(fetch=fetcher(), pin_list=[], live=audit.running())
    notes = (update.interpreter_notes(LITELLM_IMAGE, "", "unpulled")
             + update.interpreter_notes(LITELLM_IMAGE, "", "pulled"))
got = [(i["container"], i["version"], i["notes"]) for i in doc["interpreters"]]
check(doc["schema_version"] == 4
      and got == [("ailocal-litellm", "3.13.17", []), ("", "", ["not running"])]
      and "not pulled" in notes[0] and notes[1] == "candidate ships CPython 3.13.17"
      and not any(c[1] == "run" and "unpulled" in c for c in ran)
      and any(c[1] == "run" and c[2:6] == ["--rm", "--pull", "never", "--network"] for c in ran),
      "the record names each running image's CPython; an update candidate's is read only "
      "from an image already pulled, never by pulling it", (got, notes, ran))

S.section("release selection")
NOW = datetime(2026, 11, 7, 12, tzinfo=timezone.utc)
iso = lambda days: (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
REL = vp.from_github([{"tag_name": "v0.40.17", "published_at": iso(1), "prerelease": False},
                      {"tag_name": "v0.40.16", "published_at": iso(6.9), "prerelease": False},
                      {"tag_name": "v0.40.16-rc1", "published_at": iso(9), "prerelease": True},
                      {"tag_name": "v0.40.15", "published_at": iso(7), "prerelease": False},
                      {"tag_name": "v0.40.14", "published_at": iso(20), "prerelease": False}])


def admitted(patched):
    """Return the candidate when an open-ended advisory names fix `patched`."""
    advisory = ghsa(">= 1.86.0")
    advisory["vulnerabilities"][0]["patched_versions"] = patched
    with mock.patch.object(audit, "check", return_value=gh(advisory)):
        fixed, _ = update.advisory_fixes(LITELLM)
    releases = vp.from_github([{"tag_name": "v1.108.0", "published_at": iso(2)},
                               {"tag_name": "v1.106.9", "published_at": iso(8)}])
    return vp.candidate(releases, fixed, NOW)[0]


got = vp.candidate(REL, now=NOW)[0], admitted("1.86.3"), admitted("1.107.1")
check(got == ("0.40.15", "1.106.9", "1.108.0"),
      "a release under seven full days old is proposed only for an advisory fix the "
      "declared version lacks (#106, #222)", got)

sys.exit(S.report())
