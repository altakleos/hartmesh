"""Reads what "Who can see what" depends on, and builds it for one reader: for the page and for the AI's answer.

What can't be read is a failure of the whole, never a part left out: the page
would else say that nobody else gets anything.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from ipaddress import ip_address
from typing import Any

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.gateway import who_can_see
from app.gateway.chat_readers import nobody_else_reads
from app.gateway.where_text_goes import Search, builders, catalog_of, for_a_person, for_an_administrator, provider_name
from deerflow.config import where_text_goes
from deerflow.config.app_config import AppConfig, get_app_config
from deerflow.config.place_names import Language
from deerflow.config.product_identity import identity_for
from deerflow.config.tracing_config import get_tracing_config
from deerflow.config.ui_config import product_name
from deerflow.tools.builtins.who_can_see_tool import Unreadable
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)


def searches_here(app: Any, config: AppConfig) -> list[Search]:
    """The configured search engine followed by its built-in fallback; empty if searching is disabled."""
    if getattr(app.state, "search_in_configuration", False):
        found = config.get_tool_config("web_search")
        return [Search(described=False, opens_pages=config.get_tool_config("web_fetch") is not None)] if found else []
    if config.get_builtin_search_tool("web_search") is None:
        return []
    built_in = Search(opens_pages=config.get_builtin_search_tool("web_fetch") is not None)
    entry = _chosen_search(app)
    if entry is None:
        return [built_in]
    return [Search(entry.id, entry.name, any(tool.name == "web_fetch" for tool in entry.tools)), built_in]


def _chosen_search(app: Any) -> Any:
    return getattr(getattr(getattr(app.state, "search_service", None), "selected", None), "entry", None)


def _pictures_built_in(app: Any, config: AppConfig) -> bool:
    """Whether the words for pictures go to the built-in search although another web search is chosen."""
    entry = _chosen_search(app)
    return entry is not None and config.get_builtin_search_tool("image_search") is not None and all(tool.name != "image_search" for tool in entry.tools)


# What stays on this server, or goes only where a row of its own says it. What isn't
# here is taken to send text on: a new part is said to be there until somebody looked.
_KNOWN_PARTS = (
    "deerflow.agent_instances.chat_tools:",
    "deerflow.community.aio_sandbox:",
    "deerflow.community.boxlite:",
    "deerflow.community.browser_automation.",
    "deerflow.community.ddg_search.",
    "deerflow.community.direct_fetch.",
    "deerflow.community.image_search.",
    "deerflow.community.searxng.",
    "deerflow.guardrails.builtin:",
    "deerflow.sandbox.",
    "deerflow.tools.",
    "hartmesh_legacy_report:",
)


def _other_parts(app: Any, config: AppConfig) -> bool:
    """Whether the configuration holds something that can send text on and that no row of its own is about."""
    # The tools of the chosen search are in its row. So are the words for one that is set in the
    # configuration, but a reader of pages or a search for pictures set beside it are not.
    in_configuration = getattr(app.state, "search_in_configuration", False)
    entry = None if in_configuration else _chosen_search(app)
    in_a_row = {tool.use for tool in entry.tools} if entry is not None else set()
    uses = [tool.use for tool in config.tools if tool.use not in in_a_row and not (in_configuration and tool.name == "web_search")]
    uses.append(config.sandbox.use)
    uses += [plugin.use for plugin in config.plugins if plugin.enabled]
    if config.guardrails.enabled and config.guardrails.provider is not None:
        uses.append(config.guardrails.provider.use)
    uses += [slot.use for slot in (config.memory.prescreen, config.memory.signal_classification) if slot.mode != "off" and slot.use]
    return bool(config.acp_agents) or any(not use.startswith(_KNOWN_PARTS) for use in uses)


def _opens_pages(config: AppConfig) -> bool:
    return config.get_builtin_search_tool("web_fetch") is not None or any(tool.name == "web_fetch" or tool.name.startswith("browser_") for tool in config.tools)


def _added(user_id: str | None) -> tuple[tuple[str, ...], bool]:
    """The services with an address of their own that are on: the company's, the released one with its own set-up, and this person's.

    With whether this person's could be read. A file of theirs that is broken must
    not take the page from them.
    """
    from deerflow.config.extensions_config import ExtensionsConfig
    from deerflow.integrations.lark_cli import lark_skills_installed
    from deerflow.mcp.user_config import read_user_mcp_config

    names = list(ExtensionsConfig.from_file().get_enabled_mcp_servers())
    if lark_skills_installed():
        names.append("Lark")
    readable = True
    if user_id is not None:
        try:
            names += [name for name, server in read_user_mcp_config(user_id).get("mcpServers", {}).items() if server.get("enabled", True)]
        except Exception:
            logger.warning("The services a person added could not be read", exc_info=True)
            readable = False
    return tuple(dict.fromkeys(names)), readable


def _outside(url: str | None) -> bool:
    """Whether a database URL leads out of this installation. An address that isn't recognised counts as outside.

    Inside are a socket, this machine and the names a container network or a
    cluster gives its own services.
    """
    try:
        parsed = make_url(url or "")
    except ArgumentError:
        return bool(url)
    asked = parsed.query.get("host", ())
    named = [asked] if isinstance(asked, str) else list(asked)
    hosts = [host.strip() for entry in named or [parsed.host or ""] for host in entry.split(",")]
    return not all(_of_this_installation(host) for host in hosts)


def _of_this_installation(host: str) -> bool:
    if not host or host.startswith(("/", "@")):
        return True
    if host.count(":") == 1:
        # An entry of a list of hosts can carry its port.
        host = host.split(":")[0]
    host = host.lower().rstrip(".")
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return "." not in host or host.endswith((".svc", ".svc.cluster.local", ".docker.internal"))


def _memory_service(config: AppConfig) -> tuple[bool, bool]:
    """Whether a service keeps what the AI remembers, and whether it keeps what synths remember."""
    from deerflow.agents.memory.manager import _resolve_manager_class
    from deerflow.agents.memory.removals import class_takes_names

    try:
        # The backends that keep it here can also be configured by the path of their class.
        manager_class = _resolve_manager_class(config.memory.manager_class)
        here = [_resolve_manager_class(name) for name in ("deermem", "noop")]
    except ValueError:
        return config.memory.enabled, False
    return config.memory.enabled and manager_class not in here, class_takes_names(manager_class)


def _stored_outside(config: AppConfig) -> bool:
    """Whether chats or files are kept by a database or a file store that isn't part of this installation."""
    databases = [config.database.postgres_url] if config.database.backend == "postgres" else []
    # The older section, which decides on the checkpoints where it is set.
    if config.checkpointer is not None and config.checkpointer.type == "postgres":
        databases.append(config.checkpointer.connection_string or "")
    files = config.blob_storage
    return any(_outside(url) for url in databases) or (files.enabled and files.backend != "local_fs")


def _provider_label(config: AppConfig) -> str | None:
    """The provider's name as administrators read it everywhere else (``GET /api/features``)."""
    from deerflow.config.identity_pack import selected
    from deerflow.config.tenant_bundle import configured_tenant_bundle

    if provider := identity_for(config).get("provider"):
        return provider["name"]
    return None if selected(config)[0].owns_provider else configured_tenant_bundle(config.tenant_bundle.path).provider_name


async def _apps(app: Any, config: AppConfig) -> tuple[tuple[str, ...], bool]:
    """The chat apps in use, and whether one of them can be used in a group."""
    from app.gateway.routers.channel_connections import apps_in_use
    from app.telegram_bots.router import telegram_feature

    apps = await apps_in_use(app)
    own = telegram_feature(app, config)
    names = dict.fromkeys(apps.values())
    if own is not None and own.enabled and own.reason is None:
        # A person's own bot, which nobody else can write to.
        names.setdefault("Telegram")
    return tuple(names), bool(apps)


async def read(app: Any, config: AppConfig, *, user_id: str | None = None, listens: bool = False) -> who_can_see.Here:
    """What is in use here. *user_id*: whose own services are named, too; None names nobody's."""
    from app.gateway.storage_spaces import storage_state

    connections = getattr(app.state, "connection_service", None)
    apps, groups = await _apps(app, config)
    added, added_readable = await run_file_io(_added, user_id)
    # Only there where the lists were read from the pack.
    policy = getattr(config, "model_policy", None)
    policy = policy if isinstance(policy, Mapping) else {}
    return who_can_see.Here(
        product=product_name(config),
        provider=await run_file_io(_provider_label, config),
        synths=config.agents_api.enabled and (await storage_state(app)).state != "off",
        apps=apps,
        groups=groups,
        services=await asyncio.to_thread(connections.names_switched_on) if connections is not None else (),
        added=added,
        added_readable=added_readable,
        opens_pages=_opens_pages(config),
        pictures=config.get_builtin_search_tool("image_search") is not None,
        listens=listens,
        other_parts=_other_parts(app, config),
        recorded=get_tracing_config().leaves_the_server,
        pictures_built_in=_pictures_built_in(app, config),
        stored_outside=_stored_outside(config),
        memory_service=(kept := await run_file_io(_memory_service, config))[0],
        memory_of_synths=kept[1],
        own_keys=policy.get("mode") in ("layered", "bundle") and (policy.get("company_keys") or {}).get("allowed", True),
    )


async def _told(app: Any, administrator: bool, language: Language, **reader: Any) -> tuple[who_can_see.Here, dict[str, Any], list[dict[str, Any]], dict[str, dict[str, Any] | None]]:
    config = await run_file_io(get_app_config)
    here = await read(app, config, **reader)

    def build() -> tuple[who_can_see.Here, dict[str, Any], list[dict[str, Any]], dict[str, dict[str, Any] | None]]:
        answer = for_an_administrator if administrator else for_a_person
        catalog, provider = catalog_of(app, config), provider_name(config)
        told = answer(config, catalog, searches_here(app, config), language=language, provider=provider)
        page = who_can_see.tell(told, here, administrator=administrator, language=language)
        return here, told, page, builders(config, catalog, administrator=administrator, language=language, provider=provider)

    return await run_file_io(build)


async def parts(app: Any, *, administrator: bool, language: Language, user_id: str | None, listens: bool) -> list[dict[str, Any]]:
    """The page as this reader has it now. *listens*: the server takes this person's recordings."""
    return (await _told(app, administrator, language, user_id=user_id, listens=listens))[2]


def for_the_ai(
    app: Any, config: AppConfig, *, administrator: bool, private: Callable[[], Awaitable[bool]], language: Callable[[], Awaitable[Language]], speaking: bool, user_id: str, listens: bool
) -> Callable[[str, str | None], Awaitable[str]]:
    """What the AI reads when somebody asks it: the page of this reader, read anew each time.

    *private*: the reader is alone in this chat. This unlocks their personal
    services and, for an *administrator*, the provider with the included amount.
    *speaking*: a browser is used, which may offer dictation; without one a hint on
    finding the page is added.
    """

    async def read(model: str, answered: str | None) -> str:
        chosen = await language()
        try:
            return await tell(chosen, model, answered)
        except Exception as error:
            if speaking:
                raise
            # The page may be there although it couldn't be read for this answer.
            raise Unreadable(who_can_see.where_the_page_is(product_name(config), chosen)) from error

    async def tell(chosen: Language, model: str, answered: str | None) -> str:
        alone = await private()
        provider_named = alone and administrator
        here, told, page, built_by = await _told(app, provider_named, chosen, user_id=user_id if alone else None, listens=listens)
        return "\n\n".join(
            (
                who_can_see.in_words(page, speaking=speaking),
                who_can_see.model_in_words(model, answered),
                *([who_can_see.builders_in_words(built_by, chosen)] if built_by else []),
                *([f"# What is included\n{told['included']}"] if provider_named and told.get("included") else []),
                *([] if speaking else [who_can_see.where_the_page_is(here.product, chosen)]),
                # Said to everybody alike, so that it doesn't tell whether there are any.
                *([] if alone else ["# Not said here\nThis chat has other readers. Personal services are therefore missing here; each person sees theirs on the page itself."]),
                who_can_see.rules(here, administrator=provider_named),
            )
        )

    return read


def bind_for_the_ai(request: Any, config: AppConfig, user_id: str | None, *, thread_id: str, origin: Mapping[str, str] | None, alone: bool, locale: str | None) -> Callable[[str, str | None], Awaitable[str]] | None:
    """For a run a signed-in person started by writing in the browser or in a chat app; None for any other.

    *alone*: there is no synth, which could be joined by more people or repeat
    things from memory. In a chat with a synth, from a chat app or with other
    readers the answer is reduced to what every colleague may know. Since sharing
    can happen between two questions, this is checked per call.
    """
    from app.gateway.company_connection_runs import admitted_web_chat_request

    in_browser = admitted_web_chat_request(request)
    in_app = origin is not None and origin.get("kind") == "im_channel"
    if not where_text_goes.WHERE_TEXT_GOES_READY or user_id is None or not (in_browser or in_app):
        return None
    app = request.app
    administrator = getattr(getattr(request.state, "user", None), "system_role", None) == "admin"

    async def private() -> bool:
        return in_browser and alone and await nobody_else_reads(app, thread_id, user_id)

    async def language() -> Language:
        chosen = locale
        if chosen is None:
            from app.channels.reply_locale import resolve_reply_locale, supported_locale
            from deerflow.persistence.engine import get_session_factory

            fallback = supported_locale(getattr(config.channel_connections, "notification_locale", None))
            try:
                chosen = await resolve_reply_locale(user_id, session_factory=get_session_factory(), default_locale=fallback)
            except Exception:
                logger.warning("The language of a person's answers could not be read", exc_info=True)
                chosen = fallback or "en-US"
        return "zh" if chosen.startswith("zh") else "en"

    return for_the_ai(app, config, administrator=administrator, private=private, language=language, speaking=in_browser, user_id=user_id, listens=in_browser and server_listens(request, config))


def server_listens(request: Any, config: AppConfig) -> bool:
    """Whether the server takes this person's recordings, so the browser doesn't."""
    from app.gateway.routers.voice_input import composer_voice_allowed

    return getattr(config, "voice_input", None) is not None and composer_voice_allowed(request)
