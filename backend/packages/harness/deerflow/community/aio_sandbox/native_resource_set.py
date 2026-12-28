"""Bounded actual Docker graph correlation; no admission or destructive commands."""

import json
import logging
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace

from deerflow.spaces.docker import StorageHostUnqualified, storage_confined
from deerflow.spaces.native_create_evidence import _unique_object
from deerflow.spaces.native_resident_evidence import NativeResidentRecord
from deerflow.spaces.native_teardown_evidence import NativeMountlessTeardownRecord, NativeTeardownRecord, NativeTeardownResource

logger = logging.getLogger(__name__)
# Each read asks Docker twice and checks the daemon around both, and a failed check closes creation.
REMOVAL_PAUSE_SECONDS = 0.5


class NativeRemovalRunning(StorageHostUnqualified):
    """Docker's own removal of an original container has not ended yet."""


@dataclass(frozen=True)
class PairedResource:
    fact: NativeTeardownResource
    sandbox_id: str
    network_mode: str
    policy_digest: str | None


def _reply_shape(output):
    if not output.strip():
        return "empty"
    if len(output) > 65536:
        return "oversized"
    try:
        value = json.loads(output, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError, StorageHostUnqualified):
        return "invalid-json"
    if isinstance(value, list):
        return "empty-list" if not value else "nonempty-list"
    return "object" if isinstance(value, dict) else "scalar"


def _hex(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _name(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}", value) is not None


def _removing(entry):
    return (entry.get("State") or {}).get("Status") == "removing"


def _resident_snapshot(entry):
    """Exclude only observations that change without changing the container."""
    snapshot = {key: value for key, value in entry.items() if key != "ExecIDs"}
    if isinstance(snapshot.get("State"), dict):
        snapshot["State"] = {key: value for key, value in snapshot["State"].items() if key != "Health"}
    if isinstance(snapshot.get("Mounts"), list):
        try:
            snapshot["Mounts"] = sorted(snapshot["Mounts"], key=lambda mount: json.dumps(mount, sort_keys=True, separators=(",", ":"), allow_nan=False))
        except (TypeError, ValueError, RecursionError) as exc:
            raise StorageHostUnqualified("Resident mount snapshot is malformed") from exc
    return snapshot


class NativeResourceSet:
    """The caller retains its daemon and canonical lifecycle fences throughout IO."""

    def __init__(self, backend, *, guard=None):
        self.backend = backend
        self.guard = guard or (lambda: None)
        self.deadline = time.monotonic() + 30

    def inspect(self, kind, reference, *, guarded=False):
        """`guarded`: this reader's guard passed after its previous read, and nothing has happened since."""
        if kind not in ("container", "network") or not _name(reference):
            raise StorageHostUnqualified("Native resource inspection has invalid correlation")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise StorageHostUnqualified("Native resource graph exhausted its overall inspection budget")
        try:
            if not guarded:
                self.guard()
            result = self.backend._run(["docker", *(["network"] if kind == "network" else []), "inspect", reference], capture_output=True, text=True, timeout=min(15, remaining))
            self.guard()
            if time.monotonic() >= self.deadline:
                raise ValueError("Late graph inspection")
            if result.returncode:
                absent = (
                    ("Error: No such object: " + reference, "error: no such object: " + reference, "Error response from daemon: No such container: " + reference)
                    if kind == "container"
                    else ("Error: No such network: " + reference, "Error response from daemon: network " + reference + " not found")
                )
                if result.returncode == 1 and result.stdout.strip() in ("", "[]") and result.stderr.strip() in absent:
                    return None
                logger.warning(
                    "Native graph reply unqualified: kind=%s reference=%s returncode=%d stdout_shape=%s stderr_template=%s stdout_bytes=%d stderr_bytes=%d",
                    kind,
                    "id" if _hex(reference) else "name",
                    result.returncode,
                    _reply_shape(result.stdout),
                    "known-absence" if result.stderr.strip() in absent else "unknown",
                    len(result.stdout.encode("utf-8")),
                    len(result.stderr.encode("utf-8")),
                )
                raise ValueError("Unqualified resource absence")
            entries = json.loads(result.stdout, object_pairs_hook=_unique_object)
            if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
                raise ValueError("Ambiguous graph inspection")
            entry = entries[0]
            identity, name = entry.get("Id"), entry.get("Name")
            if kind == "container":
                if not isinstance(name, str) or not name.startswith("/"):
                    raise ValueError("Malformed container name")
                name = name[1:]
            if not _hex(identity) or not _name(name) or (identity != reference if _hex(reference) else name != reference):
                raise ValueError("Changed graph identity")
            return entry
        except Exception as exc:
            raise StorageHostUnqualified("Native graph inspection is unconfirmed") from exc

    def settled_container(self, identity, name, created, *, until, ended):
        """None when the original ID and name are gone, else the container as last read.

        Reads again only while Docker is removing it or the two reads crossed, and
        not past `until` or once `ended()`: the answer can still be `removing`.
        """
        while True:
            entry, named = self.inspect("container", identity), self.inspect("container", name)
            if entry is None and named is None:
                return None
            if any(value is not None and (value.get("Id") != identity or value.get("Name") != "/" + name or value.get("Created") != created) for value in (entry, named)):
                raise StorageHostUnqualified("Native graph member identity or original name changed")
            settled = entry is not None and named is not None and not _removing(entry) and not _removing(named)
            again = time.monotonic() + REMOVAL_PAUSE_SECONDS
            if settled or again > until:
                return entry or named
            while time.monotonic() < again:
                if ended():
                    return entry or named
                time.sleep(0.02)

    def _members(self, facts, **wait):
        """Every original in turn, each read between two passes of the guard; one pass serves both its neighbours."""
        entries = {}
        for kind, identity, name, created in facts:
            entries[(kind, identity)] = self._member(kind, identity, name, created, guarded=bool(entries), **wait)
        return entries

    def _member(self, kind, identity, name, created, *, until=None, ended=lambda: False, guarded=False):
        """The original as last read; past `until` (this reader's deadline by default) or once `ended()` it can still be `removing`."""
        until = self.deadline if until is None else min(until, self.deadline)
        expected_name = "/" + name if kind == "container" else name
        crossed = 0
        while True:
            entry, named = self.inspect(kind, identity, guarded=guarded), self.inspect(kind, name, guarded=True)
            guarded = False
            if entry is None and named is None:
                return None
            if any(value is not None and (value.get("Id") != identity or value.get("Name") != expected_name or value.get("Created") != created) for value in (entry, named)):
                raise StorageHostUnqualified("Native graph member identity or original name changed")
            # A stopped --rm container reads `removing` until the daemon finishes. One
            # that stays so is unqualified, so the record is kept.
            if kind == "container" and any(value is not None and _removing(value) for value in (entry, named)) and time.monotonic() < until and not ended():
                time.sleep(0.1)  # Somebody can be waiting for the slot of a removal that ends at once.
                continue
            if entry is not None and named is not None:
                return entry
            # Auto-removal can cross these reads. Recheck both original references
            # under this reader's existing deadline and lifecycle guards.
            crossed += 1
            if crossed == 2:
                raise StorageHostUnqualified("Native graph member identity or original name changed")

    def inventory_paired(self):
        """All-state immutable facts, including secondaries without a primary."""
        from deerflow.spaces.native_teardown_evidence import _timestamp

        result = []
        for kind in ("container", "network"):
            selectors = (
                ("label=deerflow.sandbox_id", "label=deerflow.role=network-proxy", "name=^/deer-flow-netproxy-")
                if kind == "container"
                else ("label=deerflow.sandbox_id", "label=deerflow.role=network", "label=deerflow.role=egress-network", "name=^deer-flow-sandbox-net-", "name=^deer-flow-sandbox-egress-")
            )
            identifiers = set()
            for selector in selectors:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise StorageHostUnqualified("Paired resource census exhausted its budget")
                command = ["docker", *(["ps", "--all", "--no-trunc"] if kind == "container" else ["network", "ls", "--no-trunc"]), "--filter", selector, "--format", "{{.ID}}"]
                self.guard()
                reply = self.backend._run(command, capture_output=True, text=True, timeout=min(15, remaining))
                self.guard()
                candidates = reply.stdout.splitlines()
                if reply.returncode or len(reply.stdout) > 65536 or len(candidates) > 512 or len(set(candidates)) != len(candidates) or any(not _hex(identifier) for identifier in candidates):
                    raise StorageHostUnqualified("Paired resource census is incomplete or unbounded")
                identifiers.update(candidates)
                if len(identifiers) > 512:
                    raise StorageHostUnqualified("Paired candidate union is unbounded")
            for identifier in sorted(identifiers):
                entry = self.inspect(kind, identifier)
                if entry is None:
                    raise StorageHostUnqualified("A listed paired resource disappeared during census")
                labels = entry.get("Config", {}).get("Labels") if kind == "container" else entry.get("Labels")
                if not isinstance(labels, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in labels.items()):
                    raise StorageHostUnqualified("Paired census has invalid labels")
                role = labels.get("deerflow.role")
                if kind == "container" and role in {"sandbox", "resident"}:
                    continue
                if role not in ({"network-proxy"} if kind == "container" else {"network", "egress-network"}):
                    raise StorageHostUnqualified("Paired census contains an unexplained resource role")
                sandbox_id, mode, digest = (labels.get(key) for key in ("deerflow.sandbox_id", "deerflow.network_mode", "deerflow.network_policy_digest"))
                if not isinstance(sandbox_id, str) or not 1 <= len(sandbox_id) <= 256 or any(ord(char) < 32 for char in sandbox_id) or mode not in {"blocked", "allowlist"} or not _hex(digest) or not _timestamp(entry.get("Created")):
                    raise StorageHostUnqualified("Paired census has unknown original policy or creation")
                fact = NativeTeardownResource(kind, role, identifier, entry["Name"].removeprefix("/"), entry["Created"])
                result.append(PairedResource(fact, sandbox_id, mode, digest))
        if time.monotonic() >= self.deadline:
            raise StorageHostUnqualified("Paired resource census arrived after its budget")
        return tuple(result)

    def qualify_resident_graph(self, primary, *, attachment_id, network_mode, policy_digest, resources):
        """Shared graph rules without inventing a chat owner or teardown permit."""
        record = SimpleNamespace(container_id=primary["Id"], sandbox_id=attachment_id, network_mode=network_mode, policy_digest=policy_digest, resources=resources)
        entries = {("container", primary["Id"]): self._member("container", primary["Id"], primary["Name"][1:], primary["Created"])}
        fresh = entries[("container", primary["Id"])]
        if fresh is None:
            raise StorageHostUnqualified("Resident primary disappeared during graph qualification")
        before, after = _resident_snapshot(primary), _resident_snapshot(fresh)
        if before != after:
            known = {
                "Id",
                "Name",
                "Created",
                "State",
                "RestartCount",
                "Config",
                "HostConfig",
                "Mounts",
                "NetworkSettings",
                "Image",
                "Driver",
                "GraphDriver",
                "Path",
                "Args",
                "Platform",
                "AppArmorProfile",
                "ProcessLabel",
                "MountLabel",
                "ResolvConfPath",
                "HostsPath",
                "LogPath",
                "HostnamePath",
            }
            fields = {key if key in known else "other" for key in before.keys() | after.keys() if key not in before or key not in after or before[key] != after[key]}
            logger.warning("Resident graph snapshot changed: fields=%s", ",".join(sorted(fields)))
            raise StorageHostUnqualified("Resident primary changed during graph qualification")
        for resource in resources:
            entries[(resource.kind, resource.identity)] = self._member(resource.kind, resource.identity, resource.name, resource.created_at)
            if entries[(resource.kind, resource.identity)] is None:
                raise StorageHostUnqualified("Resident paired graph is incomplete")
        self._paired_graph(record, entries, fresh)

    def qualify_resident_record(self, record):
        """Inspect original actorless members and mounts, including partial cleanup."""
        from hashlib import sha256

        from deerflow.spaces.docker import ATTACHMENT_LABEL, HOST_LABEL

        if not isinstance(record, NativeResidentRecord) or NativeResidentRecord.parse(record.document(), record.id) != record:
            raise StorageHostUnqualified("Resident graph lacks its exact original record")
        entries = self._members([("container", record.container_id, record.name, record.created_at), *((member.kind, member.identity, member.name, member.created_at) for member in record.resources)])
        primary = entries[("container", record.container_id)]
        if primary is not None:
            labels = primary.get("Config", {}).get("Labels")
            prefix = "hartmesh.storage.space."
            expected = {ATTACHMENT_LABEL: record.attachment_id, HOST_LABEL: record.daemon_id, "deerflow.role": "resident", **{prefix + slot: "1" for slot in record.slots}}
            readonly = {"hartmesh.storage.readonly." + sha256(root.destination.encode("utf-8")).hexdigest()[:16]: root.revision for root in record.roots if root.revision is not None}
            expected.update(readonly)
            if record.network_mode != "open":
                expected.update({"deerflow.sandbox_id": record.attachment_id, "deerflow.network_mode": record.network_mode, "deerflow.network_policy_digest": record.policy_digest})
            if (
                not isinstance(labels, dict)
                or any(not isinstance(key, str) or not isinstance(value, str) for key, value in labels.items())
                or any(labels.get(key) != value for key, value in expected.items())
                or {key for key in labels if key.startswith(prefix)} != {prefix + slot for slot in record.slots}
                or {key for key in labels if key.startswith("hartmesh.storage.readonly.")} != set(readonly)
                or any(key in labels for key in ("deerflow.owner_user_id", "deerflow.thread_id", "hartmesh.chat.storage"))
                or (record.network_mode == "open" and (labels.get("deerflow.network_mode") not in (None, "open") or labels.get("deerflow.network_policy_digest") is not None))
            ):
                raise StorageHostUnqualified("Resident original writer attribution changed")
            mounts = primary.get("Mounts")
            if (
                not isinstance(mounts, list)
                or len(mounts) > 256
                or any(
                    not isinstance(mount, dict)
                    or mount.get("Type") != "bind"
                    or mount.get("Propagation") != "rprivate"
                    or type(mount.get("RW")) is not bool
                    or not isinstance(mount.get("Source"), str)
                    or not isinstance(mount.get("Destination"), str)
                    for mount in mounts
                )
            ):
                raise StorageHostUnqualified("Resident original mount facts are unknown")
            actual = tuple(sorted((mount["Source"], mount["Destination"], mount["RW"]) for mount in mounts))
            if actual != record.mounts:
                raise StorageHostUnqualified("Resident original mount projection changed")
            config = primary.get("HostConfig")
            ports = primary.get("NetworkSettings", {}).get("Ports")
            if not isinstance(config, dict) or config.get("PortBindings") not in (None, {}) or not isinstance(ports, dict) or any(value for value in ports.values()):
                raise StorageHostUnqualified("Resident primary publishes a host port")
            target = config.get("NetworkMode")
            equivalent_bridge = record.network_target == "bridge" and target == "default"
            if target != record.network_target and not equivalent_bridge:
                raise StorageHostUnqualified("Resident original network target changed")
            self._state(primary)
            if record.shared_network is not None:
                shared = record.shared_network
                network = self._member("network", shared.identity, shared.name, shared.created_at)
                if network is None:
                    raise StorageHostUnqualified("Resident original shared network is absent")
                normalized = {**primary, "HostConfig": {**config, "NetworkMode": "bridge" if equivalent_bridge else target}}
                self._links(normalized, {shared.name: shared.identity}, {shared.identity: network})
        topology = SimpleNamespace(container_id=record.container_id, sandbox_id=record.attachment_id, network_mode=record.network_mode, policy_digest=record.policy_digest, resources=record.resources)
        self._paired_graph(topology, entries, primary)
        return entries

    def prove_resident_absent(self, record):
        return all(entry is None for entry in self.qualify_resident_record(record).values())

    @staticmethod
    def _labels(entry, record, role, *, container=False):
        labels = entry.get("Config", {}).get("Labels") if container else entry.get("Labels")
        expected = {"deerflow.sandbox_id": record.sandbox_id, "deerflow.role": role, "deerflow.network_mode": record.network_mode}
        if record.policy_digest is not None:
            expected["deerflow.network_policy_digest"] = record.policy_digest
        if not isinstance(labels, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in labels.items()) or any(labels.get(key) != value for key, value in expected.items()):
            raise StorageHostUnqualified("Native graph attribution differs from its original policy")
        if role != "sandbox" and any(key.startswith("hartmesh.storage.space.") or key in ("hartmesh.chat.storage", "deerflow.owner_user_id", "deerflow.thread_id") for key in labels):
            raise StorageHostUnqualified("Paired resource unexpectedly carries storage writer attribution")
        return labels

    @staticmethod
    def _state(entry):
        state = entry.get("State")
        if not isinstance(state, dict) or type(state.get("Running")) is not bool or state.get("Status") not in ("created", "running", "exited", "dead") or state["Running"] != (state["Status"] == "running"):
            raise StorageHostUnqualified("Native graph has an unknown container state")
        return state["Running"]

    @staticmethod
    def _endpoints(entry):
        values = entry.get("Containers")
        if not isinstance(values, dict) or len(values) > 256 or any(not _hex(identity) or not isinstance(value, dict) or not _name(value.get("Name")) or not _hex(value.get("EndpointID")) for identity, value in values.items()):
            raise StorageHostUnqualified("Native network has unqualified endpoints")
        return values

    def _links(self, entry, expected, networks):
        running = self._state(entry)
        links = entry.get("NetworkSettings", {}).get("Networks")
        if not isinstance(links, dict) or set(links) != set(expected) or entry.get("HostConfig", {}).get("NetworkMode") not in {*expected, *expected.values()}:
            raise StorageHostUnqualified("Native container has undeclared network membership")
        for name, identity in expected.items():
            network = networks.get(identity)
            link = links[name]
            if network is None or not isinstance(link, dict) or link.get("NetworkID") not in ((identity,) if running else (identity, "")):
                raise StorageHostUnqualified("Native endpoint has no exact original network identity")
            endpoint = self._endpoints(network).get(entry["Id"])
            if endpoint is None:
                if running or link.get("EndpointID") not in (None, ""):
                    raise StorageHostUnqualified("Native container is missing its actual network endpoint")
            elif endpoint.get("Name") != entry["Name"][1:] or not _hex(link.get("EndpointID")) or endpoint.get("EndpointID") != link["EndpointID"]:
                raise StorageHostUnqualified("Native endpoint identity or name changed")

    def _graph(self, record, entries):
        primary = entries[("container", record.container_id)]
        if primary is not None:
            labels = self._labels(primary, record, "sandbox", container=True)
            prefix = "hartmesh.storage.space."
            slots = {key[len(prefix) :] for key in labels if key.startswith(prefix)}
            if (
                labels.get("deerflow.owner_user_id") != record.owner_id
                or labels.get("deerflow.thread_id") != record.thread_id
                or labels.get("hartmesh.chat.storage") != "on"
                or slots != set(record.slots)
                or any(labels[prefix + slot] != "1" for slot in record.slots)
            ):
                raise StorageHostUnqualified("Native primary writer correlation changed")
            self._state(primary)
        self._paired_graph(record, entries, primary)

    def _paired_graph(self, record, entries, primary):
        if record.network_mode == "open":
            return
        resources = {item.role: item for item in record.resources}
        proxy_fact, internal_fact, egress_fact = (resources[role] for role in ("network-proxy", "network", "egress-network"))
        proxy = entries[("container", proxy_fact.identity)]
        networks = {item.identity: entries[("network", item.identity)] for item in (internal_fact, egress_fact)}
        for fact in (internal_fact, egress_fact):
            network = networks[fact.identity]
            if network is None:
                continue
            self._labels(network, record, fact.role)
            internal = fact.role == "network"
            options = network.get("Options")
            if network.get("Driver") != "bridge" or type(network.get("Internal")) is not bool or network["Internal"] is not internal or not isinstance(options, dict):
                raise StorageHostUnqualified("Native network isolation changed")
            required = {"com.docker.network.bridge.gateway_mode_ipv4": "isolated", "com.docker.network.bridge.gateway_mode_ipv6": "isolated"} if internal else {"com.docker.network.bridge.enable_icc": "false"}
            if any(options.get(key) != value for key, value in required.items()):
                raise StorageHostUnqualified("Native network isolation options changed")
            allowed = {record.container_id} if internal and primary is not None else set()
            if proxy is not None:
                allowed.add(proxy_fact.identity)
            if set(self._endpoints(network)) - allowed:
                raise StorageHostUnqualified("Native network contains a foreign or absent member")
        if primary is not None:
            self._links(primary, {internal_fact.name: internal_fact.identity}, networks)
        if proxy is not None:
            self._labels(proxy, record, "network-proxy", container=True)
            self._require_no_host_mount(proxy)
            self._links(proxy, {internal_fact.name: internal_fact.identity, egress_fact.name: egress_fact.identity}, networks)

    @staticmethod
    def _require_no_host_mount(proxy):
        mounts = proxy.get("Mounts")
        if not isinstance(mounts, list) or any(not isinstance(mount, dict) or mount.get("Type") != "tmpfs" or mount.get("Source") not in (None, "") for mount in mounts):
            raise StorageHostUnqualified("Native relay has a host storage mount")

    def require_no_writer(self, items):
        """Refuse a relay or network with no primary and no record that could hold storage.

        A failed start, a crash or a hard reboot leaves such a set. A relay and its
        networks carry no storage by construction, so a host mount, storage
        attribution, a relay with more reach than ``storage_confined`` allows or a
        running member other than its own relay is a writer the census cannot account
        for. This reads the set the product builds. It proves nothing against someone
        holding the Docker socket, who can start a container this census never lists.
        """
        relays = {}
        for item in items:
            if item.fact.kind == "container":
                relays.setdefault(item.sandbox_id, set()).add(item.fact.identity)
        for item in items:
            container = item.fact.kind == "container"
            entry = self.inspect(item.fact.kind, item.fact.identity)
            if entry is None:
                continue
            self._labels(entry, item, item.fact.role, container=container)
            if container:
                self._require_no_host_mount(entry)
                if not storage_confined(entry.get("HostConfig") or {}):
                    raise StorageHostUnqualified("Native relay is not confined as built")
            elif set(self._endpoints(entry)) - relays.get(item.sandbox_id, set()):
                raise StorageHostUnqualified("Native network contains a foreign or absent member")

    def capture(self, primary, actual):
        """Fresh complete graph only; never derive members from current configuration."""
        try:
            links = primary["NetworkSettings"]["Networks"]
            if not isinstance(links, dict) or len(links) != 1:
                raise ValueError("Primary has no single restricted network")
            internal_name = next(iter(links))
            internal = self.inspect("network", internal_name)
            if internal is None:
                raise ValueError("Missing actual internal network")
            candidates = set(self._endpoints(internal)) - {actual.container_id}
            if len(candidates) != 1:
                raise ValueError("Missing or ambiguous actual relay")
            proxy = self.inspect("container", next(iter(candidates)))
            proxy_links = proxy["NetworkSettings"]["Networks"]
            if not isinstance(proxy_links, dict) or len(proxy_links) != 2 or internal_name not in proxy_links:
                raise ValueError("Relay has no exact paired membership")
            egress_name = next(iter(set(proxy_links) - {internal_name}))
            egress = self.inspect("network", egress_name)
            resources = tuple(
                NativeTeardownResource(kind, role, entry["Id"], entry["Name"].removeprefix("/"), entry["Created"])
                for kind, role, entry in (("container", "network-proxy", proxy), ("network", "network", internal), ("network", "egress-network", egress))
            )
            digest = primary["Config"]["Labels"].get("deerflow.network_policy_digest")
            record_type = NativeTeardownRecord if actual.slots else NativeMountlessTeardownRecord
            record = record_type("0" * 32, actual.daemon_id, *actual.owner, actual.sandbox_id, actual.slots, None, actual.container_id, actual.container_name, actual.created_at, actual.network_mode, digest, resources)
            if any(entry is None for entry in self.qualify(record).values()):
                raise StorageHostUnqualified("Fresh native capture requires every actual graph member")
            return digest, resources
        except Exception as exc:
            raise StorageHostUnqualified("Native restricted resource set is incomplete or unqualified") from exc

    def qualify(self, record, *, after_stop=False):
        """How long a container may still read `removing` is the caller's rule; see `native_removal_wait`."""
        from .native_removal_wait import allowed_wait

        if not isinstance(record, NativeTeardownRecord) or NativeTeardownRecord.parse(record.document(), record.id) != record:
            raise StorageHostUnqualified("Native graph lacks exact original teardown correlation")
        until, ended = allowed_wait(after_stop=after_stop)
        facts = [("container", record.container_id, record.name, record.created_at), *((member.kind, member.identity, member.name, member.created_at) for member in record.resources)]
        entries = self._members(facts, until=until, ended=ended)
        for (kind, _identity), entry in entries.items():
            if kind == "container" and entry is not None and _removing(entry):
                logger.warning("Native container of %s is still present: removing", record.sandbox_id)
                raise NativeRemovalRunning("Docker is still removing a container of this native graph")
        self._graph(record, entries)
        return entries

    def prove_absent(self, record):
        # Inspect every original ID AND name, even when the primary is absent.
        entries = self.qualify(record)
        return all(entry is None for entry in entries.values())
