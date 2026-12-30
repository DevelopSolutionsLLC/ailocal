#!/usr/bin/env python3
"""Exercise the OpenCode install and settings against a stub release."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import Suite
from ailocal import clients, opencode, opencode_setup as setup, policy, remote, runtime

MODELS = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20, "supports_function_calling": True,
                              "label": "Qwen 4 35B"}}
KEY = "sk-fixture"


@contextlib.contextmanager
def machine(version="2.6.1", tamper=False):
    """Yield a home whose download is a stub reporting `version`."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        (bin_ := root / "bin").mkdir()
        (bin_ / "ailocal").write_text("#!/bin/sh\n")
        (bin_ / "ailocal").chmod(0o755)
        archive = root / "release.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("opencode", f"#!/bin/sh\necho {version}\n")
        digest = "0" * 64 if tamper else hashlib.sha256(archive.read_bytes()).hexdigest()
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": os.environ["HOME"], "XDG_CONFIG_HOME": str(root / "config"),
               "AILOCAL_RUNTIMES": str(root / "data" / "runtimes"), "AILOCAL_STATE": str(root / "state")}
        (root / "state").mkdir()
        with patch.dict(os.environ, env, clear=True), patch.object(opencode, "VERSION", version), \
                patch.object(opencode, "ARCHIVE_URL", archive.as_uri()), \
                patch.object(opencode, "ARCHIVE_SHA256", digest), \
                patch.object(opencode, "local_models", return_value=MODELS), \
                patch.object(runtime, "proxy_url", return_value="http://127.0.0.1:4999"), \
                patch.object(clients, "_master_key", return_value=KEY), \
                patch.object(setup, "host", return_value="here"), patch.object(runtime, "env_value", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            yield root, bin_ / "opencode", said


def settings():
    return json.loads(setup.settings_path().read_text())


def fresh(suite):
    with machine() as (root, command, _):
        done = setup.setup(adopt=False)
        data, text = settings(), setup.settings_path().read_text()
        provider = data["providers"]["ailocal"]
        key = setup.key_path()
        primary = provider["models"]["ailocal-primary"]
        defaults = {k: v for k, v in data.items() if k != "providers"} == setup.DEFAULTS
        first = (done, opencode.installed_version(), command.readlink() == setup.binary(), defaults,
                 provider["settings"], provider["name"], primary, KEY in text, key.read_text(), key.stat().st_mode & 0o777)
        removed = setup.remove()
        left = [str(p.relative_to(root)) for p in root.rglob("*opencode*") if ".bak." not in p.name and p.is_file()]
    want = (True, "2.6.1", True, True,
            {"baseURL": "http://127.0.0.1:4999/v1", "apiKey": f"{{file:{key}}}"},
            "ailocal · here (this Mac)",
            {"limit": {"context": 120, "input": 100, "output": 20}, "capabilities": {"tools": True},
             "name": "ailocal-primary · Qwen 4 35B", "releaseDate": "2099-12-31"}, False, KEY, 0o600)
    suite.check(first == want and len(removed) == 4 and not left,
                "a new Mac gets the pinned release, the proxy, its real model's name and limits, no keyless online "
                "provider and a primary that OpenCode falls back to, with the key "
                "only in a private file, and removal leaves nothing", repr((first, removed, left)))


def reinstalled():
    """Return whether removal and a new install give the same settings."""
    same = []
    for change in ({"permissions": [{"action": "shell", "resource": "*", "effect": "ask"}]},
                   {"model": "ailocal/ailocal-cyber"}, {"policies": []}, {}):
        with machine() as (root, _, _said):
            setup.setup(adopt=False)
            path = setup.settings_path()
            before = settings() | change
            path.write_text(json.dumps(before))
            if not change:
                path.rename(root / "dotfiles.json")
                path.symlink_to(root / "dotfiles.json")
            setup.removed_path().write_text('{"model": "old"}')
            setup.remove(dry=True)
            dry = "old" not in setup.removed_path().read_text()
            setup.remove()
            blocked = path.exists() and "policies" in settings()
            same.append((dry, blocked, setup.setup(adopt=True), settings() == before, setup.removed_path().exists()))
            setup.remove()
            setup.removed_path().write_text("no json")
            same[-1] += (setup.setup(adopt=True),)
    # An empty list is the user's own choice, so removal leaves it in place.
    want = [(False, chosen, True, True, False, True) for chosen in (False, False, True, False)]
    return same == want, same


def existing(suite):
    mine = {"model": "ollama/x", "plugins": ["p"], "providers": {"mine": {"name": "m"}}}
    with machine() as (root, _, _said):
        path = setup.settings_path()
        path.parent.mkdir(parents=True)
        (jsonc := path.with_suffix(".jsonc")).write_text('{ // mine\n "model": "ollama/x" }')
        beside = (setup.setup(adopt=False), path.exists())
        jsonc.unlink()
        (real := root / "dotfiles.json").write_text(json.dumps(mine))
        real.chmod(0o600)
        path.symlink_to(real)
        untouched = (setup.setup(adopt=False), settings() == mine)
        adopted, merged = setup.setup(adopt=True), settings()
        ours = merged["providers"].pop("ailocal")
        setup.remove()
        back = (settings() == mine, path.is_symlink())
        private = {p.stat().st_mode & 0o777 for p in path.parent.glob("*.bak.*")} == {0o600}
        real.write_text('{ // comment\n "model": "x" }')
        commented = (setup.setup(adopt=True), real.read_text().startswith("{ // comment"))
    again = reinstalled()
    suite.check(beside == untouched[:1] + (False,) and untouched == (False, True) and adopted and merged == mine
                and ours["name"].startswith("ailocal") and back == (True, True) and commented == (False, True) and private
                and again[0],
                "existing settings, in either file, gain only the provider and only on request; removal restores them; "
                "a new install then puts back what removal took out, the rule against online models included; "
                "a backup is as private as its original; "
                "a file with comments is left alone", repr((beside, untouched, adopted, merged, back, commented, private, again)))


def others():
    """Return what the providers of other gateways become, step by step."""
    got = {}
    typed = {"name": "m3", "settings": {"baseURL": "https://m3.lan:4443/v1"}, "models": {}}
    with machine() as (_, _, said), patch.object(runtime, "env_value") as peers, \
            patch.object(remote, "discover_peer", return_value=MODELS) as gateway:
        peers.return_value = "https://here.lan:4443 https://m3.lan:4443,https://m2.lan:4443"
        setup.setup(adopt=False)
        found = settings()["providers"]
        key = {"apiKey": found["ailocal"]["settings"]["apiKey"]}
        got["added"] = {name: entry["name"] for name, entry in found.items()}
        got["entry"] = (found["m3"]["settings"] == typed["settings"] | key,
                        found["m3"]["models"]["ailocal-primary"]["name"], "releaseDate" in str(found["m3"]))
        gateway.side_effect = ValueError("gateway connection failed")
        setup.refresh()
        got["offline"] = (settings()["providers"] == found, "m3 were not updated" in said.getvalue())
        peers.return_value = "https://user:hidden@m4.lan"
        setup.refresh()
        got["invalid"] = "an entry in AILOCAL_PEERS were" in said.getvalue() and "hidden" not in said.getvalue()
        peers.return_value = ""
        for name, entry in (("own", typed), ("shared", typed | {"settings": typed["settings"] | key})):
            data = settings()
            data["providers"]["m3"] = entry
            setup.settings_path().write_text(json.dumps(data))
            setup.refresh()
            got[name] = settings()["providers"].get("m3") == entry and "m2" not in settings()["providers"]
        peers.return_value, gateway.side_effect = "https://m3.lan:4443", None
        setup.refresh()
        got["adopted"] = settings()["providers"]["m3"] == found["m3"]
        setup.settings_path().write_text(json.dumps(settings() | {"model": "m3/ailocal-primary", "mine": 1}))
        setup.remove()
        got["removed"] = settings()
    return got == {"added": {"m3": "ailocal · m3", "m2": "ailocal · m2", "ailocal": "ailocal · here (this Mac)"},
                   "entry": (True, "ailocal-primary · Qwen 4 35B", False), "offline": (True, True), "invalid": True, "own": True, "shared": True,
                   "adopted": True, "removed": {"mine": 1}}, got


def running(suite):
    got = {}
    with machine() as (root, _, said):
        setup.setup(adopt=False)
        path = setup.settings_path()
        os.utime(path, (1, 1))
        setup.refresh()
        got["unchanged"] = path.stat().st_mtime == 1
        with patch.object(clients, "_master_key", return_value="sk-rotated"):
            setup.refresh()
        got["key only"] = (path.stat().st_mtime > 1, setup.key_path().read_text())
        with patch.object(runtime, "proxy_url", return_value="http://127.0.0.1:5000"):
            path.parent.chmod(0o500)
            setup.refresh()
            path.parent.chmod(0o700)
            got["read-only"] = "were not updated" in said.getvalue()
            with patch.object(opencode, "local_models", side_effect=policy.ProfileError("CODE", "bad")):
                setup.refresh()
            setup.refresh()
        got["port"] = settings()["providers"]["ailocal"]["settings"]["baseURL"]
        path.write_text("// note\n" + path.read_text())
        setup.refresh()
        got["commented"] = ("no longer plain JSON" in said.getvalue(), any("KEPT" in line for line in setup.remove()))
    want = {"unchanged": True, "key only": (True, "sk-rotated"), "read-only": True, "port": "http://127.0.0.1:5000/v1",
            "commented": (True, True)}
    peers = others()
    suite.check(got == want and peers[0], "a start passes a new key or port to a running OpenCode, and warns instead of "
                "failing on a read-only directory, a bad profile or a commented file; it lists the gateways in "
                "AILOCAL_PEERS, keeps one that is offline, and leaves a provider typed by hand alone", repr((got, peers[1])))


def foreign(suite):
    got = {}
    with machine() as (_, command, _said):
        command.write_text("#!/bin/sh\necho 1.19.6\n")
        command.chmod(0o755)
        got["other release"] = (setup.setup(adopt=True), command.is_symlink(), setup.settings_path().exists(),
                                str(command) in setup.remedy())
        setup.remove()
        got["kept on removal"] = command.is_file()
        # An interrupted install can leave the version's directory empty-handed.
        setup.binary().parent.mkdir(parents=True)
        (setup.binary().parent / "partial").touch()
        setup.download()
        command.write_bytes(setup.binary().read_bytes())
        with patch.object(setup, "link", return_value=command), \
                patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            got["same release, not on PATH"] = (setup.setup(adopt=True), command.is_symlink())
    with machine(tamper=True) as (_, command, said):
        got["bad checksum"] = (setup.setup(adopt=True), command.exists(), setup.binary().exists(),
                               "checksum" in said.getvalue())
    want = {"other release": (False, False, False, True), "kept on removal": True, "same release, not on PATH": (True, True),
            "bad checksum": (False, False, False, True)}
    suite.check(got == want, "an OpenCode ailocal did not install is kept and named, a copy of the same release becomes "
                "the link, and a wrong checksum installs nothing", repr(got))


def upgrade(suite):
    with machine("2.6.1") as (root, command, said):
        setup.refresh()
        absent = command.exists()
        setup.setup(adopt=False)
        newer = root / "newer.zip"
        with zipfile.ZipFile(newer, "w") as bundle:
            bundle.writestr("opencode", "#!/bin/sh\necho 2.6.7\n")
        with patch.object(opencode, "VERSION", "2.6.7"):
            with patch.object(opencode, "ARCHIVE_URL", (root / "offline.zip").as_uri()):
                setup.refresh()
                offline = opencode.installed_version()
            with patch.object(opencode, "ARCHIVE_URL", newer.as_uri()), \
                    patch.object(opencode, "ARCHIVE_SHA256", hashlib.sha256(newer.read_bytes()).hexdigest()):
                setup.refresh()
            after = (opencode.installed_version(), sorted(p.name for p in setup.binary().parent.parent.iterdir()))
    suite.check((absent, offline, after) == (False, "2.6.1", ("2.6.7", ["2.6.7"])),
                "a start after an ailocal upgrade moves its OpenCode to the new release, keeps the old one offline, "
                "and installs none where there was none", repr((absent, offline, after)))


def main():
    suite = Suite("OPENCODE INSTALL AND SETTINGS")
    for section in (fresh, existing, running, foreign, upgrade):
        section(suite)
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
