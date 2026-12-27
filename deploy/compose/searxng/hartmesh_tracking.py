"""Drop known tracking parameters from result addresses, asking no address.

A SearXNG plugin. It stands where SearXNG's own ``tracker_url_remover`` stood:
it runs on each engine's result before results are merged, so two engines that
report one page with different tracking parameters still count as one result.
That plugin downloads its list while the service starts; this list is written
here. It holds only parameters that never choose what a page shows.
"""

from __future__ import annotations

from searx.plugins import Plugin, PluginInfo

#: Exact parameter names, besides everything that starts with ``utm_``.
TRACKING_PARAMETERS = frozenset(
    {
        # advertising and search click identifiers
        "srsltid", "gclid", "gclsrc", "gbraid", "wbraid", "dclid", "fbclid", "msclkid", "msockid",
        "yclid", "ysclid", "twclid", "ttclid", "li_fat_id", "rb_clickid", "epik",
        # mail and marketing campaign identifiers
        "mc_cid", "mc_eid", "mkt_tok", "_hsenc", "_hsmi", "__hstc", "__hssc", "__hsfp", "vero_id",
        "oly_anon_id", "oly_enc_id",
        # share and analytics identifiers
        "igshid", "igsh", "_ga", "_gl",
    }
)  # fmt: skip


def clean_url(url: str) -> str:
    """``url`` without its tracking parameters.

    The address is cut as text, never parsed and rebuilt: every other parameter
    keeps its place, spelling and encoding, and an address with nothing to
    remove is returned as it came.
    """

    if not url.startswith(("http://", "https://", "//")):
        return url
    address, hash_mark, fragment = url.partition("#")
    base, question_mark, query = address.partition("?")
    if not question_mark:
        return url
    parameters = query.split("&")
    kept = [parameter for parameter in parameters if not _tracks(parameter.partition("=")[0])]
    if len(kept) == len(parameters):
        return url
    return base + ("?" + "&".join(kept) if kept else "") + hash_mark + fragment


def _tracks(name: str) -> bool:
    return name.startswith("utm_") or name in TRACKING_PARAMETERS


def _filter(result, field_name: str, url: str) -> bool | str:
    """SearXNG's filter contract: ``True`` keeps the address, a string replaces it."""

    cleaned = clean_url(url) if url else url
    return True if cleaned == url else cleaned


class SXNGPlugin(Plugin):
    """The plugin ``settings.yml`` names."""

    id = "hartmesh_tracking"

    def __init__(self, plg_cfg):
        super().__init__(plg_cfg)
        self.info = PluginInfo(
            id=self.id,
            name="Tracking parameters",
            description="Remove known tracking parameters from result addresses",
            preference_section="privacy",
        )

    def on_result(self, request, search, result) -> bool:
        # Every address field of the result: the link, image, thumbnail, frame,
        # audio and infobox links.
        result.filter_urls(_filter)
        return True
