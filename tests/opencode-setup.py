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
from ailocal import clients, opencode, opencode_setup as setup, runtime

MODELS = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20, "supports_function_calling": True}}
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
        limits = provider["models"]["ailocal-primary"]["limit"]
        first = (done, opencode.installed_version(), command.readlink() == setup.binary(), data["model"], data["update"],
                 data["plugins"], provider["settings"], limits, KEY in text, key.read_text(), key.stat().st_mode & 0o777)
        removed = setup.remove()
        left = [str(p.relative_to(root)) for p in root.rglob("*opencode*") if ".bak." not in p.name and p.is_file()]
    want = (True, "2.6.1", True, "ailocal/ailocal-primary", "disable", [setup.HIDE_OLLAMA],
            {"baseURL": "http://127.0.0.1:4999/v1", "apiKey": f"{{file:{key}}}"},
            {"context": 120, "input": 100, "output": 20}, False, KEY, 0o600)
    suite.check(first == want and len(removed) == 4 and not left,
                "a new Mac gets the pinned release, the proxy and its limits with the key only in a private file, "
                "and removal leaves nothing", repr((first, removed, left)))


def existing(suite):
    mine = {"model": "lmstudio/x", "plugins": ["p"], "providers": {"mine": {"name": "m"}}, "share": "manual"}
    with machine() as (root, _, _said):
        path = setup.settings_path()
        path.parent.mkdir(parents=True)
        (real := root / "dotfiles.json").write_text(json.dumps(mine))
        path.symlink_to(real)
        untouched = (setup.setup(adopt=False), settings() == mine)
        adopted = setup.setup(adopt=True)
        merged, linked = settings(), (root / "config/opencode/opencode.json").is_symlink()
        # A later start refreshes the provider, never a default the user undid.
        real.write_text(json.dumps({**merged, "plugins": ["p"], "update": "notify"}))
        with patch.object(clients, "_master_key", return_value="sk-rotated"), \
                patch.object(runtime, "proxy_url", return_value="http://127.0.0.1:5000"):
            setup.refresh()
        later = settings()
        kept = (later["plugins"], later["update"], later["providers"]["ailocal"]["settings"]["baseURL"],
                setup.key_path().read_text())
        setup.remove()
        back = settings()
        real.write_text('{ // comment\n "model": "x" }')
        commented = (setup.setup(adopt=True), real.read_text().startswith("{ // comment"))
    suite.check(untouched == (False, True) and adopted and linked and merged["model"] == "lmstudio/x"
                and merged["providers"]["mine"] == {"name": "m"} and merged["plugins"] == ["p", setup.HIDE_OLLAMA]
                and kept == (["p"], "notify", "http://127.0.0.1:5000/v1", "sk-rotated")
                and back == {**mine, "update": "notify", "$schema": merged["$schema"]} and commented == (False, True),
                "existing settings change only on request, keep the user's choices and symlink, follow a rotated key "
                "and port, and are left alone when they hold comments", repr((untouched, merged, kept, back, commented)))


def foreign(suite):
    got = {}
    with machine() as (_, command, _said):
        command.write_text("#!/bin/sh\necho 1.19.6\n")
        command.chmod(0o755)
        got["other release"] = (setup.setup(adopt=True), command.is_symlink(), setup.settings_path().exists(),
                                str(command) in setup.remedy())
        setup.remove()
        got["kept on removal"] = command.is_file()
        setup.download()
        command.write_bytes(setup.binary().read_bytes())
        got["same release"] = (setup.setup(adopt=True), command.is_symlink())
    with machine(tamper=True) as (_, command, said):
        got["bad checksum"] = (setup.setup(adopt=True), command.exists(), setup.binary().exists(),
                               "checksum" in said.getvalue())
    want = {"other release": (False, False, False, True), "kept on removal": True, "same release": (True, True),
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
    for section in (fresh, existing, foreign, upgrade):
        section(suite)
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
