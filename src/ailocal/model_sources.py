"""Provision reviewed model assets, for Ollama or for ailocal's own store.

`store` keeps the pinned files of a role that another engine serves. The rest
goes through Ollama's native import interfaces: GGUF recipes use Ollama's
pull/create with a pinned weight hash; draft heads and projectors are pinned the
same way. A pinned snapshot is either GGUF files,
imported as they are, or original weights that `ollama create` quantizes; no
other recipe rewrites weights.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from . import policy
from .primitives import Unreachable
from .primitives import fetch as http_fetch


def loaded() -> set[str]:
    """Return the names of the models Ollama holds in memory now."""
    try:
        _, raw = http_fetch(f"{policy.ollama_url().rstrip('/')}/api/ps")
        return {entry["name"] for entry in json.loads(raw)["models"]}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def verify_load(model: str) -> bool:
    """Exercise the native loader without generating tokens or testing quality.

    A listed checkpoint may still have a tensor layout the runner rejects.
    Small context, short residency: install must not pin every model.
    """
    try:
        _, raw = http_fetch(f"{policy.ollama_url().rstrip('/')}/api/chat",
                       payload={"model": model, "messages": [], "stream": False,
                                "options": {"num_ctx": 2048}, "keep_alive": "1s"}, timeout=120)
        result = json.loads(raw[:65536])
        if not isinstance(result, dict) or result.get("done") is not True \
                or result.get("done_reason") != "load" or result.get("error"):
            raise ValueError("no completed model load")
        return True
    except (OSError, ValueError) as error:
        # Report the failure type; upstream bodies may hold paths or secrets.
        print(f"  {model}: Ollama load check failed ({type(error).__name__}). "
              "Inspect the Ollama logs and confirm runtime/model-format compatibility; "
              "no alternate model was selected.", flush=True)
        return False


def _valid(path: Path, entry: dict) -> bool:
    if not path.is_file() or path.stat().st_size != entry["size"]:
        return False
    lfs = entry.get("lfs")
    digest = hashlib.sha256() if lfs else hashlib.sha1()
    if not lfs:
        digest.update(f'blob {entry["size"]}\0'.encode())
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest() == (lfs["sha256"] if lfs else entry["blobId"])


def _local_copy(revision: str, name: str, entry: dict) -> Path | None:
    """Return the file in either store that claims to be this one, or None."""
    blob = policy.ollama_model_store() / "blobs" / ("sha256-" + (entry.get("lfs") or {}).get("sha256", "none"))
    for path in (policy.weights_root() / revision / name, blob):
        with contextlib.suppress(OSError):
            if path.stat().st_size == entry["size"]:
                return path
    return None


def fetch(source: dict, *, timeout: int = 4 * 3600, imported: bool = True) -> Path:
    """Cache a commit-pinned snapshot with size and Git/LFS digest checks.

    A file that this Mac has already is linked, not fetched. `imported` keeps
    room for the second copy that an import writes.
    """
    repo, revision = source["repository"], source["revision"]
    root = policy.state_root() / "model-sources" / revision
    root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("model download budget exhausted")
        return min(60, seconds)

    _, raw = http_fetch(f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true",
                   timeout=remaining())
    metadata = json.loads(raw)
    if metadata["sha"] != revision:
        raise ValueError("model source revision mismatch")
    top = {entry["rfilename"] for entry in metadata["siblings"]}
    folder = source.get("tokenizer", "") + "/"
    chosen = source.get("files")
    if chosen and not set(chosen) <= top:
        raise ValueError("model source lacks a file that the profile names")
    wanted = []
    for entry in metadata["siblings"]:
        remote = name = entry["rfilename"]
        if chosen:
            if remote in chosen:
                wanted.append((remote, Path(remote).name, entry))
            continue
        # A publisher may keep the tokenizer Ollama reads in a subfolder.
        if folder != "/" and remote.startswith(folder) and remote[len(folder):] not in top:
            name = remote[len(folder):]
        if Path(name).name == name and (
                name.endswith((".json", ".safetensors", ".jinja", ".txt")) or name == "LICENSE"):
            wanted.append((remote, name, entry))
    total = sum(entry["size"] for _, _, entry in wanted)
    for _, name, entry in wanted:
        if not (root / name).exists() and (copy := _local_copy(revision, name, entry)):
            with contextlib.suppress(OSError):      # On another volume it is downloaded.
                os.link(copy, root / name)
    held = sum(entry["size"] for _, name, entry in wanted
               if (root / name).is_file() and (root / name).stat().st_size == entry["size"])
    # The originals stay until the import ends; mxfp8 is about half their size.
    need = total - held + (0 if not imported else total * 6 // 10 if "quantize" in source else total)
    free = shutil.disk_usage(root).free
    if free < need:
        print(f"  {repo} needs {need / 1e9:.0f} GB free; {free / 1e9:.0f} GB is free", flush=True)
        raise OSError("not enough disk space for the model")
    weights = False
    for remote, name, entry in wanted:
        weights |= name.endswith((".safetensors", ".gguf"))
        path = root / name
        if _valid(path, entry):
            continue
        print(f"  Fetching {name} ({entry['size'] / 1e6:.1f} MB)", flush=True)
        temporary = path.with_name(name + ".partial")
        written, reported = 0, time.monotonic()
        try:
            with urllib.request.urlopen(
                    f"https://huggingface.co/{repo}/resolve/{revision}/{remote}",
                    timeout=remaining()) as response, temporary.open("wb") as stream:
                while chunk := response.read(4 * 1024 * 1024):
                    remaining()
                    stream.write(chunk)
                    written += len(chunk)
                    if time.monotonic() - reported >= 10:
                        print(f"    {written / 1e6:.0f}/{entry['size'] / 1e6:.0f} MB", flush=True)
                        reported = time.monotonic()
            if not _valid(temporary, entry):
                raise ValueError("model asset integrity mismatch")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    if not weights or not chosen and not (root / "config.json").is_file():
        raise ValueError("model source lacks weights or config")
    return root


def _stored_paths(source: dict) -> list[Path]:
    folder = policy.weights_root() / source["revision"]
    return [folder / Path(name).name for name in source["files"]]


def stored(source: dict) -> list[Path] | None:
    """Return the source's files in ailocal's store, or None when one lacks."""
    paths = _stored_paths(source)
    return paths if all(path.is_file() for path in paths) else None


def store(source: dict) -> None:
    """Put the source's checked files in ailocal's store."""
    if stored(source):
        return
    fetched = fetch(source, imported=False)
    for path in _stored_paths(source):
        path.parent.mkdir(parents=True, exist_ok=True)
        # A move to another volume copies; only a whole file gets the name.
        shutil.move(fetched / path.name, path.with_name(path.name + ".partial"))
        path.with_name(path.name + ".partial").replace(path)
    shutil.rmtree(fetched)


def unused(kept: list[dict]) -> list[Path]:
    """Return the stored revisions that no source in `kept` names."""
    names, root = {source["revision"] for source in kept}, policy.weights_root()
    return sorted(folder for folder in root.iterdir() if folder.is_dir() and folder.name not in names) if root.is_dir() else []


def _receipts() -> Path:
    return policy.state_root() / "model-sources" / "imports.json"


def _digest(model: str) -> str | None:
    """Return the serving daemon's manifest digest for `model`, or None."""
    try:
        _, raw = http_fetch(f"{policy.ollama_url().rstrip('/')}/api/tags", timeout=15)
        listed = json.loads(raw).get("models") or []
    except (Unreachable, ValueError):
        return None
    for entry in listed:
        if entry.get("name") in (model, f"{model}:latest"):
            return entry.get("digest")
    return None


def _native_assets(shown: dict) -> dict[str, list[str]]:
    """Read only Ollama's leading asset directives, never template/license text.

    Parses the /api/show header, not a Modelfile: first FROM is the target,
    later FROMs projectors; stops before publisher-controlled TEMPLATE text.
    """
    assets: dict[str, list[str]] = {"FROM": [], "DRAFT": []}
    text = shown.get("modelfile")
    if not isinstance(text, str):
        return assets
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        directive, separator, value = line.partition(" ")
        if not separator or directive not in assets:
            break
        assets[directive].append(value)
    return assets


def _native_matches(shown: dict, source: dict) -> bool:
    if not isinstance(shown, dict):
        return False
    root = policy.ollama_model_store() / "blobs"
    assets = _native_assets(shown)
    drafts = ([str(root / ("sha256-" + source["draft_sha256"]))]
              if "draft_sha256" in source else [])
    # Declared projector = second FROM; else unpinned (architecture.md).
    froms = [str(root / ("sha256-" + source["sha256"]))]
    if "projector_sha256" in source:
        froms.append(str(root / ("sha256-" + source["projector_sha256"])))
    return (assets["FROM"][:len(froms)] == froms
            and assets["DRAFT"] == drafts
            and shown.get("renderer") == source["renderer"]
            and shown.get("parser") == source["parser"])


def current(model: str, source: dict) -> bool:
    """Return whether the installed `model` is this source's import.

    Tags omit the revision, so the receipt binds tag → pin → manifest; any
    mismatch or missing receipt means re-import.
    """
    try:
        entry = json.loads(_receipts().read_text()).get(model) or {}
    except (OSError, ValueError, AttributeError):
        return False
    matched = (isinstance(entry, dict)
            and {key: value for key, value in entry.items() if key != "digest"} == source
            and entry.get("digest") is not None
            and entry.get("digest") == _digest(model))
    if not matched or "model" not in source:
        return matched
    # Recheck bindings even for old receipts: they may predate a stricter check.
    try:
        _, raw = http_fetch(f"{policy.ollama_url().rstrip('/')}/api/show", payload={"model": model}, timeout=15)
        return _native_matches(json.loads(raw), source)
    except (Unreachable, ValueError):
        return False


def _record(model: str, source: dict) -> None:
    path = _receipts()
    try:
        receipts = json.loads(path.read_text())
    except (OSError, ValueError):
        receipts = {}
    receipts[model] = {**source, "digest": _digest(model)}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def _pull(tag: str, sha256: str, weights_suffice: bool = True) -> bool:
    """Pull `tag`, check its weights, and return whether Ollama lists it.

    Hugging Face sends small layers without a redirect, at which Ollama up to
    0.40.26 ends a pull (ollama#20912): the weights, its first layer, are then
    stored but unlisted. RETIRE once the minimum Ollama has the fix.
    `weights_suffice` is false when other parts of `tag` have no own pin.
    """
    try:
        ended = subprocess.run([policy.ollama_binary(), "pull", tag], timeout=4 * 3600).returncode != 0
    except subprocess.TimeoutExpired:
        print(f"  {tag} did not download within four hours; run `ailocal install` again", flush=True)
        raise
    blob = policy.ollama_model_store() / "blobs" / f"sha256-{sha256}"
    if not blob.is_file() or ended and not (weights_suffice and tag.startswith("hf.co/")):
        raise ValueError("the pull ended without everything the model needs")
    print("  Checking the stored weights against the reviewed pin", flush=True)
    with blob.open("rb") as stream:
        intact = hashlib.file_digest(stream, "sha256").hexdigest() == sha256
    if not intact:
        # Ollama takes a stored file as good: a pull skips it, unchecked.
        blob.unlink()
        print("  The stored weights were damaged and are removed; run `ailocal install` again", flush=True)
        raise ValueError("stored weights differ from the reviewed pin")
    if ended:
        print("  Ollama's error above came after the weights, which are complete; the install continues", flush=True)
    return not ended


def _native(model: str, source: dict) -> bool:
    """Configure supported native rendering on a digest-checked GGUF pull."""
    listed = {source["model"]: _pull(source["model"], source["sha256"], "projector_model" in source)}
    base = policy.ollama_url().rstrip("/")

    def call(path: str, body: dict) -> dict:
        _, raw = http_fetch(base + path, payload=body, timeout=180)
        return json.loads(raw)

    own_drafts: list[str] = []
    if listed[source["model"]]:
        assets = _native_assets(call("/api/show", {"model": source["model"]}))
        own_drafts = [Path(path).name.replace("-", ":", 1) for path in assets["DRAFT"]]
        expected = policy.ollama_model_store() / "blobs" / ("sha256-" + source["sha256"])
        if assets["FROM"][:1] != [str(expected)]:
            raise ValueError("native source weight digest differs from the reviewed pin")
    recipe = {"model": model, "renderer": source["renderer"], "parser": source["parser"],
              "stream": False}
    attached = {}
    for kind in ("draft", "projector"):
        if f"{kind}_model" not in source:
            continue
        tag = source[f"{kind}_model"]
        listed[tag] = _pull(tag, source[f"{kind}_sha256"])
        if listed[tag]:
            head = call("/api/show", {"model": tag})
            blob = policy.ollama_model_store() / "blobs" / ("sha256-" + source[f"{kind}_sha256"])
            head_assets = _native_assets(head)
            if (head_assets["FROM"][:1] != [str(blob)]
                    and (kind != "draft" or head_assets["DRAFT"] != [str(blob)])):
                raise ValueError(f"native {kind} weight digest differs from the reviewed pin")
        attached[kind] = "sha256:" + source[f"{kind}_sha256"]
    if "projector" in attached or not listed[source["model"]]:
        # `files`, not `from`: binds target and reviewed projector by digest.
        recipe["files"] = {"model.gguf": "sha256:" + source["sha256"]}
        if "projector" in attached:
            recipe["files"]["mmproj.gguf"] = attached["projector"]
    else:
        recipe["from"] = source["model"]
    # `from` keeps the source's own head; Ollama cannot load the same one twice.
    if "draft" in attached and not ("from" in recipe and attached["draft"] in own_drafts):
        recipe["draft_files"] = {"draft.gguf": attached["draft"]}
    result = call("/api/create", recipe)
    if result.get("status") != "success":
        return False
    created = call("/api/show", {"model": model})
    if not _native_matches(created, source):
        raise ValueError("native alias did not retain its reviewed weights and rendering")
    # Alias owns the pinned blobs; drop the pull's manifest so `ollama list`
    # shows only policy names. Shared layers survive; `current()` checks alias.
    for name, present in listed.items():
        if not present or name == model:
            continue
        try:
            http_fetch(base + "/api/delete", payload={"model": name}, method="DELETE", timeout=60)
        except Unreachable:
            print(f"  Source pull {name} was not removed; `ollama rm {name}` tidies the list",
                  flush=True)
    return True


def _report_kept(source: dict) -> None:
    """Name the originals a failed import leaves for the next attempt."""
    root = policy.state_root() / "model-sources" / source.get("revision", "none")
    size = sum(f.stat().st_size for f in root.iterdir()) if root.is_dir() else 0
    if size:
        print(f"  {root} keeps {size / 1e9:.1f} GB of originals for the next `ailocal install`; "
              "delete that folder to give up on this model", flush=True)


def _import_snapshot(model: str, source: dict, root: Path) -> bool:
    """Import a checked snapshot and confirm that the daemon serves it."""
    text, convert = f'FROM "{root}"\n', []
    if "files" in source:
        text = "".join(f'FROM "{root / Path(name).name}"\n' for name in source["files"])
    if "quantize" in source:
        text += "TEMPLATE {{ .Prompt }}\n"
        convert = ["-q", source["quantize"]]
    if "renderer" in source:
        text += f"RENDERER {source['renderer']}\nPARSER {source['parser']}\n"
    modelfile = root / "Modelfile"
    modelfile.write_text(text, encoding="utf-8")
    # The client writes the import itself, so it needs the daemon's store.
    if subprocess.run([policy.ollama_binary(), "create", model, *convert, "-f", str(modelfile)],
                      env=dict(os.environ, OLLAMA_MODELS=str(policy.ollama_model_store())),
                      timeout=1800).returncode:
        return False
    # A receipt without a digest never matches: the next install starts over.
    if _digest(model) is None:
        print("  Imported model is not visible to the serving daemon", flush=True)
        return False
    if "renderer" in source:
        _, raw = http_fetch(f"{policy.ollama_url().rstrip('/')}/api/show", payload={"model": model}, timeout=60)
        shown = json.loads(raw)
        if (shown.get("renderer"), shown.get("parser")) != (source["renderer"], source["parser"]):
            raise ValueError("the import did not keep its renderer and parser")
    return True


def install(model: str, source: dict) -> bool:
    """Import a pinned model and check that Ollama can load it."""
    try:
        if "model" in source:
            if not _native(model, source) or not verify_load(model):
                return False
            _record(model, source)
            return True
        root = fetch(source)
        if not _import_snapshot(model, source, root) or not verify_load(model):
            _report_kept(source)
            return False
        _record(model, source)
        # Ollama owns the blobs; a second copy would double small-tier disk use.
        shutil.rmtree(root)
        return True
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"  Model source installation failed ({type(error).__name__}); "
              "no alternate model was selected", flush=True)
        _report_kept(source)
        return False
