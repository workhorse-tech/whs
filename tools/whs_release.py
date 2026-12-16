#!/usr/bin/env python3
"""Build both delivery formats from a verified commit or fill a reviewed draft."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

import whs_catalogue as catalogue


def log(**fields):
    print(json.dumps(fields, sort_keys=True), flush=True)


@contextmanager
def step(name, **inputs):
    start = time.monotonic()
    result = 1
    try:
        yield
        result = 0
    finally:
        log(step=name, inputs=inputs, exit=result,
            elapsed_ms=round(1000 * (time.monotonic() - start)))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tag_version(tag):
    if not tag.startswith("skills-v"):
        raise ValueError("tag must start with skills-v")
    return catalogue.version(tag[len("skills-v"):], "tag")


def prior_entries(data):
    previous = catalogue.document(data, catalogue.CATALOGUE)
    schema = previous.get("catalogue_schema")
    if type(schema) is not int or schema != 1 or not isinstance(previous.get("entries"), list):
        raise ValueError("invalid catalogue_schema or entries")
    catalogue.actions(previous)
    seen = set()
    for row in previous["entries"]:
        if not isinstance(row, dict):
            raise ValueError("invalid earlier entry")
        name = row.get("name")
        catalogue.component(name)
        catalogue.version(row.get("version"), f"{name} version")
        catalogue.clients(row.get("clients"))
        if (row.get("path") != f"skills/{name}" or not isinstance(row.get("description"), str)
                or not isinstance(row.get("tree_sha256"), str)
                or not re.fullmatch("[0-9a-f]{64}", row["tree_sha256"]) or name.casefold() in seen):
            raise ValueError(f"invalid earlier catalogue entry for {name}")
        seen.add(name.casefold())
        yield row


def history(root, tag, current):
    preview = tag_version(tag)
    tags = catalogue.git(root, "tag", "--list", "skills-v*").decode().splitlines()
    if tag in tags:
        raise ValueError(f"tag {tag} already exists")
    versions = {}
    for row in current["entries"]:
        name, value = row["name"], row["version"]
        if catalogue.version(value, name) and not preview:
            raise ValueError(f"stable tag {tag} cannot include prerelease {name} {value}")
        versions[name, value] = row["tree_sha256"]
    for earlier in tags:
        try:
            tag_version(earlier)
            old = catalogue.git(root, "show", f"{earlier}:{catalogue.CATALOGUE}")
            rules = catalogue.git(root, "show", f"{earlier}:{catalogue.RULES}")
            prior, _ = catalogue.read_rules(rules)
            catalogue.check_migrations(prior, current)
            catalogue.check_migrations(catalogue.document(old, catalogue.CATALOGUE), current)
            for row in prior_entries(old):
                key = row["name"], row["version"]
                if key in versions and versions[key] != row["tree_sha256"]:
                    raise ValueError(f"{key[0]} {key[1]} has a changed tree_sha256")
            for key, rows in prior.items():
                if key == "migrations":
                    continue
                for item in rows:
                    if item not in current[key]:
                        raise ValueError(f"dropped {key} row for {item['name']} {item['version']}")
        except ValueError as error:
            raise ValueError(f"history check failed at {earlier}. {error}") from error


def verify(release, author, tag, expected, release_id, *, draft):
    if type(release.get("id")) is not int or release["id"] != release_id:
        raise ValueError("release ID changed")
    if release.get("draft") is not draft:
        raise ValueError(f"draft must be {draft}")
    if not draft and release.get("immutable") is not True:
        raise ValueError("immutable must be True")
    if release.get("tag_name") != tag:
        raise ValueError("tag_name does not match the requested tag")
    owner = release.get("author")
    if not isinstance(owner, dict) or type(owner.get("id")) is not int or owner["id"] != author:
        raise ValueError("author.id does not match the approver")
    assets = release.get("assets")
    if not isinstance(assets, list) or len(assets) != len(expected):
        raise ValueError("asset names differ from the uploaded set")
    seen = set()
    for asset in assets:
        name = asset.get("name") if isinstance(asset, dict) else None
        if not isinstance(name, str) or name in seen or name not in expected:
            raise ValueError(f"unexpected asset name {name!r}")
        seen.add(name)
        if asset.get("digest") != expected[name]:
            raise ValueError(f"asset digest mismatch for {name}")


def fetch(version, name, dest):
    url = f"https://github.com/workhorse-tech/whs/releases/download/v{version}/{name}"
    subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                    "--user-agent", "whs-skills-release", "--max-time", "180",
                    "--output", dest, url], check=True, timeout=190)


def release_binary(version, directory, key, download=fetch):
    catalogue.version(version, "whs version")
    public = key.read_text().strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*(?: [^\r\n]*)?", public):
        raise ValueError("expected one Ed25519 release signing key")
    allowed = directory / "allowed_signers"
    allowed.write_text(f"whs-release {public}\n")
    manifest = directory / f"whs-{version}-SHA256SUMS"
    sig = directory / (manifest.name + ".sig")
    archive = directory / f"whs-{version}-x86_64-unknown-linux-musl.tar.gz"
    for path in (manifest, sig):
        download(version, path.name, path)
    data = manifest.read_bytes()
    subprocess.run(["ssh-keygen", "-Y", "verify", "-f", allowed, "-I", "whs-release",
                    "-n", "whs-release", "-s", sig], input=data, check=True, timeout=30)
    matches = [line.split() for line in data.decode().splitlines()
               if line.split() and line.split()[-1] in (archive.name, "*" + archive.name)]
    if len(matches) != 1 or len(matches[0]) != 2:
        raise ValueError(f"expected one checksum for {archive.name}")
    download(version, archive.name, archive)
    if sha256(archive.read_bytes()) != matches[0][0].lower():
        raise ValueError(f"SHA-256 mismatch for {archive.name}")
    binary = directory / "whs"
    with tarfile.open(archive, "r:gz") as tar:
        if tar.getnames() != ["whs"] or not tar.getmember("whs").isfile():
            raise ValueError("expected one regular file named whs")
        binary.write_bytes(tar.extractfile("whs").read())
    binary.chmod(0o700)
    return binary


def draft_ids(release_id, approver_id):
    if not all(re.fullmatch("[1-9][0-9]*", value) for value in (release_id, approver_id)):
        raise ValueError("supply a numeric draft_id and approver_id")


def engine(version, artifact, temp, draft=None):
    if draft is not None:
        draft_ids(*draft)
        if artifact is not None or not version:
            raise ValueError("attach_to_draft requires a signed published whs_version")
    if bool(version) == bool(artifact):
        raise ValueError("supply exactly one of whs_version or whs_artifact")
    if version:
        return release_binary(version, temp, Path(__file__).resolve().parents[1]
                              / "keys" / "whs-release-signing.pub")
    if artifact.is_symlink() or not artifact.is_file() or not artifact.stat().st_size:
        raise ValueError("expected a whs executable in the calling run's artifact")
    binary = temp / "whs"
    shutil.copyfile(artifact, binary)
    binary.chmod(0o700)
    return binary


def check_tree(binary, files, entry):
    with tempfile.TemporaryDirectory() as folder:
        for file in files:
            path = Path(folder) / file.path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(file.data)
            path.chmod(file.permissions)
        result = subprocess.run([binary, "digest", ".", "--json"], cwd=folder,
                                env={"HOME": folder, "PATH": os.defpath},
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                check=True, timeout=180)
        doc = catalogue.document(result.stdout, "whs digest")
        data = doc.get("data")
        if (doc.get("command") != "digest" or doc.get("exit_code") != 0
                or not isinstance(data, dict) or data.get("files") != len(files)
                or data.get("digest") != entry["tree_sha256"]):
            raise ValueError(f"whs digest disagrees with the catalogue for {entry['name']}")
        log(package=entry["name"], tree_sha256=data["digest"], files=len(files))


def package(directory, entry, files):
    name = entry["name"]
    stem = f"{name}-{entry['version']}"
    archive = directory / (stem + ".tar.gz")
    bundle = directory / (stem + ".zip")
    ordered = sorted(files, key=lambda f: f.path)
    with archive.open("xb") as output:
        catalogue.archive(ordered, output)
    with zipfile.ZipFile(bundle, "x") as z:
        for file in ordered:
            info = zipfile.ZipInfo(f"{name}/{file.path}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100000 | file.permissions) << 16
            z.writestr(info, file.data, compress_type=zipfile.ZIP_DEFLATED)
    with tarfile.open(archive, "r:gz") as tar, zipfile.ZipFile(bundle) as z:
        if (tar.getnames() != [f.path for f in ordered]
                or z.namelist() != [f"{name}/{f.path}" for f in ordered]):
            raise ValueError(f"file list mismatch for {name}")
        for file in ordered:
            path = f"{name}/{file.path}"
            same = (tar.extractfile(file.path).read() == file.data == z.read(path)
                    and tar.getmember(file.path).mode == file.permissions)
            log(file=path, identical=same)
            if not same:
                raise ValueError(f"file mismatch for {path}")
    return archive, bundle


def describe(path):
    return dict(name=path.name, size=path.stat().st_size,
                digest="sha256:" + sha256(path.read_bytes()))


def build(root, tag, binary, output):
    commit = catalogue.head(root)
    with step("check catalogue and history", tag=tag, commit=commit):
        if catalogue.git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
            raise ValueError("fetch the complete history and all tags before building")
        current, packages = catalogue.generate(catalogue.git_files(root, commit))
        history(root, tag, current)
        if not current["entries"]:
            raise ValueError("no packages in the catalogue")
    for entry in current["entries"]:
        with step("whs digest", package=entry["name"], version=entry["version"]):
            check_tree(binary, packages[entry["name"]], entry)
    output.mkdir()
    assets = []
    for entry in current["entries"]:
        with step("package and compare", package=entry["name"], version=entry["version"]):
            for path in package(output, entry, packages[entry["name"]]):
                asset = describe(path)
                log(**asset)
                assets.append(asset)
    (output / "release.json").write_bytes(catalogue.compact(
        dict(commit=commit, tag=tag, assets=assets)) + b"\n")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github(url, path=None):
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"],
               "Accept": "application/vnd.github+json", "User-Agent": "whs-skills-release"}
    if path is not None:
        headers["Content-Type"] = "application/octet-stream"
    request = Request(url, headers=headers, data=path.read_bytes() if path else None)
    with build_opener(NoRedirect()).open(request, timeout=180) as response:
        return catalogue.document(response.read(), "release API")


def require_unused_tag(api, repo, tag):
    try:
        api(f"https://api.github.com/repos/{repo}/git/ref/tags/{tag}")
    except HTTPError as error:
        error.close()
        if error.code != 404:
            raise
        log(tag=tag, status=404)
        return
    raise ValueError(f"tag {tag} already exists")


def attach(directory, repo, tag, commit, release_id, approver_id, api=github):
    draft_ids(release_id, approver_id)
    if (not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo)
            or repo.split("/")[1] in (".", "..") or not re.fullmatch("[0-9a-f]{40}", commit)):
        raise ValueError("expected a repository and commit SHA")
    tag_version(tag)
    manifest = directory / "release.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError("expected a regular release.json")
    record = catalogue.document(manifest.read_bytes(), "release.json")
    if record.get("commit") != commit or record.get("tag") != tag:
        raise ValueError("artifact must match the reviewed commit and tag")
    expected = {}
    for item in record["assets"]:
        name = item["name"]
        if (not re.fullmatch(r"[A-Za-z0-9._+-]+\.(?:tar\.gz|zip)", name)
                or name in expected or (directory / name).is_symlink()
                or not (directory / name).is_file() or item != describe(directory / name)):
            raise ValueError("invalid release asset or digest")
        expected[name] = item["digest"]
    if not expected or {n[:-7] for n in expected if n.endswith(".tar.gz")} != {
            n[:-4] for n in expected if n.endswith(".zip")}:
        raise ValueError("expected one archive and one ZIP per package")
    route = f"repos/{repo}/releases/{release_id}"
    url = "https://api.github.com/" + route

    author = int(approver_id)

    def check(assets):
        draft = api(url)
        if draft.get("target_commitish") != commit or draft.get("author", {}).get("type") != "User":
            raise ValueError("the approver must create the draft at the full commit SHA")
        verify(draft, author, tag, assets, int(release_id), draft=True)
        log(draft_id=release_id, author_id=author, commit=commit, tag=tag, assets=len(assets))

    check({})
    require_unused_tag(api, repo, tag)
    for name, digest in expected.items():
        with step("attach", asset=name, digest=digest):
            upload = f"https://uploads.github.com/{route}/assets?" + urlencode({"name": name})
            asset = api(upload, directory / name)
            if asset.get("name") != name or asset.get("digest") != digest:
                raise ValueError(f"upload mismatch for {name}")
    require_unused_tag(api, repo, tag)
    check(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    make = commands.add_parser("build")
    make.add_argument("--source", type=Path, required=True)
    make.add_argument("--version")
    make.add_argument("--artifact", type=Path)
    make.add_argument("--for-draft", nargs=2, metavar=("DRAFT_ID", "APPROVER_ID"))
    fill = commands.add_parser("attach")
    fill.add_argument("--repo", required=True)
    fill.add_argument("--commit", required=True)
    fill.add_argument("--draft-id", required=True)
    fill.add_argument("--approver-id", required=True)
    for sub in (make, fill):
        sub.add_argument("--tag", required=True)
        sub.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args()
    try:
        with step(args.operation, **{k: str(v) for k, v in vars(args).items()}):
            if args.operation == "build":
                with tempfile.TemporaryDirectory() as temp:
                    with step("select binary", version=args.version, artifact=str(args.artifact)):
                        binary = engine(args.version, args.artifact, Path(temp), args.for_draft)
                    build(args.source, args.tag, binary, args.assets)
            else:
                attach(args.assets, args.repo, args.tag, args.commit, args.draft_id, args.approver_id)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f"Release stopped. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
