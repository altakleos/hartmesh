"""The rules and host commands of the in-place upgrade rehearsal.

Nothing here needs Docker, a network or the live acceptance module, so the
ordinary suite can import it. The hosted module ``test_compose_upgrade_rehearsal``
drives the product through its routes; this module holds what that module
compares, the commands it gives the host for the data disk, and the final check
the workflow runs on the evidence (``python -m _compose_upgrade_rehearsal``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

PHASE_TESTS = (
    "test_phase_1_install_the_older_release_and_create_its_data",
    "test_phase_2_copy_the_data_disk_and_start_the_candidate",
    "test_phase_3_existing_data_works_on_the_candidate",
    "test_phase_4_the_way_back_restores_the_older_release",
)
WAY_BACK_CHOICES = ("bundle", "snapshot")
DATA_DIR = Path("/srv/hartmesh")
# Three people, three assistants, two employees and the company's space: the plan the workflow's .env writes.
SPACE_COUNT = 9
RELEASE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+\+hartmesh\.[0-9]+")
IMAGE_PATTERNS = {component: re.compile(rf"ghcr\.io/altakleos/hartmesh-{component}@sha256:[0-9a-f]{{64}}") for component in ("backend", "frontend")}
# Two commands, because Docker ANDs filters of different keys and ORs the values of one key.
HOLDER_NAME_FILTERS = ("name=hartmesh-space-", "name=deer-flow-sandbox-", "name=deer-flow-netproxy-")
HOLDER_LABEL_FILTER = "label=hartmesh.storage.probe"


def bundle_images(images_txt: str) -> dict[str, str]:
    """The backend and frontend digests a bundle pins, each named exactly once."""
    found = {}
    for component, pattern in IMAGE_PATTERNS.items():
        matches = [line.strip() for line in images_txt.splitlines() if pattern.fullmatch(line.strip())]
        if len(matches) != 1:
            raise ValueError(f"a bundle pins {len(matches)} {component} images; expected one")
        found[component] = matches[0]
    return found


def run_on_host(command: Sequence[str], *, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    result = subprocess.run(list(command), capture_output=True, text=True, timeout=timeout)
    if check and result.returncode != 0:
        raise AssertionError(f"host command failed ({result.returncode}): {list(command)[:6]}\n{(result.stderr or result.stdout)[-4000:]}")
    return result


def mounts_below(targets: str, directory: Path) -> list[str]:
    """The mount points of a ``findmnt -rn -o TARGET`` listing that lie under *directory*."""
    prefix = directory.as_posix().rstrip("/") + "/"
    return [line.strip() for line in targets.splitlines() if line.strip().startswith(prefix)]


def quiesce_problems(document: Mapping, *, spaces: int = SPACE_COUNT) -> list[str]:
    problems = []
    if document.get("command") != "quiesce" or document.get("returncode") != 0:
        problems.append(f"quiesce did not succeed: command={document.get('command')!r} returncode={document.get('returncode')!r}")
    if len(document.get("unmounted") or []) != spaces:
        problems.append(f"quiesce unmounted {len(document.get('unmounted') or [])} Spaces; the plan has {spaces}")
    if document.get("busy") or document.get("holders"):
        problems.append(f"quiesce left busy={document.get('busy')!r} holders={document.get('holders')!r}")
    return problems


class DataDisk:
    """The data disk: an ext4 image mounted shared at the data directory.

    A platform snapshot of the whole disk is the backup of record. The hosted
    stand-in is a copy of the unmounted image, taken after the Spaces are
    quiesced. Only the outer image is copied sparsely; the Space images inside
    it stay fully allocated, as the Space verification requires.
    """

    def __init__(self, image: Path, copy: Path, directory: Path = DATA_DIR, *, run: Callable[..., subprocess.CompletedProcess] = run_on_host):
        self.image, self.copy, self.directory, self.run = Path(image), Path(copy), Path(directory), run

    def mounted(self) -> bool:
        return self.run(["findmnt", "-rn", "--mountpoint", str(self.directory), "-o", "TARGET"], check=False).returncode == 0

    def mount(self) -> None:
        self.run(["sudo", "mount", "-o", "loop,noatime", str(self.image), str(self.directory)])
        self.run(["sudo", "mount", "--make-shared", str(self.directory)])
        facts = self.run(["findmnt", "-no", "FSTYPE,PROPAGATION", "--target", str(self.directory)]).stdout.split()
        assert facts == ["ext4", "shared"], f"the data disk must be shared ext4, found {facts}"

    def unmount(self) -> None:
        nested = mounts_below(self.run(["findmnt", "-rn", "-o", "TARGET"]).stdout, self.directory)
        assert not nested, f"quiesce the Spaces before the disk leaves: still mounted {nested}"
        self.run(["sync"])
        self.run(["sudo", "umount", str(self.directory)])

    def check_clean(self, image: Path) -> None:
        self.run(["sudo", "e2fsck", "-fn", str(image)])

    def _same_size(self, source: Path, target: Path) -> None:
        sizes = [self.run(["stat", "-c", "%s", str(path)]).stdout.strip() for path in (source, target)]
        assert sizes[0] == sizes[1], f"the disk copy has another size: {sizes}"

    def snapshot(self) -> None:
        """Copy the unmounted disk, then mount it again."""
        assert self.mounted(), "the data disk is not mounted"
        try:
            self.unmount()
            self.check_clean(self.image)
            self.run(["sudo", "cp", "--sparse=always", "--", str(self.image), str(self.copy)])
            self._same_size(self.image, self.copy)
        finally:
            if not self.mounted():
                self.mount()

    def restore(self) -> None:
        """Replace the disk with the copy taken by :meth:`snapshot`, then mount it."""
        self.run(["test", "-f", str(self.copy)])
        try:
            if self.mounted():
                self.unmount()
            self.run(["sudo", "cp", "--sparse=always", "--", str(self.copy), str(self.image)])
            self._same_size(self.copy, self.image)
            self.check_clean(self.image)
        finally:
            if not self.mounted():
                self.mount()


# Observed when `ai list` runs, not stored: a restored disk has no reason to bring them back.
RUNTIME_INSTANCE_FIELDS = ("workspace", "runs_in_flight", "execution", "execution_reason")
RUNTIME_SPACE_FIELDS = ("used_bytes",)
IDENTITY_FIELDS = ("id", "name", "custody", "kind", "status", "created_at", "owner_id")


def stored_agents(document: Mapping) -> list[dict]:
    """The AI agents of an ``ai list`` document without the runtime observations."""
    agents = []
    for instance in document["instances"]:
        agent = {key: value for key, value in instance.items() if key not in RUNTIME_INSTANCE_FIELDS}
        if isinstance(agent.get("space"), dict):
            agent["space"] = {key: value for key, value in agent["space"].items() if key not in RUNTIME_SPACE_FIELDS}
        agents.append(agent)
    return agents


def agent_identities(document: Mapping) -> list[dict]:
    """What an upgrade must not change about an agent: who it is, who has it, which Space it owns."""
    identities = []
    for instance in document["instances"]:
        space = instance.get("space") or {}
        identities.append({**{field: instance[field] for field in IDENTITY_FIELDS}, "supervisor": instance["supervisor"]["id"], "space_id": space.get("space_id"), "slot_id": space.get("slot_id")})
    return identities


RECEIPT_FIELDS = ("run_id", "path", "size", "modified", "available")


def receipts(files: Sequence[Mapping]) -> list[dict]:
    return sorted(({field: item[field] for field in RECEIPT_FIELDS} for item in files), key=lambda item: (item["run_id"], item["path"]))


def receipt_problems(saved: Sequence[Mapping], files: Sequence[Mapping], *, exact: bool) -> list[str]:
    """Each saved presented-file receipt must still be listed, unchanged and available.

    The scripted model writes the same bytes at the same path in every run, so
    the bytes cannot tell a rewritten file from an untouched one; the size and
    modification time of the stored file can. *exact* also refuses a receipt
    that was not saved, which a restored snapshot must not hold.
    """
    current = {(item["run_id"], item["path"]): item for item in receipts(files)}
    problems = []
    for item in saved:
        found = current.get((item["run_id"], item["path"]))
        if found is None:
            problems.append(f"run {item['run_id']} no longer lists {item['path']}")
        elif found != dict(item):
            problems.append(f"run {item['run_id']} {item['path']} changed: {dict(item)} -> {found}")
    if exact:
        extra = set(current) - {(item["run_id"], item["path"]) for item in saved}
        problems.extend(f"run {run_id} lists {path}, which the saved state never held" for run_id, path in sorted(extra))
    return problems


def message_digest(message: Mapping) -> str:
    return hashlib.sha256(json.dumps([message.get("type"), message.get("content")], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def message_problems(saved: Sequence[str], current: Sequence[str], *, exact: bool) -> list[str]:
    """The saved conversation must be the start of the stored one, or all of it when *exact*."""
    if exact and list(current) != list(saved):
        return [f"the conversation holds {len(current)} messages; the saved state held {len(saved)}"]
    if list(current[: len(saved)]) != list(saved):
        return [f"the conversation no longer begins with its {len(saved)} saved messages (holds {len(current)})"]
    return []


HOME_FILES = ("uploads/input.txt", "outputs/acceptance.txt")


def observation_gaps(observed: Mapping) -> list[str]:
    """What an observation fails to show; an empty one must not pass for an unchanged one."""
    gaps = []
    if not observed["conversations"] or not observed["homes"]:
        gaps.append("the observation holds no conversation or no agent")
    for label, conversation in observed["conversations"].items():
        if not conversation["messages"]:
            gaps.append(f"{label}: the conversation holds no message")
        if not conversation["artifacts"]:
            gaps.append(f"{label}: the thread state stores no link to a presented file")
        if not conversation["receipts"]:
            gaps.append(f"{label}: no presented file is listed")
        for item in conversation["receipts"]:
            if item["available"] is not True or not isinstance(item["size"], int) or item["size"] <= 0 or not isinstance(item["modified"], int | float) or item["modified"] <= 0:
                gaps.append(f"{label}: run {item['run_id']} presents {item['path']} without an available file, a size and a time")
            if item["path"] not in conversation["links"]:
                gaps.append(f"{label}: no link serves {item['path']}")
    for label, files in observed["homes"].items():
        gaps += [f"{label} Home: {path} is not stored" for path in HOME_FILES if not files.get(path)]
    return gaps


def observation_problems(saved: Mapping, observed: Mapping, *, exact: bool) -> list[str]:
    """Compare what the product shows now with an earlier observation of the same data.

    An observation holds, for every conversation, the digests of its messages,
    the stored links to presented files with the SHA-256 of what each link
    serves, and the presented-file receipts; and, for every agent, the SHA-256
    of the files stored in its Home. Later runs only add to it, so with
    *exact* false the saved state must be contained in the observed one.
    """
    problems = []
    if set(saved["conversations"]) != set(observed["conversations"]) or set(saved["homes"]) != set(observed["homes"]):
        return ["the conversations or agents differ from the saved observation"]
    for label, before in saved["conversations"].items():
        now = observed["conversations"][label]
        problems += [f"{label}: {problem}" for problem in message_problems(before["messages"], now["messages"], exact=exact)]
        problems += [f"{label}: {problem}" for problem in receipt_problems(before["receipts"], now["receipts"], exact=exact)]
        missing = [path for path in before["artifacts"] if path not in now["artifacts"]]
        problems += [f"{label}: the stored link {path} is gone from the conversation" for path in missing]
        problems += [f"{label}: {path} serves another file ({now['links'].get(path)} is not {digest})" for path, digest in before["links"].items() if now["links"].get(path) != digest]
    for label, before in saved["homes"].items():
        now = observed["homes"][label]
        problems += [f"{label} Home: {path} holds another file ({now.get(path)} is not {digest})" for path, digest in before.items() if now.get(path) != digest]
    return problems


def fstab_block(text: str) -> str:
    """The lines the storage-init one-shot keeps in the host's fstab."""
    block, inside = [], False
    for line in text.splitlines():
        if line == "# hartmesh-storage begin":
            inside = True
        if inside:
            block.append(line)
        if line == "# hartmesh-storage end":
            break
    return "\n".join(block)


class NotApplicable(Exception):
    """An upgrade check that concerns another pair of releases."""


def run_upgrade_checks(table: Mapping[str, Callable], context) -> dict[str, str]:
    """Run each named check, naming the one that fails; a check may decline with NotApplicable."""
    outcome = {}
    for name, check in table.items():
        try:
            check(context)
        except NotApplicable:
            outcome[name] = "not-applicable"
        except AssertionError as error:
            raise AssertionError(f"upgrade check {name!r} failed: {error}") from error
        else:
            outcome[name] = "passed"
    return outcome


class Evidence:
    """The one JSON document of the rehearsal, written again after every step."""

    def __init__(self, path: Path, **facts):
        self.path = Path(path)
        self.document = {"schema": 1, "complete": False, "phases": {}, **facts}

    def phase(self, number: int) -> dict:
        return self.document["phases"].setdefault(str(number), {"passed": False})

    def save(self) -> None:
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(self.document, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)


def junit_problems(xml_text: str) -> list[str]:
    tree = ET.fromstring(xml_text)
    names = [case.get("name") for case in tree.iter("testcase")]
    problems = []
    if names != list(PHASE_TESTS):
        problems.append(f"the rehearsal ran {names}; expected {list(PHASE_TESTS)}")
    for outcome in ("skipped", "failure", "error"):
        if any(True for _ in tree.iter(outcome)):
            problems.append(f"a rehearsal phase reported {outcome}")
    return problems


def document_problems(document: Mapping, *, way_back: str) -> list[str]:
    problems = []
    if document.get("schema") != 1 or document.get("complete") is not True:
        problems.append("the evidence document is not complete")
    if document.get("way_back") != way_back:
        problems.append(f"the evidence is for way_back={document.get('way_back')!r}, not {way_back!r}")
    phases = document.get("phases") or {}
    if sorted(phases) != ["1", "2", "3", "4"] or not all(phase.get("passed") is True for phase in phases.values()):
        problems.append("not every phase is recorded as passed")
    unfinished = [name for name, outcome in (document.get("checks") or {}).items() if outcome not in ("passed", "not-applicable")]
    if unfinished:
        problems.append(f"upgrade checks without an outcome: {unfinished}")
    return problems


def main(argv: Sequence[str]) -> int:
    """``junit PATH`` or ``document PATH WAY_BACK``: print every problem; exit 1 if any."""
    if len(argv) == 2 and argv[0] == "junit":
        problems = junit_problems(Path(argv[1]).read_text(encoding="utf-8"))
    elif len(argv) == 3 and argv[0] == "document" and argv[2] in WAY_BACK_CHOICES:
        problems = document_problems(json.loads(Path(argv[1]).read_text(encoding="utf-8")), way_back=argv[2])
    else:
        print("usage: _compose_upgrade_rehearsal junit PATH | document PATH bundle|snapshot", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
