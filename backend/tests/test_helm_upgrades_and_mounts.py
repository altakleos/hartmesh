"""Helm storage upgrades, skill mounts and published ingress ports."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import unquote, urlsplit

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART = REPO_ROOT / "deploy" / "helm" / "deer-flow"
NOTES = CHART / "templates" / "NOTES.txt"


def _render_chart(*settings: str, release: str = "deer-flow", helm_args: tuple[str, ...] = ()) -> list[dict]:
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm is unavailable")
    command = [helm, "template", release, str(CHART), *helm_args]
    for setting in settings:
        command.extend(["--set", setting])
    rendered = subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8").stdout
    return [document for document in yaml.safe_load_all(rendered) if isinstance(document, dict)]


def _by_kind(documents: list[dict], kind: str, name_suffix: str) -> dict:
    return next(document for document in documents if document.get("kind") == kind and document.get("metadata", {}).get("name", "").endswith(name_suffix))


def _env(container: dict) -> dict[str, dict]:
    return {entry["name"]: entry for entry in container.get("env", [])}


def _container(documents: list[dict], workload_suffix: str, container_name: str | None = None) -> dict:
    if container_name is None:
        workload = next(document for document in documents if document.get("kind") in {"Deployment", "StatefulSet"} and document["metadata"]["name"].endswith(f"-{workload_suffix}"))
        target = workload_suffix
    else:
        workload = _by_kind(documents, "Deployment", workload_suffix)
        target = container_name
    return next(container for container in workload["spec"]["template"]["spec"]["containers"] if container["name"] == target)


def _secret_ref(container: dict, env_name: str) -> dict:
    return _env(container)[env_name]["valueFrom"]["secretKeyRef"]


@pytest.mark.parametrize(("component", "url_env"), [("postgres", "DATABASE_URL"), ("redis", "DEER_FLOW_STREAM_BRIDGE_REDIS_URL")])
def test_bundled_names_fit_generated_pod_fields_and_match_connection_urls(component: str, url_env: str) -> None:
    suffix = f"-deer-flow-{component}"
    boundary = "a" * (52 - len(suffix))
    service_boundary = "a" * (63 - len(suffix))
    longest = "a" * 53
    same_prefix = longest[:-1] + "b"
    names = {}
    for release in (boundary, boundary + "a", service_boundary, longest, same_prefix, "company.dev", "1team", "company-dev"):
        documents = _render_chart(release=release)
        resources = {doc["kind"]: doc for doc in documents if doc["metadata"].get("labels", {}).get("app.kubernetes.io/component") == component}
        name = resources["Service"]["metadata"]["name"]
        assert len(name) <= 63, name
        assert re.fullmatch(r"[a-z]([-a-z0-9]*[a-z0-9])?", name)
        workload = resources["StatefulSet"]
        workload_name = workload["metadata"]["name"]
        assert workload_name == workload["spec"]["serviceName"] == name
        pod_hostname = f"{workload_name}-0"
        revision_label = f"{workload_name}-6f87d6b8c9"  # A ten-character controller revision hash.
        assert len(pod_hostname) <= 63, pod_hostname
        assert len(revision_label) <= 63, revision_label
        (claim,) = workload["spec"]["volumeClaimTemplates"]
        assert claim["metadata"]["name"] == "data"

        secret = resources["Secret"]
        ref = _secret_ref(_container(documents, "gateway"), url_env)
        assert ref["name"] == secret["metadata"]["name"] == release + suffix
        assert urlsplit(secret["stringData"][ref["key"]]).hostname == name
        annotations = _gateway_deployment(documents)["spec"]["template"]["metadata"]["annotations"]
        assert annotations[f"deerflow.tech/{component}-service"] == name
        names[release] = name

    assert names[boundary] == boundary + suffix
    assert names[longest] != names[same_prefix]
    assert names["company.dev"] != names["company-dev"]


@pytest.fixture
def helm_claim_api(tmp_path: Path):
    """Let Helm perform read-only discovery and lookups against synthetic API objects."""
    helm = shutil.which("helm")
    if not helm or "--dry-run=server" not in subprocess.check_output([helm, "template", "--help"], text=True, encoding="utf-8"):
        pytest.skip("requires Helm with server-side dry run")
    # Helm 4 checks cluster reachability and resolves the chart's resource kinds on server dry runs.
    groups = []
    objects = {
        "/version": {"major": "1", "minor": "32", "gitVersion": "v1.32.0"},
        "/api": {"apiVersion": "v1", "kind": "APIVersions", "versions": ["v1"]},
        "/apis": {"apiVersion": "v1", "kind": "APIGroupList", "groups": groups},
    }
    for version, kinds in {
        "v1": ["ConfigMap", "PersistentVolumeClaim", "Secret", "Service", "ServiceAccount"],
        "apps/v1": ["Deployment", "StatefulSet"],
        "networking.k8s.io/v1": ["Ingress"],
        "rbac.authorization.k8s.io/v1": ["ClusterRole", "ClusterRoleBinding", "Role", "RoleBinding"],
    }.items():
        path = "/api/v1"
        if "/" in version:
            group, short_version = version.split("/")
            entry = {"groupVersion": version, "version": short_version}
            groups.append({"name": group, "versions": [entry], "preferredVersion": entry})
            path = f"/apis/{version}"
        resources = [
            {
                "kind": kind,
                "name": "ingresses" if kind == "Ingress" else kind.lower() + "s",
                "namespaced": kind not in {"ClusterRole", "ClusterRoleBinding"},
                "verbs": ["get"],
            }
            for kind in kinds
        ]
        objects[path] = {"apiVersion": "v1", "kind": "APIResourceList", "groupVersion": version, "resources": resources}

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            obj = objects.get(urlsplit(self.path).path)
            self.send_response(200 if obj else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(obj or {"apiVersion": "v1", "kind": "Status", "reason": "NotFound", "code": 404}).encode())

    config = tmp_path / "kubeconfig"
    config.write_text("apiVersion: v1\nkind: Config\n", encoding="utf-8", newline="\n")
    with HTTPServer(("127.0.0.1", 0), Api) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = ("--kubeconfig", str(config), "--kube-apiserver", f"http://127.0.0.1:{server.server_port}")
            # The synthetic API serves discovery and object lookups only.
            yield objects, (*connection, "--dry-run=server", "--disable-openapi-validation")
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("component", ["postgres", "redis"])
@pytest.mark.parametrize("mode_args", [(), ("--is-upgrade",)], ids=["install", "upgrade"])
def test_bundled_install_and_upgrade_detect_an_unmigrated_data_claim(helm_claim_api, component: str, mode_args: tuple[str, ...]) -> None:
    objects, connection_args = helm_claim_api
    helm_args = connection_args + mode_args
    # A 53-character legacy StatefulSet can have a populated claim from an earlier revision.
    release = "a" * (53 - len(f"-deer-flow-{component}"))
    namespace = "bundled-data"
    docs = _render_chart(f"namespace={namespace}", release=release, helm_args=helm_args)
    workload = next(doc for doc in docs if doc["kind"] == "StatefulSet" and doc["metadata"]["labels"]["app.kubernetes.io/component"] == component)
    (claim,) = workload["spec"]["volumeClaimTemplates"]
    claim_prefix = claim["metadata"]["name"]
    old = f"{claim_prefix}-{release}-deer-flow-{component}-0"
    new = f"{claim_prefix}-{workload['metadata']['name']}-0"
    assert old != new
    api = f"/api/v1/namespaces/{namespace}/persistentvolumeclaims/"
    objects[api + old] = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": old, "namespace": namespace}}
    with pytest.raises(subprocess.CalledProcessError) as error:
        _render_chart(f"namespace={namespace}", release=release, helm_args=helm_args)
    assert f"{namespace}/{old}" in error.value.stderr
    assert f"{namespace}/{new}" in error.value.stderr

    objects[api + new] = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": new, "namespace": namespace}}
    _render_chart(f"namespace={namespace}", release=release, helm_args=helm_args)


def test_explicit_postgres_password_survives_offline_rerender() -> None:
    password = "sample@%40"
    setting = f"postgresql.auth.password={password}"
    first = _by_kind(_render_chart(setting), "Secret", "-postgres")["stringData"]
    second = _by_kind(_render_chart(setting), "Secret", "-postgres")["stringData"]

    assert first == second
    assert first["postgres-password"] == password
    assert unquote(urlsplit(first["database-url"]).password or "") == password


def test_upgrade_preserves_installed_postgres_password_over_configured_value(helm_claim_api) -> None:
    objects, connection_args = helm_claim_api
    installed_password = "installed@%40"
    metadata = _by_kind(_render_chart(), "Secret", "-postgres")["metadata"]
    objects[f"/api/v1/namespaces/{metadata['namespace']}/secrets/{metadata['name']}"] = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": metadata,
        "data": {"postgres-password": base64.b64encode(installed_password.encode()).decode()},
    }

    documents = _render_chart("postgresql.auth.password=stale-config", helm_args=(*connection_args, "--is-upgrade"))
    data = _by_kind(documents, "Secret", "-postgres")["stringData"]
    assert data["postgres-password"] == installed_password
    assert unquote(urlsplit(data["database-url"]).password or "") == installed_password


def test_chart_managed_postgres_rejects_boolean_password() -> None:
    with pytest.raises(subprocess.CalledProcessError) as error:
        _render_chart("postgresql.auth.password=false")
    assert "postgresql.auth.password must be a string" in error.value.stderr


def test_external_postgres_url_ignores_bundled_password() -> None:
    dsn = "postgresql://operator:example@external-db:5432/app"
    documents = _render_chart("postgresql.enabled=false", f"postgresql.external.databaseUrl={dsn}", "postgresql.auth.password=false")
    secret = _by_kind(documents, "Secret", "-postgres")
    assert secret["stringData"] == {"database-url": dsn}


def test_gateway_rolls_when_chart_managed_external_postgres_url_changes(helm_claim_api) -> None:
    objects, connection = helm_claim_api
    key = "deerflow.tech/postgres-revision"
    dsn = "postgresql://user:example@db-a:5432/app"

    def render(url: str, *settings: str) -> tuple[dict, dict, str]:
        docs = _render_chart("postgresql.enabled=false", f"postgresql.external.databaseUrl={url}", *settings, helm_args=(*connection, "--is-upgrade"))
        secret = _by_kind(docs, "Secret", "-postgres")
        template = _gateway_deployment(docs)["spec"]["template"]
        ref = _secret_ref(_container(docs, "gateway"), "DATABASE_URL")
        assert ref["name"] == secret["metadata"]["name"]
        assert not ref.get("optional", False)
        assert secret["stringData"]["database-url"] == url
        assert secret["metadata"]["annotations"][key] == template["metadata"]["annotations"][key]
        # The API stores stringData as base64-encoded entries in data.
        data = secret.setdefault("data", {})
        for name, value in secret.pop("stringData").items():
            data[name] = base64.b64encode(value.encode()).decode()
        assert base64.b64decode(data[ref["key"]]).decode() == url
        return secret, template, ref["key"]

    # helm template simulates release revision 1. Seed a distinct installed revision.
    old_secret, old_template, _ = render(dsn, "postgresql.external.rolloutRevision=previous")
    meta = old_secret["metadata"]
    path = f"/api/v1/namespaces/{meta['namespace']}/secrets/{meta['name']}"
    objects[path] = old_secret
    _, unchanged, _ = render(dsn)
    assert unchanged == old_template

    replacements = []
    for url in (dsn.replace("db-a", "db-b"), dsn.replace("example", "rotated")):
        objects[path] = old_secret
        secret, template, required_key = render(url)
        assert required_key not in old_secret["data"], "a stale cached Secret must not satisfy a replacement Pod"
        assert template["metadata"]["annotations"][key] == "helm-1"
        assert "checksum/postgres-url" not in template["metadata"]["annotations"]
        replacements.append(template)

        objects[path] = secret
        _, unchanged, _ = render(url)
        assert unchanged == template

    # Neither the host nor the password influences the public Pod template.
    assert replacements[0] == replacements[1]


def test_offline_external_postgres_rollout_revision() -> None:
    def template(host: str, revision: str) -> dict:
        docs = _render_chart("postgresql.enabled=false", f"postgresql.external.databaseUrl=postgresql://{host}/app", f"postgresql.external.rolloutRevision={revision}")
        return _gateway_deployment(docs)["spec"]["template"]

    assert template("db-a", "first") == template("db-b", "first")
    assert template("db-b", "first") != template("db-b", "second")


@pytest.mark.parametrize("setting", ["postgresql.external.existingSecret", "postgresql.existingSecret"])
def test_gateway_ignores_external_postgres_url_with_user_secret(setting: str) -> None:
    documents = _render_chart("postgresql.enabled=false", "postgresql.external.databaseUrl=postgresql://unused/app", f"{setting}=custom-pg", "postgresql.external.rolloutRevision=next")
    annotations = _gateway_deployment(documents)["spec"]["template"]["metadata"]["annotations"]
    assert "deerflow.tech/postgres-revision" not in annotations
    ref = _secret_ref(_container(documents, "gateway"), "DATABASE_URL")
    assert (ref["name"], ref["key"]) == ("custom-pg", "database-url")


PG_VOLUME_ROOT = "/var/lib/postgresql/data"


requires_postgres_docker = pytest.mark.skipif(os.getenv("DEERFLOW_TEST_HELM_POSTGRES") != "1", reason="set DEERFLOW_TEST_HELM_POSTGRES=1 to run the Docker-backed Helm tests")


@pytest.mark.parametrize(
    ("settings", "chart_managed"),
    [
        pytest.param(("postgresql.image.repository=mirror.example.com/library/postgres",), True, id="canonical-mirror"),
        pytest.param(("postgresql.image.repository=mirror.example.com/team/postgres",), False, id="custom-repository"),
        pytest.param(("postgresql.image.tag=16-trixie", "postgresql.image.useChartDataDirectory=true"), True, id="explicit-opt-in"),
        pytest.param(("postgresql.image.useChartDataDirectory=false",), False, id="explicit-opt-out"),
    ],
)
def test_postgres_image_data_directory_settings(settings: tuple[str, ...], chart_managed: bool) -> None:
    postgres = _container(_render_chart(*settings), "postgres")
    if chart_managed:
        default = _container(_render_chart(), "postgres")
        assert postgres["command"] == default["command"]
        assert _env(postgres)["PGDATA"] == _env(default)["PGDATA"]
    else:
        assert "command" not in postgres
        assert "PGDATA" not in _env(postgres)


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
    if check:
        assert result.returncode == 0, result.stdout
    return result


def _query_postgres_volume(postgres: dict, data: str, sql: str, *, legacy_entrypoint: bool = False) -> list[str]:
    mount = _named(postgres["volumeMounts"], "data")["mountPath"]
    options = ["--network=none", "--user", "999:999", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--mount", f"type=volume,src={data},dst={mount},volume-nocopy"]
    for env in postgres["env"]:
        if "value" in env and not (legacy_entrypoint and env["name"] == "PGDATA"):
            options.extend(["--env", f"{env['name']}={env['value']}"])
    command = [] if legacy_entrypoint else postgres.get("command", [])
    if command:
        options.extend(["--entrypoint", command[0]])
    server = _docker("run", "-d", *options, "--env", "POSTGRES_PASSWORD=volume-test", postgres["image"], *command[1:]).stdout.strip()
    try:
        # TCP becomes available only after the temporary bootstrap server has stopped.
        query = """
            until pg_isready -q -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"; do sleep 0.2; done
            readlink -f "$PGDATA"
            exec psql -XAtq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"
        """
        rows = _docker("exec", server, "sh", "-ec", query, "sh", sql).stdout.splitlines()
        _docker("stop", server)
        return rows
    finally:
        print(_docker("logs", server, check=False).stdout)
        _docker("rm", "-fv", server)


@requires_postgres_docker
@pytest.mark.parametrize("legacy_root", [False, True], ids=["new-group-writable-volume", "existing-root-database"])
def test_postgres_reopens_the_same_database_on_its_volume(legacy_root: bool) -> None:
    pod = _by_kind(_render_chart(), "StatefulSet", "-postgres")["spec"]["template"]["spec"]
    security = pod["securityContext"]
    assert (security["runAsUser"], security["runAsGroup"], security["fsGroup"]) == (999, 999, 999)
    postgres = _named(pod["containers"], "postgres")
    owner, mode = ("999:999", "0700") if legacy_root else ("0:0", "0777")
    directory = PG_VOLUME_ROOT if legacy_root else f"{PG_VOLUME_ROOT}/pgdata"
    data = _docker("volume", "create").stdout.strip()
    try:
        _docker("run", "--rm", "--network=none", "-v", f"{data}:/volume", "--entrypoint", "sh", postgres["image"], "-ec", 'chown "$1" /volume && chmod "$2" /volume', "sh", owner, mode)
        create = "CREATE TABLE helm_marker (v text); INSERT INTO helm_marker VALUES ('preserved'); SELECT system_identifier FROM pg_control_system()"
        path, system_id = _query_postgres_volume(postgres, data, create, legacy_entrypoint=legacy_root)
        assert path == directory
        query = "SELECT system_identifier, v FROM pg_control_system() CROSS JOIN helm_marker"
        assert _query_postgres_volume(postgres, data, query) == [directory, f"{system_id}|preserved"]
    finally:
        _docker("volume", "rm", data)


def _gateway_deployment(documents: list[dict]) -> dict:
    return next(document for document in documents if document.get("kind") == "Deployment" and document["metadata"]["name"].endswith("-gateway"))


def _named(items: list[dict], name: str) -> dict:
    return next(item for item in items if item["name"] == name)


def test_default_workspace_pvc_is_kept_on_uninstall() -> None:
    pvc = _by_kind(_render_chart(), "PersistentVolumeClaim", "-home")
    assert pvc["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"


def _skills_volume(*settings: str) -> dict:
    gateway = _by_kind(_render_chart(*settings), "Deployment", "-gateway")
    return next(volume for volume in gateway["spec"]["template"]["spec"]["volumes"] if volume["name"] == "skills")


def test_skills_config_map_mounts_flat_without_items() -> None:
    assert _skills_volume("skills.configMap=platform-skills") == {"name": "skills", "configMap": {"name": "platform-skills"}}


def test_skills_config_map_items_lay_out_skill_directories() -> None:
    """ConfigMap keys cannot contain "/", so only items can place files under public/<name>/."""
    volume = _skills_volume(
        "skills.configMap=platform-skills",
        "skills.configMapItems[0].key=tools.SKILL.md",
        "skills.configMapItems[0].path=public/tools/SKILL.md",
        "skills.configMapItems[1].key=tools.helper.py",
        "skills.configMapItems[1].path=public/tools/helper.py",
    )
    assert volume["configMap"] == {
        "name": "platform-skills",
        "items": [{"key": "tools.SKILL.md", "path": "public/tools/SKILL.md"}, {"key": "tools.helper.py", "path": "public/tools/helper.py"}],
    }


def _render_notes(tmp_path: Path, *settings: str, release: str = "deer-flow") -> str:
    """Render ``NOTES.txt`` through Helm's engine without a cluster.

    ``helm template`` never emits notes, and ``helm install --dry-run=client``
    still asks the cluster for capabilities. Copy the chart, expose the notes
    as a regular chart file, and render them through ``tpl`` inside a
    throwaway ConfigMap so the real values, named templates, and trim markers
    all apply.
    """
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm is unavailable")
    chart = tmp_path / "chart"
    shutil.copytree(CHART, chart)
    (chart / "notes-source.txt").write_text(NOTES.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    (chart / "templates" / "zz-rendered-notes.yaml").write_text(
        'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: rendered-notes\ndata:\n  notes: |\n{{ tpl (.Files.Get "notes-source.txt") . | indent 4 }}',
        encoding="utf-8",
        newline="\n",
    )
    command = [helm, "template", release, str(chart), "--namespace", "deer-flow"]
    for setting in settings:
        command.extend(["--set", setting])
    rendered = subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8").stdout
    documents = [document for document in yaml.safe_load_all(rendered) if isinstance(document, dict)]
    notes = next(document for document in documents if document.get("kind") == "ConfigMap" and document["metadata"]["name"] == "rendered-notes")
    return notes["data"]["notes"]


@pytest.mark.parametrize("port", [2026, 8080], ids=["default-port", "custom-port"])
def test_ingress_targets_the_nginx_service_named_port(port: int) -> None:
    documents = _render_chart("ingress.enabled=true", f"nginx.service.port={port}")
    service = _by_kind(documents, "Service", "nginx")
    assert service["spec"]["ports"][0]["name"] == "http"
    assert service["spec"]["ports"][0]["port"] == port

    ingress = next(document for document in documents if document.get("kind") == "Ingress")
    backend = ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    assert backend == {"name": "nginx", "port": {"name": "http"}}, "the Ingress must follow the Service's named port, not a hard-coded number"


@pytest.mark.parametrize("port", [2026, 8080], ids=["default-port", "custom-port"])
def test_rendered_notes_use_the_configured_nginx_port(tmp_path: Path, port: int) -> None:
    notes = _render_notes(tmp_path, "ingress.enabled=true", f"nginx.service.port={port}")
    assert f"kubectl -n deer-flow port-forward svc/nginx {port}:{port}" in notes
    assert f"# then open http://localhost:{port}" in notes
    assert "DeerFlow has been deployed.\n\n  namespace: deer-flow\n" in notes, "the deployment banner and namespace must stay on separate lines"
    if port != 2026:
        assert "2026:2026" not in notes
