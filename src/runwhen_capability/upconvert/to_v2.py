# ruff: noqa: E501
"""`rwtask upconvert --layout v2` -- split a plugin in today's layout into the v2 layout
(notes 15 §2, D159 D161 D162):

    integration/integration.yaml  -> connectors/<platform>/connector.yaml (+ auth/, schemas/)
    integration/{types,facets,dependencies}.yaml
                                  -> discovery/<platform>/{types,attributes,relationships}.yaml
                                     (D160: without the root type, which is `<platform>/connection`)
    entryPoints.discovery         -> discovery/<platform>/discovery.yaml
    triggers.<n>                  -> events/<platform>-<n>/event.yaml
    agents/                       -> templates/agents/

A mixed skill is split by task: the permission-check task goes to the connector, the discovery
task to the discovery folder, a trigger's poll/refetch/parse tasks to its event folder. A moved
task takes its tasks.yaml entry, its scripts, its schemas, its tests/<task>/ fixtures and a COPY
of the skill's lib/ (D162: copies, never shared). A skill left with no task is removed.

The conversion edits text, not parsed YAML, so comments and formatting survive; a file it cannot
split that way is re-dumped instead (with a warning). It only moves things: file contents (types,
facets, dependencies) are unchanged apart from references to moved tasks.

Everything is done in place on a directory; `upconvert_to_v2_dir` wraps that for --out/--in-place.
"""

from __future__ import annotations

import ast
import importlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ._common import UpconvertError

CONNECTOR_API = "runwhen.com/connector/v1"
DISCOVERY_API = "runwhen.com/discovery/v1"
EVENT_API = "runwhen.com/event/v1"

RW_COMPAT_MARKER = "# rw-compat:"
RW_COMPAT_BLOCK = """\
# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat
"""


def task_ref(kind_dir: str, name: str, task: str) -> str:
    """The ref a moved task is known by after the move: `<kind>-<folder>/<task>`, the unit name the
    v2 loader gives the folder (`plugin.layout.unit_name`), so `connectors/linear` + `check` is
    `connector-linear/check`. The only place upconvert builds a moved task's ref."""
    from runwhen_capability.plugin.layout import unit_name

    return f"{unit_name(kind_dir, name)}/{task}"


@dataclass
class V2Result:
    changed: bool = False
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # "skill/task" -> new ref, for every task that moved (first target when copied to several)
    refs: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------------- text helpers

_KEY = re.compile(r"^([A-Za-z_][\w.\-/]*):(\s|$)")


def _lines(text: str) -> list[str]:
    out = text.splitlines(keepends=True)
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    return out


def _is_filler(line: str) -> bool:
    return not line.strip() or line.startswith("#")


def _split_top_level(text: str) -> list[tuple[str | None, str]]:
    """(key, chunk) per top-level key. Comment and blank lines directly above a key go with it."""
    lines = _lines(text)
    starts = [i for i, line in enumerate(lines) if _KEY.match(line)]
    if not starts:
        return [(None, "".join(lines))]
    begins: list[int] = []
    floor = 0
    for i in starts:
        j = i
        while j > floor and _is_filler(lines[j - 1]):
            j -= 1
        begins.append(j)
        floor = i + 1
    begins[0] = 0
    chunks = []
    for n, i in enumerate(starts):
        end = begins[n + 1] if n + 1 < len(starts) else len(lines)
        match = _KEY.match(lines[i])
        assert match
        chunks.append((match.group(1), "".join(lines[begins[n] : end])))
    return chunks


def _split_items(body: list[str]) -> list[list[str]]:
    """The entries of a block sequence, comment lines above an entry going with it."""
    dashes = [i for i, line in enumerate(body) if re.match(r"^\s*- ", line)]
    if not dashes:
        return []
    base = len(body[dashes[0]]) - len(body[dashes[0]].lstrip())
    starts = [i for i in dashes if len(body[i]) - len(body[i].lstrip()) == base]
    begins = []
    floor = 0
    for i in starts:
        j = i
        while j > floor and (not body[j - 1].strip() or body[j - 1].lstrip().startswith("#")):
            j -= 1
        begins.append(j)
        floor = i + 1
    begins[0] = 0
    return [
        body[begins[n] : (begins[n + 1] if n + 1 < len(starts) else len(body))]
        for n in range(len(starts))
    ]


def _dump(doc: Any) -> str:
    return yaml.safe_dump(doc, sort_keys=False, default_flow_style=False, width=100)


def _load(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise UpconvertError(f"{path} cannot be read: {exc}") from exc


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _rel(value: str, folder: str) -> str | None:
    """`scripts/x.py` for `./scripts/x.py` or `scripts/x.py` when `folder` is `scripts`."""
    value = value[2:] if value.startswith("./") else value
    return value if value.startswith(folder + "/") else None


def _split_ref(ref: str) -> tuple[str, str]:
    """(skill, task) of `[plugin:]skill/task`."""
    skill, _, task = ref.split(":", 1)[-1].partition("/")
    if not skill or not task:
        raise UpconvertError(f"{ref!r} is not a <skill>/<task> reference")
    return skill, task


# ---------------------------------------------------------------------------------- tasks.yaml


class _TasksFile:
    """A skill's tasks.yaml, kept as text: the non-task header and one text block per task."""

    def __init__(self, path: Path, result: V2Result) -> None:
        self.path = path
        text = path.read_text(encoding="utf-8")
        doc = yaml.safe_load(text) or {}
        names = [t["name"] for t in doc.get("tasks") or []]
        self.docs = {t["name"]: t for t in doc.get("tasks") or []}
        self.header: list[str] = []
        self.head = "tasks:\n"
        self.items: dict[str, str] = {}
        split = False
        try:
            chunks = _split_top_level(text)
            for key, chunk in chunks:
                if key != "tasks":
                    self.header.append(chunk)
                    continue
                lines = _lines(chunk)
                at = next(i for i, line in enumerate(lines) if _KEY.match(line))
                self.head = "".join(lines[: at + 1])
                items = ["".join(it) for it in _split_items(lines[at + 1 :])]
                parsed = [yaml.safe_load(it)[0]["name"] for it in items]
                if parsed == names:
                    self.items = dict(zip(names, items, strict=True))
                    split = True
        except (StopIteration, IndexError, KeyError, TypeError, yaml.YAMLError):
            split = False
        if not split:
            if names:
                result.warnings.append(
                    f"{path}: tasks could not be split as text; the file was re-dumped "
                    "(comments lost)"
                )
            self.items = {n: _dump([self.docs[n]]) for n in names}
            self.header = [_dump({k: v for k, v in doc.items() if k != "tasks"})]
            self.head = "tasks:\n"

    def render(self, names: list[str]) -> str:
        return "".join(self.header) + self.head + "".join(self.items[n] for n in names)

    def refs(self, names: list[str], folder: str) -> set[str]:
        """Paths under `folder/` the named tasks mention."""
        found = set()
        for name in names:
            for value in _strings(self.docs[name]):
                rel = _rel(value, folder)
                if rel:
                    found.add(rel)
        return found

    def mark_explore(self, name: str) -> None:
        item = self.items[name]
        if re.search(r"^\s*explore:", item, re.M):
            return
        lines = _lines(item)
        at = next((i for i, line in enumerate(lines) if re.match(r"^\s*- name:", line)), None)
        if at is None:
            doc = dict(self.docs[name])
            doc.update(readOnly=True, explore=True)
            self.items[name] = _dump([doc])
            return
        indent = " " * (len(lines[at]) - len(lines[at].lstrip()) + 2)
        ro = next(
            (i for i, line in enumerate(lines) if re.match(rf"^{indent}readOnly:", line)), None
        )
        if ro is None:
            lines.insert(at + 1, f"{indent}readOnly: true\n")
            ro = at + 1
        else:
            lines[ro] = re.sub(r"^(\s*readOnly:\s*)\S+", r"\1true", lines[ro])
        lines.insert(ro + 1, f"{indent}explore: true\n")
        self.items[name] = "".join(lines)


# ---------------------------------------------------------------------------------- conversion


@dataclass
class _Target:
    kind_dir: str  # connectors | discovery | events
    name: str
    tasks: list[tuple[str, str]] = field(default_factory=list)  # (skill, task)

    def ref(self, task: str) -> str:
        return task_ref(self.kind_dir, self.name, task)


# ---------------------------------------------------------------------------------- D160 roots

_ROOT_KEYS = ("root", "rootKey", "canonicalKey")


def _drop_root_type(text: str, root: str) -> str:
    """types.yaml text without the root type's entry (and the comment lines right above it)."""
    lines = _lines(text)
    for i, line in enumerate(lines):
        m = re.match(rf"^(\s+){re.escape(root)}:(.*)$", line)
        if not m:
            continue
        indent = len(m.group(1))
        end = i + 1
        if not m.group(2).strip():  # block style: the more-indented lines belong to it
            while end < len(lines) and (
                not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > indent
            ):
                end += 1
        start = i
        while start > 0 and re.match(rf"^\s{{{indent}}}#", lines[start - 1]):
            start -= 1
        return "".join(lines[:start] + lines[end:])
    return text


def _strip_root_keys(text: str, root: str) -> str:
    """types.yaml text without `root`/`rootKey`/`canonicalKey` and without `parent: <root>`."""
    flow = r"(\[[^\]]*\]|\"[^\"]*\"|[^,}\s]+)"
    out = []
    for line in _lines(text):
        if "{" in line:
            for key in _ROOT_KEYS:
                line = re.sub(rf"(?<=[{{ ]){key}: {flow}, ", "", line)
                line = re.sub(rf", {key}: {flow}(?= *[,}}])", "", line)
            line = re.sub(rf"(?<=[{{ ])parent: {re.escape(root)}, ", "", line)
            line = re.sub(rf", parent: {re.escape(root)}(?= *[,}}])", "", line)
        elif re.match(rf"^\s+(?:{'|'.join(_ROOT_KEYS)}): ", line) or re.match(
            rf"^\s+parent: {re.escape(root)}\s*(#.*)?$", line
        ):
            continue
        out.append(line)
    return "".join(out)


def _types_without_root(doc: dict, root: str) -> dict:
    types = {}
    for name, d in (doc.get("types") or {}).items():
        if name == root:
            continue
        d = {k: v for k, v in d.items() if k not in _ROOT_KEYS}
        if d.get("parent") == root:
            del d["parent"]
        types[name] = d
    return {**doc, "types": types}


def _local_root_to_connection(text: str, root: str) -> str:
    """attributes/relationships text: the root type named in a `types: [..]` list (a type of
    this plugin, so bare) is now `connection`."""
    out = []
    for line in _lines(text):
        if re.search(r"\btypes:\s*\[", line):
            line = re.sub(rf"(?<![\w-]){re.escape(root)}(?![\w-])", "connection", line)
        out.append(line)
    return "".join(out)


def _applies_to_bare(text: str, platform: str, root: str) -> str:
    """front matter of a SKILL.md / knowledge / rule: `<platform>/<root>` is `<platform>`."""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---", 4)
    if end < 0:
        return text
    rx = re.compile(rf"(?<![\w./-]){re.escape(platform)}/{re.escape(root)}(?![\w/-])")
    lines = _lines(text[: end + 1])
    lines = [rx.sub(platform, ln) if re.search(r"types:|^\s*-\s", ln) else ln for ln in lines]
    return "".join(lines) + text[end + 1 :]


class _Converter:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.result = V2Result()
        self._tasks: dict[str, _TasksFile] = {}
        # skill -> paths (relative to the skill) that moved out and may be deleted when unused
        self._moved_out: dict[str, set[str]] = {}
        self._moved_tasks: dict[str, set[str]] = {}
        self._dirty: set[str] = set()
        self.root_type: tuple[str, str] | None = None  # (platform, the old root type's name)

    # -- plumbing -----------------------------------------------------------------------------

    def note(self, text: str) -> None:
        self.result.changed = True
        self.result.notes.append(text)

    def tasks_file(self, skill: str) -> _TasksFile:
        if skill not in self._tasks:
            path = self.root / "skills" / skill / "tasks.yaml"
            if not path.is_file():
                raise UpconvertError(f"skills/{skill}/tasks.yaml does not exist")
            self._tasks[skill] = _TasksFile(path, self.result)
        return self._tasks[skill]

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def copy_file(self, src: Path, dest: Path) -> None:
        if dest.exists():
            if dest.read_bytes() != src.read_bytes():
                self.result.warnings.append(
                    f"{dest.relative_to(self.root)} exists and differs from {src.relative_to(self.root)}; "
                    "kept the existing file"
                )
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    # -- moving a task ------------------------------------------------------------------------

    def move_tasks(self, target: _Target, dest: Path) -> None:
        by_skill: dict[str, list[str]] = {}
        for skill, task in target.tasks:
            by_skill.setdefault(skill, []).append(task)
        if len(by_skill) > 1:
            raise UpconvertError(
                f"{target.kind_dir}/{target.name}: tasks come from several skills "
                f"({', '.join(sorted(by_skill))}); not supported"
            )
        for skill, names in by_skill.items():
            tf = self.tasks_file(skill)
            skill_dir = self.root / "skills" / skill
            for task in names:
                if task not in tf.items:
                    raise UpconvertError(f"skills/{skill}/tasks.yaml has no task {task!r}")
            self.write(dest / "tasks.yaml", tf.render(names))
            for folder in ("scripts", "schemas"):
                for rel in sorted(tf.refs(names, folder)):
                    src = skill_dir / rel
                    if src.is_file():
                        self.copy_file(src, dest / rel)
                        self._moved_out.setdefault(skill, set()).add(rel)
                    else:
                        self.result.warnings.append(f"skills/{skill}: {rel} (task) does not exist")
            for rel in sorted(tf.refs(names, "schemas")):
                self._copy_schema_refs(skill_dir, dest, rel)
            for task in names:
                tests = skill_dir / "tests" / task
                if tests.is_dir():
                    shutil.copytree(tests, dest / "tests" / task, dirs_exist_ok=True)
                self._moved_tasks.setdefault(skill, set()).add(task)
                self.inject_compat(dest, tf.docs[task])
            if (skill_dir / "lib").is_dir():
                shutil.copytree(skill_dir / "lib", dest / "lib", dirs_exist_ok=True)
            for task in names:
                self.result.refs.setdefault(f"{skill}/{task}", target.ref(task))

    def _copy_schema_refs(self, skill_dir: Path, dest: Path, rel: str) -> None:
        """Files a copied schema `$ref`s by relative path come along."""
        src = skill_dir / rel
        try:
            doc = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for value in _strings(doc):
            if value.endswith(".json") and "://" not in value and not value.startswith("#"):
                sibling = (src.parent / value).resolve()
                inside = skill_dir.resolve()
                if sibling.is_file() and inside in sibling.parents:
                    r = sibling.relative_to(inside).as_posix()
                    if not (dest / r).exists():
                        self.copy_file(sibling, dest / r)
                        self._moved_out.setdefault(skill_dir.name, set()).add(r)

    def inject_compat(self, dest: Path, task_doc: dict) -> None:
        script = task_doc.get("script")
        rel = _rel(script, "scripts") if isinstance(script, str) else None
        if rel and rel.endswith(".py") and (dest / rel).is_file():
            inject_rw_compat(dest / rel)

    def finish_skills(self) -> None:
        for skill, tf in self._tasks.items():
            moved = self._moved_tasks.get(skill, set())
            if not moved:
                if skill in self._dirty:
                    tf.path.write_text(tf.render(list(tf.items)), encoding="utf-8")
                continue
            skill_dir = self.root / "skills" / skill
            left = [n for n in tf.items if n not in moved]
            if not left:
                shutil.rmtree(skill_dir)
                self.note(f"removed skills/{skill}/ (every task moved)")
                continue
            tf.path.write_text(tf.render(left), encoding="utf-8")
            kept = {rel for folder in ("scripts", "schemas") for rel in tf.refs(left, folder)}
            for rel in sorted(self._moved_out.get(skill, set()) - kept):
                (skill_dir / rel).unlink(missing_ok=True)
            for task in sorted(moved):
                shutil.rmtree(skill_dir / "tests" / task, ignore_errors=True)
            self.note(
                f"skills/{skill}/ keeps {', '.join(left)}; moved out {', '.join(sorted(moved))}"
            )

    # -- integration/ -------------------------------------------------------------------------

    def convert_integration(self) -> None:
        integ = self.root / "integration"
        if not integ.is_dir():
            return
        main = integ / "integration.yaml"
        if not main.is_file():
            raise UpconvertError("integration/ has no integration.yaml")
        doc = _load(main)
        if not isinstance(doc, dict) or not isinstance(doc.get("platform"), str):
            raise UpconvertError("integration/integration.yaml has no platform")
        platform = doc["platform"]
        entry = doc.get("entryPoints") or {}
        triggers = doc.get("triggers") or {}

        connector = _Target("connectors", platform)
        check_task = None
        if isinstance(entry.get("permissionCheck"), dict):
            skill, check_task = _split_ref(entry["permissionCheck"]["task"])
            connector.tasks.append((skill, check_task))
        c_dir = self.root / "connectors" / platform

        disc_files = {
            "types.yaml": "types.yaml",
            "facets.yaml": "attributes.yaml",
            "dependencies.yaml": "relationships.yaml",
        }
        discovery = _Target("discovery", platform)
        disc_entry = entry.get("discovery") if isinstance(entry.get("discovery"), dict) else None
        disc_task = None
        if disc_entry:
            skill, disc_task = _split_ref(disc_entry["task"])
            discovery.tasks.append((skill, disc_task))
        d_dir = self.root / "discovery" / platform
        has_discovery = bool(disc_entry) or any((integ / f).is_file() for f in disc_files)
        if has_discovery and not disc_entry:
            types_doc = _load(integ / "types.yaml") if (integ / "types.yaml").is_file() else {}
            types = (types_doc or {}).get("types") or {}
            only_root = (
                bool(types)
                and all(isinstance(t, dict) and t.get("root") is True for t in types.values())
                and not (integ / "facets.yaml").is_file()
                and not (integ / "dependencies.yaml").is_file()
            )
            if only_root:
                has_discovery = False
                self.note(
                    f"no discovery/{platform}/: no discover task and types.yaml holds only the "
                    "root type (the connection is the root, D160)"
                )
            else:
                self.result.warnings.append(
                    f"discovery/{platform}/ has types but no discover task (a connector may add "
                    "discovery later)"
                )

        if (integ / "types.yaml").is_file():
            roots = [
                n
                for n, d in ((_load(integ / "types.yaml") or {}).get("types") or {}).items()
                if isinstance(d, dict) and d.get("root") is True
            ]
            if roots:
                self.root_type = (platform, roots[0])

        # connector.yaml: today's integration.yaml minus platform/entryPoints/triggers
        out = []
        for key, chunk in _split_top_level(main.read_text(encoding="utf-8")):
            if key == "apiVersion":
                lead = "".join(ln for ln in _lines(chunk) if _is_filler(ln))
                out.append(f"{lead}apiVersion: {CONNECTOR_API}\n")
            elif key in ("platform", "triggers"):
                continue
            elif key == "entryPoints":
                if check_task:
                    out.append(f"check: {check_task}\n")
            else:
                out.append(chunk)
        self.write(c_dir / "connector.yaml", "".join(out))
        connector_text = "".join(out)
        if (integ / "auth").is_dir():
            shutil.copytree(integ / "auth", c_dir / "auth")
        self.note(f"integration/integration.yaml -> connectors/{platform}/connector.yaml")

        # discovery
        disc_text = ""
        if has_discovery:
            lines = [f"apiVersion: {DISCOVERY_API}\n", f"connector: {platform}\n"]
            if disc_entry:
                lines.append(f"task: {disc_task}\n")
                if "schedule" in disc_entry:
                    lines.append(f"schedule: {json.dumps(disc_entry['schedule'])}\n")
            else:
                lines.append("# no discover task: this folder only declares types\n")
            self.write(d_dir / "discovery.yaml", "".join(lines))
            for old, new in disc_files.items():
                if (integ / old).is_file():
                    text = (integ / old).read_text(encoding="utf-8")
                    if old == "types.yaml":
                        text = self.drop_root_type(platform, text)
                    elif self.root_type:
                        text = _local_root_to_connection(text, self.root_type[1])
                    if not text:
                        continue
                    disc_text += text
                    self.write(d_dir / new, text)
            self.note(f"integration/ types, facets, dependencies -> discovery/{platform}/")

        # events
        event_dirs: list[tuple[Path, str]] = []
        for trigger, block in triggers.items():
            folder = re.sub(r"[._\s]+", "-", f"{platform}-{trigger}").lower()
            target = _Target("events", folder)
            local = dict(block)
            for key in ("poll", "refetch", "parse"):
                if isinstance(block.get(key), str):
                    skill, task = _split_ref(block[key])
                    local[key] = task
                    if (skill, task) not in target.tasks:
                        target.tasks.append((skill, task))
            e_dir = self.root / "events" / folder
            self.write(e_dir / "event.yaml", self.event_yaml(platform, trigger, local))
            self.move_tasks(target, e_dir)
            event_dirs.append((e_dir, json.dumps(block)))
            self.note(f"triggers.{trigger} -> events/{folder}/")

        if connector.tasks:
            self.move_tasks(connector, c_dir)
        if discovery.tasks:
            self.move_tasks(discovery, d_dir)

        # integration/schemas: each file goes where it is referenced
        schemas = integ / "schemas"
        if schemas.is_dir():
            owners = {
                "connector": (c_dir, connector_text),
                "discovery": (d_dir, disc_text),
            }
            for n, (e_dir, text) in enumerate(event_dirs):
                owners[f"event{n}"] = (e_dir, text)
            files = {p.name for p in schemas.iterdir() if p.is_file()}
            placed: set[str] = set()
            for dest, text in owners.values():
                if not dest.exists():
                    continue
                for name in sorted(self._referenced(text, schemas, files)):
                    self.copy_file(schemas / name, dest / "schemas" / name)
                    placed.add(name)
            for name in sorted(files - placed):
                self.copy_file(schemas / name, c_dir / "schemas" / name)
                self.result.warnings.append(
                    f"integration/schemas/{name} is referenced by nothing; put in connectors/{platform}/schemas/"
                )
        shutil.rmtree(integ)
        self.note("removed integration/")
        cli = entry.get("cli") if isinstance(entry.get("cli"), dict) else None
        if cli:
            skill, task = _split_ref(cli["task"])
            self.tasks_file(skill).mark_explore(task)
            self._dirty.add(skill)
            self.note(f"skills/{skill}/{task}: entryPoints.cli -> explore: true")

    def drop_root_type(self, platform: str, text: str) -> str:
        """types.yaml text for discovery/: D160 -- no root type (the connection is the root), no
        `root`/`rootKey`/`canonicalKey`, no `parent: <root>`. "" when no type is left."""
        if not self.root_type:
            return text
        root = self.root_type[1]
        doc = yaml.safe_load(text) or {}
        expected = _types_without_root(doc, root)
        new = _strip_root_keys(_drop_root_type(text, root), root)
        try:
            same = (yaml.safe_load(new) or {}) == expected
        except yaml.YAMLError:
            same = False
        if not same:
            new = _dump(expected)
            self.result.warnings.append(
                "types.yaml could not be edited as text for D160; the file was re-dumped "
                "(comments lost)"
            )
        self.note(
            f"types.yaml: dropped root type {root!r} and root/rootKey/canonicalKey; types under "
            f"it now hang under {platform}/connection (D160)"
        )
        return new if expected["types"] else ""

    def rewrite_root_refs(self) -> None:
        """D160: appliesTo entries naming the old root type name the bare connector."""
        if not self.root_type:
            return
        platform, root = self.root_type
        for pattern in ("skills/*/SKILL.md", "knowledge/*.md", "rules/*.md"):
            for md in sorted(self.root.glob(pattern)):
                text = md.read_text(encoding="utf-8")
                new = _applies_to_bare(text, platform, root)
                if new != text:
                    md.write_text(new, encoding="utf-8")
                    self.note(
                        f"{md.relative_to(self.root)}: appliesTo {platform}/{root} -> {platform}"
                    )
        hits = sorted(
            str(path.relative_to(self.root))
            for path in self.root.rglob("*")
            if path.is_file()
            and ".git" not in path.relative_to(self.root).parts
            and path.suffix in (".py", ".yaml", ".yml", ".md", ".json", ".sh")
            and "canonicalKey" in path.read_text(encoding="utf-8", errors="replace")
        )
        if hits:
            self.result.warnings.append(
                "root.canonicalKey is gone (D160); rewrite by hand in: " + ", ".join(hits)
            )

    @staticmethod
    def _referenced(text: str, schemas: Path, files: set[str]) -> set[str]:
        found = {m.group(1) for m in re.finditer(r"schemas/([\w.\-]+\.json)", text)} & files
        queue = list(found)
        while queue:  # relative $refs between schema files
            name = queue.pop()
            try:
                doc = json.loads((schemas / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for value in _strings(doc):
                base = value.split("#", 1)[0].removeprefix("./")
                if base in files and base not in found:
                    found.add(base)
                    queue.append(base)
        return found

    def event_yaml(self, platform: str, trigger: str, block: dict) -> str:
        spec: Any = None
        try:
            events = importlib.import_module("runwhen_capability.events")
            spec = events.EventSpec.from_legacy(block)
        except ImportError:
            warning = (
                "runwhen_capability.events.EventSpec is not installed: events/*/event.yaml hold "
                "the legacy trigger block under `legacy:` (TODO: convert with EventSpec.from_legacy)"
            )
            if warning not in self.result.warnings:
                self.result.warnings.append(warning)
        if spec is not None:
            if hasattr(spec, "to_dict"):
                spec = spec.to_dict()
            elif hasattr(spec, "model_dump"):
                spec = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
            if not isinstance(spec, dict):
                raise UpconvertError(f"EventSpec.from_legacy returned {type(spec).__name__}")
            doc = {"apiVersion": EVENT_API, "connector": platform, "name": trigger}
            doc.update({k: v for k, v in spec.items() if k not in doc or k == "apiVersion"})
            return _dump(doc)
        head = (
            "# TODO: runwhen_capability.events was not available when this was converted; "
            "convert `legacy` with EventSpec.from_legacy\n"
        )
        doc = {
            "apiVersion": EVENT_API,
            "connector": platform,
            "name": trigger,
            "legacy": block,
        }
        return head + _dump(doc)

    # -- the rest -----------------------------------------------------------------------------

    def move_agents(self) -> None:
        agents = self.root / "agents"
        if agents.is_dir():
            dest = self.root / "templates" / "agents"
            dest.parent.mkdir(exist_ok=True)
            if dest.exists():
                raise UpconvertError("both agents/ and templates/agents/ exist")
            shutil.move(str(agents), str(dest))
            self.note("agents/ -> templates/agents/")

    def drop_roles(self) -> None:
        for md in sorted((self.root / "skills").glob("*/SKILL.md")):
            text = md.read_text(encoding="utf-8")
            new = drop_role(text)
            if new != text:
                md.write_text(new, encoding="utf-8")
                self.note(f"skills/{md.parent.name}/SKILL.md: dropped runwhen.role")

    def rewrite_refs(self) -> None:
        if not self.result.refs:
            return
        patterns = []
        for old, new in self.result.refs.items():
            skill, task = old.split("/", 1)
            patterns.append(
                (
                    re.compile(
                        rf"(?<![\w./-])((?:[\w-]+:)?){re.escape(skill)}/{re.escape(task)}(?![\w-])"
                    ),
                    new,
                )
            )
        for path in sorted(self.root.rglob("*")):
            parts = set(path.relative_to(self.root).parts)
            if (
                not path.is_file()
                or path.suffix not in (".yaml", ".yml", ".md", ".json")
                or parts & {"tests", "lib", "scripts", ".git"}
                or path.name == "CHANGELOG.md"
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            new_text = text
            for rx, new in patterns:
                new_text = rx.sub(lambda m, new=new: m.group(1) + new, new_text)
            if new_text != text:
                path.write_text(new_text, encoding="utf-8")
                self.note(f"rewrote task references in {path.relative_to(self.root)}")


def drop_role(text: str) -> str:
    """SKILL.md with `runwhen.role` removed from its front matter (text unchanged otherwise)."""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---", 4)
    if end < 0:
        return text
    lines = _lines(text[: end + 1])
    out: list[str] = []
    i = 0
    changed = False
    while i < len(lines):
        m = re.match(r"^(\s+)role:", lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        changed = True
        indent = len(m.group(1))
        i += 1
        while i < len(lines) and (
            (len(lines[i]) - len(lines[i].lstrip()) > indent and lines[i].strip())
            or re.match(rf"^\s{{{indent}}}- ", lines[i])
        ):
            i += 1
    if not changed:
        return text
    for n, line in enumerate(out):  # a `runwhen:` left with no children goes too
        if line.strip() == "runwhen:" and (
            n + 1 == len(out) or len(out[n + 1]) - len(out[n + 1].lstrip()) == 0
        ):
            del out[n]
            break
    return "".join(out) + text[end + 1 :]


def inject_rw_compat(script: Path) -> bool:
    """Put RW_COMPAT_BLOCK at the top of a moved Python script: after a shebang/encoding line,
    the module docstring and any `from __future__` imports, before every other import. Idempotent.
    Returns whether the file changed."""
    text = script.read_text(encoding="utf-8")
    if RW_COMPAT_MARKER in text:
        return False
    lines = _lines(text)
    at = 0
    while at < len(lines) and (
        lines[at].startswith("#!") or re.match(r"^#.*coding[:=]", lines[at]) and at < 2
    ):
        at += 1
    try:
        body = ast.parse(text).body
    except SyntaxError:
        body = []
    for node in body:
        is_doc = (
            node is body[0]
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )
        is_future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
        if is_doc or is_future:
            at = max(at, node.end_lineno or at)
        else:
            break
    sep = "" if at == 0 else "\n"
    lines[at:at] = [sep + RW_COMPAT_BLOCK + ("\n" if at < len(lines) else "")]
    script.write_text("".join(lines), encoding="utf-8")
    return True


def convert_in_place(root: Path) -> V2Result:
    """Convert the plugin at `root` to the v2 layout, in place."""
    conv = _Converter(Path(root))
    conv.convert_integration()
    conv.finish_skills()
    conv.move_agents()
    conv.drop_roles()
    conv.rewrite_refs()
    conv.rewrite_root_refs()
    return conv.result


def upconvert_to_v2_dir(src: Path, out: Path | None = None) -> V2Result:
    """Convert `src` to the v2 layout: into `out` (which must not exist or be empty), or in
    place when `out` is None. A failure leaves `src` untouched."""
    src = Path(src)
    if not src.is_dir():
        raise UpconvertError(f"{src} is not a directory")
    if not (src / "plugin.yaml").is_file():
        raise UpconvertError(f"{src} has no plugin.yaml")
    ignore = shutil.ignore_patterns(".git", "__pycache__", ".venv", "node_modules")
    if out is not None:
        out = Path(out)
        if out.exists() and any(out.iterdir()):
            raise UpconvertError(f"{out} already exists and is not empty")
        shutil.copytree(src, out, ignore=ignore, dirs_exist_ok=True)
        try:
            return convert_in_place(out)
        except Exception:
            shutil.rmtree(out, ignore_errors=True)
            raise
    work = Path(tempfile.mkdtemp(prefix=".v2-", dir=src.parent))
    try:
        shutil.copytree(src, work / "plugin", ignore=ignore)
        result = convert_in_place(work / "plugin")
        if result.changed:
            for child in src.iterdir():
                if child.name == ".git":
                    continue
                shutil.rmtree(
                    child
                ) if child.is_dir() and not child.is_symlink() else child.unlink()
            for child in (work / "plugin").iterdir():
                shutil.move(str(child), str(src / child.name))
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)
