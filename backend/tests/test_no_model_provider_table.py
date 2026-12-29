"""A scan of the backend's code for model provider ids, names and hosts written as string literals.

Model providers are data: one bundled entry per model provider in
``deerflow/config/model_providers``, and ``deerflow/config/saved_model_kinds.json``
for saved models (``/api/managed-models``). Code that reads that data has no
reason to write a model provider down.

This module parses every Python file under the backend's ``app`` and
``packages`` folders and fails on:

- the ``managed_model_providers`` module, or any of the names it exported;
- any string or bytes literal, in any context (a comparison, a tuple, a dict
  key or value, a constant, a call's argument, a message), that, case
  ignored, with backslashes dropped (so a regular expression's
  ``api\\.openai\\.com`` counts) and a dot written ``[.]``, ``(.)`` or
  ``{.}`` read as a dot, equals a bundled entry's id or display name,
  a saved kind's id or name, or the label before the top-level domain of an
  entry's host (``moonshot``); that contains an entry's host; or one of
  whose words has a host part (after any scheme, and a leading ``{...}``,
  ``%s``, ``*.``, ``.`` or ``^``) that is a domain an entry's host ends with
  (``.deepseek.com``) or has one of those labels before its top-level domain
  (``POST api.moonshot.ai``, ``[api.moonshot.ai]``). A Python dotted name is
  not a host: one with a label holding ``_`` (``openai._base_client``), or,
  written with no scheme and no path, one whose last label is not a
  top-level domain in ``TLDS`` (``anthropic.types``).

Out of its scope: a name that holds a provider (``OPENAI`` or an imported
constant); text split across ``+`` (``"open" + "ai"``) or built by
``.format``; an id's prefix (``startswith("kimi-")``); and a host written
with no scheme and no path whose top-level domain ``TLDS`` lacks
(``api.minimax.example``).

``ALLOWED`` names each use that stays by file, enclosing function or class and
literal, with how many times it occurs there and why. The same literal in
another place, or a different number of times, fails, and so does an entry
nothing matches any more.
"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from deerflow.config import model_provider_catalog

BACKEND = Path(__file__).resolve().parents[1]
ROOTS = (BACKEND / "app", BACKEND / "packages")
CONFIG = Path(model_provider_catalog.__file__).parent
DATA = CONFIG / "model_providers"
KINDS = CONFIG / "saved_model_kinds.json"

TABLE_MODULE = "managed_model_providers"
TABLE_NAMES = frozenset({"ManagedModelProvider", "get_managed_model_provider", "resolve_preset_model", "resolve_managed_model_provider"})

_VOICE = "voice notes: a speech-to-text service the operator picks, not a chat model's provider"
_DIALECT = "a thinking dialect: the request shape `reasoning.dialect` names, not a provider"
_BETA_HOST = "`ADDRESSES`: a host documented to take a beta; constants, since reading a data file there would block the event loop"
_FORMAT = "LangChain's `model_provider` tag for the message format a client parsed"

# (file under backend/, enclosing function or class, literal): (times it occurs there, why it stays).
ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ("app/gateway/routers/features.py", "TelegramFeature", "openai"): (1, _VOICE),
    ("app/gateway/routers/features.py", "TelegramFeature", "gemini"): (1, _VOICE),
    ("app/telegram_bots/acts.py", "Acts.write_voice_note", "openai"): (1, _VOICE),
    ("app/telegram_bots/acts.py", "Acts.write_voice_note", "gemini"): (1, _VOICE),
    ("app/telegram_bots/acts.py", "Acts.finish_voice_note", "openai"): (1, _VOICE),
    ("app/telegram_bots/acts.py", "Acts.finish_voice_note", "gemini"): (1, _VOICE),
    ("app/telegram_bots/config.py", "_VoiceConfig", "openai"): (1, _VOICE),
    ("app/telegram_bots/config.py", "_VoiceConfig", "gemini"): (1, _VOICE),
    ("app/telegram_bots/settings.py", "_Preferences", "openai"): (1, _VOICE),
    ("app/telegram_bots/settings.py", "_Preferences", "gemini"): (1, _VOICE),
    ("app/telegram_bots/voice.py", "<module>", "openai"): (2, "voice notes: a service's key in `PROVIDER_NAMES`, and the OpenAI SDK's logger name"),
    ("app/telegram_bots/voice.py", "<module>", "gemini"): (1, _VOICE),
    ("app/telegram_bots/voice.py", "<module>", "OpenAI"): (1, "voice notes: the service's label in `PROVIDER_NAMES`"),
    ("app/telegram_bots/voice.py", "<module>", "https://api.openai.com/v1"): (1, "voice notes: OpenAI's speech-to-text address"),
    ("app/telegram_bots/voice.py", "<module>", "https://generativelanguage.googleapis.com/"): (1, "voice notes: Gemini's speech-to-text address"),
    ("app/telegram_bots/voice.py", "Transcriber", "openai"): (1, _VOICE),
    ("app/telegram_bots/voice.py", "Transcriber", "gemini"): (1, _VOICE),
    ("app/telegram_bots/voice.py", "OpenAITranscriber", "openai"): (2, _VOICE),
    ("app/telegram_bots/voice.py", "GeminiTranscriber", "gemini"): (2, _VOICE),
    ("app/telegram_bots/voice.py", "_openai_endpoint", "api.openai.com"): (1, "voice notes: a row's key goes to OpenAI's speech-to-text only at OpenAI's own host"),
    ("app/telegram_bots/voice.py", "_openai_entry", "openai"): (4, "voice notes: the service a refusal to transcribe is logged under"),
    ("app/telegram_bots/voice.py", "_gemini_entry", "gemini"): (5, "voice notes: the service a refusal to transcribe is logged under"),
    ("app/telegram_bots/voice.py", "resolve_transcriber", "openai"): (1, _VOICE),
    ("app/telegram_bots/voice.py", "resolve_transcriber", "gemini"): (1, _VOICE),
    ("packages/harness/deerflow/models/factory.py", "_infer_dialect", "anthropic"): (1, _DIALECT),
    ("packages/harness/deerflow/models/factory.py", "_dialect_payload", "anthropic"): (1, _DIALECT),
    ("packages/harness/deerflow/models/reasoning.py", "<module>", "anthropic"): (1, _DIALECT),
    ("packages/harness/deerflow/config/model_config.py", "ReasoningCapabilities", "anthropic"): (1, _DIALECT),
    ("packages/harness/deerflow/models/patched_minimax.py", "PatchedChatMiniMax._convert_chunk_to_generation_chunk", "openai"): (1, _FORMAT),
    ("packages/harness/deerflow/models/vllm_provider.py", "VllmChatModel._convert_chunk_to_generation_chunk", "openai"): (1, _FORMAT),
    ("packages/harness/deerflow/agents/memory/backends/deermem/deermem/core/llm.py", "build_llm", "openai"): (2, "the memory extractor's own setting: LangChain's default integration for `init_chat_model`"),
    ("packages/harness/deerflow/config/model_lists.py", "<module>", "https://api.anthropic.com"): (1, "`_SDK_ADDRESSES`: where a client class sends a row that gives no address"),
    ("packages/harness/deerflow/config/model_lists.py", "<module>", "https://api.openai.com/v1"): (1, "`_SDK_ADDRESSES`: where a client class sends a row that gives no address"),
    ("packages/harness/deerflow/config/model_lists.py", "<module>", "https://api.deepseek.com"): (1, "`_SDK_ADDRESSES`: where a client class sends a row that gives no address"),
    ("packages/harness/deerflow/config/model_lists.py", "<module>", "https://generativelanguage.googleapis.com/v1beta"): (1, "`_SDK_ADDRESSES`: where a client class sends a row that gives no address"),
    ("packages/harness/deerflow/config/claude_thinking_checks.py", "<module>", "api.anthropic.com"): (1, _BETA_HOST),
    ("packages/harness/deerflow/config/claude_thinking_checks.py", "<module>", "claude.googleapis.com"): (1, _BETA_HOST),
    ("packages/harness/deerflow/openai_decisions/client.py", "<module>", "https://api.openai.com"): (1, "the decisions client's default address, not a chat model's"),
    ("packages/harness/deerflow/community/deepseek/tools.py", "<module>", "https://api.deepseek.com/chat/completions"): (1, "the DeepSeek web search tool's own endpoint"),
    ("packages/harness/deerflow/community/deepseek/tools.py", "web_search_tool", "DeepSeek"): (1, "the DeepSeek web search tool's name in its own messages"),
    ("app/gateway/routers/managed_models.py", "ModelConnection", "openai"): (1, "the discovery request's default kind, kept from the earlier API"),
    ("packages/harness/deerflow/community/infoquest/infoquest_client.py", "InfoQuestClient.fetch", "https://reader.infoquest.bytepluses.com"): (1, "the InfoQuest page reader's endpoint, a BytePlus web tool"),
    ("packages/harness/deerflow/community/infoquest/infoquest_client.py", "InfoQuestClient.web_search_raw_results", "https://search.infoquest.bytepluses.com"): (1, "the InfoQuest search endpoint, a BytePlus web tool"),
    ("packages/harness/deerflow/community/infoquest/infoquest_client.py", "InfoQuestClient.image_search_raw_results", "https://search.infoquest.bytepluses.com"): (1, "the InfoQuest search endpoint, a BytePlus web tool"),
    ("packages/harness/deerflow/community/aio_sandbox/aio_sandbox_provider.py", "<module>", "enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:latest"): (
        1,
        "the default sandbox image, in Volcengine's container registry",
    ),
}


def _vocabulary() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """The ids and names (lower case), hosts, and host labels the scan looks for."""
    words, hosts = set(), set()
    for path in sorted(DATA.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        words |= {entry["id"].lower(), entry["name"].lower()}
        hosts.add(urlsplit(entry["address"]).hostname)
    for kind_id, kind in json.loads(KINDS.read_text(encoding="utf-8"))["kinds"].items():
        words |= {kind_id.lower(), *([kind["name"].lower()] if "name" in kind else [])}
    # A one- or two-letter label (``z`` of ``api.z.ai``) would match too much.
    labels = {host.split(".")[-2] for host in hosts} - {label for host in hosts for label in host.split(".") if len(label) < 3}
    assert words and hosts and labels
    return frozenset(words), frozenset(hosts), frozenset(labels)


WORDS, HOSTS, LABELS = _vocabulary()
# The top-level domains a word written alone can end with: any two letters (a
# country's), the entries' own, and other common ones.
TLDS = frozenset({host.rsplit(".", 1)[-1] for host in HOSTS} | {"com", "net", "org", "dev", "app", "cloud", "chat", "tech", "info", "xyz"})


def _host(head: str, *, address: bool) -> bool:
    """Whether *head* is shaped as a host.

    A Python dotted name is not: no label of a host holds ``_``, and a word
    written alone (no scheme, no path) needs a top-level domain. A word with
    a scheme or a path is an address, whatever it ends with.
    """
    labels = head.split(".")
    if len(labels) < 2 or any("_" in label for label in labels):
        return False
    return address or len(labels[-1]) == 2 or labels[-1] in TLDS


def _names(text: str) -> str | None:
    """What of a model provider a literal names, if anything.

    Backslashes are dropped first, so a host written as a regular expression
    (``api\\.openai\\.com``) reads as the host, and a dot written as ``[.]``,
    ``(.)`` or ``{.}`` reads as a dot. Each word is read for a host, not the
    first alone.
    """
    low = text.strip().lower().replace("\\", "")
    for dot in ("[.]", "(.)", "{.}"):
        low = low.replace(dot, ".")
    if low in WORDS:
        return "an id or name"
    if any(host in low for host in HOSTS):
        return "a host"
    for word in re.split(r"[\s,;()\[\]<>\"'`|=!]+", low):
        before, scheme, after = word.partition("://")
        head = re.sub(r"^(\{[^}]*\}|%s)", "", after if scheme else before).lstrip("^*.")
        head, *rest = re.split(r"([/:?#$])", head, maxsplit=1)
        # A full stop that ends a sentence is not part of the host.
        head = head.rstrip(".")
        if not _host(head, address=bool(scheme) or rest[:1] == ["/"]):
            continue
        if any(host == head or host.endswith("." + head) for host in HOSTS):
            return "a domain"
        if head.split(".")[-2] in LABELS:
            return "a host at a provider's domain"
    if low in LABELS:
        return "a host's label"
    return None


class _Literals(ast.NodeVisitor):
    """Every string literal of a module, with the function or class it is written in."""

    def __init__(self) -> None:
        self.scope: list[str] = []
        self.found: list[tuple[str, int, str]] = []

    def _within(self, node) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _within

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, (str, bytes)):
            text = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            self.found.append((".".join(self.scope) or "<module>", node.lineno, text))


def _hits(tree) -> list[tuple[str, int, str, str]]:
    """``(scope, line, literal, what it names)`` for every literal that names a model provider."""
    literals = _Literals()
    literals.visit(tree)
    return [(scope, line, text, how) for scope, line, text in literals.found if (how := _names(text))]


def _sources():
    for root in ROOTS:
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" not in path.parts:
                yield path.relative_to(BACKEND).as_posix(), ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


SOURCES = list(_sources())


def test_managed_model_providers_module_is_removed():
    found = []
    assert not (CONFIG / f"{TABLE_MODULE}.py").exists(), f"{TABLE_MODULE}.py is still there"
    for path, tree in SOURCES:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] == TABLE_MODULE:
                found.append(f"{path}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                found += [f"{path}:{node.lineno} imports {alias.name}" for alias in node.names if alias.name.split(".")[-1] == TABLE_MODULE]
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in TABLE_NAMES:
                found.append(f"{path}:{node.lineno} defines {node.name}")
            elif isinstance(node, ast.Name) and node.id in TABLE_NAMES:
                found.append(f"{path}:{node.lineno} uses {node.id}")
            elif isinstance(node, ast.Attribute) and node.attr in TABLE_NAMES:
                found.append(f"{path}:{node.lineno} uses {node.attr}")
            elif isinstance(node, ast.alias) and node.name in TABLE_NAMES:
                found.append(f"{path} imports {node.name}")
    assert not found, "\n".join(found)


def test_no_string_literal_names_a_model_provider():
    found: Counter[tuple[str, str, str]] = Counter()
    where: defaultdict[tuple[str, str, str], list[str]] = defaultdict(list)
    for path, tree in SOURCES:
        for scope, line, text, how in _hits(tree):
            found[(path, scope, text)] += 1
            where[(path, scope, text)].append(f"{line} ({how})")
    problems = [
        f"{path} {scope} {text!r}: {count} found, {ALLOWED.get((path, scope, text), (0,))[0]} allowed, at line {', '.join(where[(path, scope, text)])}"
        for (path, scope, text), count in sorted(found.items())
        if count != ALLOWED.get((path, scope, text), (0,))[0]
    ]
    assert not problems, "\n".join(problems)
    stale = sorted(set(ALLOWED) - set(found))
    assert not stale, f"allowed but no longer found: {stale}"


def test_the_scan_finds_what_it_looks_for():
    """A guard for the scan itself: each shape is found where it is written, and the near misses are not."""
    sample = ast.parse(
        "\n".join(
            [
                'if provider == "openai": pass',
                'PROVIDERS = ("anthropic", "deepseek")',
                'KIND = {"default": "zai"}',
                'OPENAI = "https://api.openai.com/v1"',
                'ok = base_url.startswith("https://api.openai.com")',
                'ok = host.endswith(".deepseek.com")',
                'ok = "moonshot" in base_url',
                'URL = "api.openai.com/v1"',
                'LABEL = "Custom OpenAI-compatible"',
                'NAME = "moonshot / kimi (china)"',
                'ESCAPED = r"https://api\\.openai\\.com/"',
                'ANCHORED = r"\\.minimaxi\\.com$"',
                'OTHER_HOST = "https://api.moonshot.ai/v1"',
                'REGION = "%s.volces.com"',
                'TEMPLATE = "{region}.aliyuncs.com"',
                'GOOGLE_API = "https://oauth2.googleapis.com/token"',
                'RAW = b"api.deepseek.com"',
                'DIALECT = "openai_extra_body"',
                'KEY = "OPENAI_API_KEY"',
                'SIGN_IN = "https://accounts.google.com/o/oauth2/token"',
                'MODULE = "langchain_openai.chat_models"',
                "class Row:",
                "    def name(self):",
                '        return f"{self} at api.stepfun.com"',
                # Another host of a provider's domain, after other words and with no scheme.
                'CALL = "POST api.moonshot.ai/v1/chat"',
                'SAID = "sent to (api.moonshot.ai), refused"',
                # Dots written in brackets, parentheses or braces.
                'BRACKETS = "api[.]openai[.]com"',
                'PARENS = "https://api(.)deepseek(.)com/v1"',
                'BRACES = "api{.}moonshot{.}ai"',
                # Python dotted names are not hosts: a label with "_", or no top-level domain.
                'PRIVATE = "openai._base_client"',
                'TYPES = "anthropic.types"',
                'LOGGER = "logging to anthropic.types and openai._base_client"',
                'ENTRY_POINT = "openai.types:Model"',
                # A host in brackets, or ending a sentence.
                'BRACKETED = "[api.moonshot.ai]"',
                'SENTENCE = "cannot reach api.moonshot.ai."',
                # An address ends with any top-level domain; a host written alone, with a known one.
                'ADDRESS = "https://api.minimax.example/v1"',
                'BARE = "platform.minimax.chat"',
                'COUNTRY = "kimi at platform.moonshot.jp"',
            ]
        )
    )
    found = sorted((line, scope) for scope, line, _, _ in _hits(sample))
    assert found == [(line, "<module>") for line in (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17)] + [(24, "Row.name")] + [(line, "<module>") for line in (25, 26, 27, 28, 29, 34, 35, 36, 37, 38)]
