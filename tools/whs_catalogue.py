#!/usr/bin/env python3
"""Generate the skills catalogue from the index or verify HEAD or a clean export."""

import argparse
from dataclasses import dataclass
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile

CATALOGUE = "workhorse-catalogue.json"
RULES = "catalogue-rules.json"
CLIENTS = ["agy", "claude-code", "codex"]
MAX_FILE = 32 << 20
MAX_TOTAL = 256 << 20
MAX_FILES = 10_000
MAX_ARCHIVE = 64 << 20
NUMBER = r"(?:0|[1-9][0-9]*)"
SEMVER = re.compile(
    rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
    r"(?:-(?P<preview>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


def version(value, field):
    match = isinstance(value, str) and SEMVER.fullmatch(value)
    if not match or any(part.isdigit() and len(part) > 1 and part.startswith("0")
                        for part in (match["preview"] or "").split(".")):
        raise ValueError(f"{field} requires SemVer, got {value!r}")
    return match["preview"] is not None


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def document(data, path):
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate key {key}")
            result[key] = value
        return result

    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(obj, dict):
            raise ValueError("expected an object")
        compact(obj)  # Reject non-finite numbers and malformed Unicode.
        return obj
    except ValueError as error:
        raise ValueError(f"{path} contains invalid JSON ({error})") from error


def frontmatter(data, path):
    # Match the archive reader's LF and CRLF boundaries. splitlines()
    # would also treat a bare CR or a Unicode separator as a new key.
    lines = data.decode("utf-8").replace("\r\n", "\n").split("\n")
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"{path} needs frontmatter between --- lines")
    fields = {}
    required = ("name", "description", "version")
    current = None
    for line in lines[1:lines.index("---", 1)]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            if current:
                raise ValueError(f"{path} {current} must fit on one line")
            continue
        key, colon, value = line.partition(":")
        if key != key.strip() and key.strip() == "name":
            raise ValueError(f"{path} needs the literal key name:")
        key = key.strip()
        current = None
        if key not in (*required, "access_tier", "min_whs"):
            continue
        current = key
        if key == "name" and value.strip(" ") != value.strip():
            raise ValueError(f"{path} name allows only ASCII spaces around its value")
        value = value.strip()
        if key in fields:
            raise ValueError(f"{path} repeats {key}")
        if not colon or value.startswith(("|", ">", "[", "{")):
            raise ValueError(f"{path} {key} needs a single-line scalar")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError(f"{path} {key} has an unmatched quote")
            value = value[1:-1]
        if not value.strip():
            raise ValueError(f"{path} has a blank {key}")
        fields[key] = value
    for key in required:
        if key not in fields:
            raise ValueError(f"{path} needs {key}")
    version(fields["version"], f"{path} version")
    if fields.get("access_tier", "repository") != "repository":
        raise ValueError(f"{path} access_tier must be repository")
    if "min_whs" in fields:
        version(fields["min_whs"], f"{path} min_whs")
    return fields


def component(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in (".", ".."):
        raise ValueError(f"unsafe_path {name!r}")


def migration_key(row):
    return row["source_id"], row["old_name"], row["old_version"]


def migrations(rows):
    if not isinstance(rows, list):
        raise ValueError("migrations must be an array")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or "new_name" not in row:
            raise ValueError("a migration needs new_name or explicit null for retirement")
        component(row.get("old_name"))
        if row["new_name"] is not None:
            component(row["new_name"])
            if row["old_name"].casefold() == row["new_name"].casefold():
                raise ValueError("a migration needs two distinct names")
        version(row.get("old_version"), "old_version")
        for field, pattern in (("source_id", "github:[1-9][0-9]*"), ("old_tree_sha256", "[0-9a-f]{64}")):
            if not isinstance(row.get(field), str) or not re.fullmatch(pattern, row[field]):
                raise ValueError(f"invalid migration {field}")
        key = migration_key(row)
        if key in seen:
            raise ValueError(f"duplicate migration {key}")
        seen.add(key)
    return sorted(rows, key=migration_key)


def check_migrations(previous, current, *, preserve=False):
    """Keep the full rule when rewriting a catalogue or checking earlier releases."""
    by_key = {migration_key(row): row for row in current.get("migrations", [])}
    for row in migrations(previous.get("migrations", [])):
        key = migration_key(row)
        new = by_key.get(key)
        if not new or any(new[field] != row[field] for field in ("new_name", "old_tree_sha256")):
            raise ValueError(f"dropped migrations row for {key}")
        if preserve:
            for field, value in row.items():
                new.setdefault(field, value)


def actions(obj):
    result = {}
    for key in ("withdrawn", "retired"):
        rows = obj.get(key)
        if not isinstance(rows, list):
            raise ValueError(f"{key} must be an array")
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"invalid {key} row")
            component(row.get("name"))
            version(row.get("version"), f"{key} version")
            pair = row["name"], row["version"]
            if pair in seen:
                raise ValueError(f"duplicate {key} {pair}")
            seen.add(pair)
            if key == "withdrawn" and not isinstance(row.get("reason"), str):
                raise ValueError("withdrawn needs a reason")
        result[key] = sorted(rows, key=lambda item: (item["name"], item["version"]))
    if "migrations" in obj:
        result["migrations"] = migrations(obj["migrations"])
    return result


def clients(values):
    if (not isinstance(values, list) or not values or any(v not in CLIENTS for v in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"invalid clients {values!r}")
    return sorted(values)


def read_rules(data):
    rules = document(data, RULES)
    overrides = rules.get("clients")
    if not isinstance(overrides, dict) or rules.keys() - {"clients", "withdrawn", "retired", "migrations"}:
        raise ValueError(f"{RULES} needs withdrawn, retired and clients, with optional migrations")
    for name, values in overrides.items():
        component(name)
        clients(values)
    return actions(rules), overrides


@dataclass(frozen=True)
class File:
    path: str
    mode: int
    data: bytes

    @property
    def permissions(self):
        return 0o755 if self.mode & stat.S_IXUSR else 0o644


def digest(files, *, tracked=False):
    paths = {}
    mixed = set()
    for file in files:
        path = file.path
        if not stat.S_ISREG(file.mode):
            raise ValueError(f"unsafe_path {path} is not a regular file")
        if len(path) > 100 and not any(
            c == "/" and i <= 155 and len(path) - i - 1 <= 100 for i, c in enumerate(path)
        ):
            raise ValueError(f"unsafe_path {path} does not fit ustar")
        parts = path.split("/")
        parent = ""
        for i, part in enumerate(parts):
            component(part)
            prefix = "/".join(parts[:i + 1])
            directory = prefix != path
            key = prefix.lower()
            if key in paths and (not directory or paths[key] != (prefix, True)):
                raise ValueError(f"unsafe_path conflicting path {path}")
            paths[key] = prefix, directory
            if directory or not part.endswith(".pyc"):
                mixed.add(parent)
            parent = prefix

    rows = []
    total = 0
    for file in sorted(files, key=lambda item: item.path):
        parent, _, name = file.path.rpartition("/")
        if name == ".DS_Store" or (parent.split("/")[-1] == "__pycache__" and parent not in mixed):
            if tracked:
                raise ValueError(f"tracked generated file {file.path}")
            continue
        size = len(file.data)
        total += size
        if size > MAX_FILE or total > MAX_TOTAL or len(rows) >= MAX_FILES:
            raise ValueError(f"package_limit_exceeded at {file.path}")
        rows.append([file.path, f"100{file.permissions:o}", size, hashlib.sha256(file.data).hexdigest()])
    return hashlib.sha256(compact(["whs-tree-v1", rows])).hexdigest()


def archive(files, output):
    with gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for file in sorted(files, key=lambda item: item.path):
                header = tarfile.TarInfo(file.path)
                header.mode = file.permissions
                header.size = len(file.data)
                tar.addfile(header, io.BytesIO(file.data))
    if output.tell() > MAX_ARCHIVE:
        raise ValueError("package_limit_exceeded for compressed archive")


def git(root, *args, data=None):
    try:
        result = subprocess.run(["git", "-C", root, *args], input=data, capture_output=True,
                                timeout=120)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"git {args[0]} timed out") from error
    if result.returncode:
        raise ValueError(f"git {' '.join(args)} failed. {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def checkout(root):
    meta = root / ".git"
    return meta.is_dir() or meta.is_file()


def head(root):
    if not checkout(root):
        raise ValueError(f"{root} must be a Git checkout")
    return git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()


class PackageLimits:
    """Reject large inputs before reading their contents."""

    def __init__(self):
        self.totals = {}

    def add(self, path, size):
        if not path.startswith("skills/"):
            return
        package = path.split("/", 2)[1]
        count, total = self.totals.get(package, (0, 0))
        if size > MAX_FILE or total + size > MAX_TOTAL or count >= MAX_FILES:
            raise ValueError(f"package_limit_exceeded at {path}")
        self.totals[package] = count + 1, total + size


def git_files(root, revision):
    args = ["ls-tree", "-rz", "--full-tree", revision] if revision else ["ls-files", "--stage", "-z"]
    records = git(root, *args, "--", "skills", RULES, CATALOGUE)
    objects = []
    for record in records.split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        mode, middle, last = meta.split()
        if not revision and last != b"0":
            raise ValueError(f"unmerged index path {path!r}")
        if not stat.S_ISREG(int(mode, 8)):
            raise ValueError(f"unsafe_path {path!r} is not a regular file")
        objects.append((path.decode(), int(mode, 8), last if revision else middle))

    # Pin the object IDs before querying sizes. The index can change between calls.
    limits = PackageLimits()
    request = b"".join(oid + b"\n" for _, _, oid in objects)
    sizes = git(root, "cat-file", "--batch-check", data=request).splitlines()
    batch = []
    total = 0
    for record, row in zip(objects, sizes, strict=True):
        path, _, oid = record
        if not row.startswith(oid + b" blob "):
            raise ValueError(f"cannot read blob for {path}")
        size = int(row.split()[2])
        limits.add(path, size)
        if batch and total + size > MAX_FILE:
            yield from blobs(root, batch)
            batch = []
            total = 0
        batch.append(record)
        total += size
    if batch:
        yield from blobs(root, batch)


def blobs(root, batch):
    request = b"".join(oid + b"\n" for _, _, oid in batch)
    stream = io.BytesIO(git(root, "cat-file", "--batch", data=request))
    for path, mode, oid in batch:
        key, kind, size = stream.readline().split()
        content = stream.read(int(size))
        if key != oid or kind != b"blob" or stream.read(1) != b"\n":
            raise ValueError(f"cannot read blob for {path}")
        yield File(path, mode, content)


def export_files(root):
    limits = PackageLimits()

    def visit(path):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and (path.parent != root or path.name == "skills"):
            for child in path.iterdir():
                yield from visit(child)
        elif stat.S_ISREG(info.st_mode):
            relative = path.relative_to(root).as_posix()
            limits.add(relative, info.st_size)
            yield File(relative, info.st_mode, path.read_bytes())
        else:
            raise ValueError(f"unsafe_path {path} is not a regular file")

    for name in (RULES, CATALOGUE, "skills"):
        yield from visit(root / name)


def preserve_extensions(result, old):
    prior = document(old, CATALOGUE)
    if type(prior.get("catalogue_schema")) is not int or prior["catalogue_schema"] != 1:
        raise ValueError(f"unsupported catalogue_schema in {CATALOGUE}")
    check_migrations(prior, result, preserve=True)
    for key in prior.keys() - result.keys() - {"migrations"}:
        result[key] = prior[key]
    for key in ("entries", "withdrawn", "retired"):
        known = {
            "entries": {"name", "version", "path", "description", "tree_sha256", "clients",
                        "access_tier", "min_whs"},
            "withdrawn": {"name", "version", "reason"},
            "retired": {"name", "version"},
        }[key]
        if not isinstance(prior.get(key), list):
            raise ValueError(f"invalid {key} in {CATALOGUE}")
        extra = {}
        for row in prior[key]:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("name", "version")):
                raise ValueError(f"invalid {key} row in {CATALOGUE}")
            extra[row["name"], row["version"]] = {k: v for k, v in row.items() if k not in known}
        for row in result[key]:
            for field, value in extra.get((row["name"], row["version"]), {}).items():
                row.setdefault(field, value)


def generate(files, *, check=True):
    packages = {}
    top = {}
    for file in files:
        if file.path in (RULES, CATALOGUE):
            top[file.path] = file.data
            continue
        prefix, sep, path = file.path.removeprefix("skills/").partition("/")
        if not sep or not file.path.startswith("skills/"):
            raise ValueError(f"unsafe_path {file.path} needs a package directory")
        component(prefix)
        packages.setdefault(prefix, []).append(File(path, file.mode, file.data))

    if RULES not in top:
        raise ValueError(f"missing {RULES}")
    lists, overrides = read_rules(top[RULES])
    entries = []
    seen = set()
    for name, group in sorted(packages.items()):
        if name.casefold() in seen:
            raise ValueError(f"duplicate case-folded name {name}")
        seen.add(name.casefold())
        path = f"skills/{name}"
        tree = digest(group, tracked=True)
        skill = next((item for item in group if item.path == "SKILL.md"), None)
        if not skill:
            raise ValueError(f"missing {path}/SKILL.md")
        fields = frontmatter(skill.data, f"{path}/SKILL.md")
        if fields["name"] != name:
            raise ValueError(f"{path}/SKILL.md name must be {name}")
        entries.append(dict(fields, path=path, tree_sha256=tree,
                            clients=clients(overrides.get(name, CLIENTS))))
        archive(group, io.BytesIO())
    if overrides.keys() - packages.keys():
        raise ValueError(f"clients names an absent package {sorted(overrides.keys() - packages.keys())}")
    result = dict(catalogue_schema=1, entries=entries, **lists)
    if CATALOGUE in top:
        preserve_extensions(result, top[CATALOGUE])
    encoded = compact(result) + b"\n"
    if check and top.get(CATALOGUE) != encoded:
        prior = document(top[CATALOGUE], CATALOGUE) if CATALOGUE in top else {}
        changed = [key for key in result if result[key] != prior.get(key)]
        fields = ", ".join(changed) or "canonical JSON bytes"
        raise ValueError(f"stale {CATALOGUE} ({fields}). Stage inputs and run whs_catalogue.py --write.")
    return result, packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="generate from the Git index")
    mode.add_argument("--check", action="store_true", help="check HEAD or a clean export")
    args = parser.parse_args()
    try:
        root = args.repo_root.resolve(strict=True)
        if args.write:
            if not checkout(root):
                raise ValueError("--write requires a Git checkout")
            result, _ = generate(git_files(root, None), check=False)
            path = root / CATALOGUE
            if path.is_symlink():
                raise ValueError(f"unsafe_path {path}")
            path.write_bytes(compact(result) + b"\n")
        else:
            generate(git_files(root, head(root)) if checkout(root) else export_files(root))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
