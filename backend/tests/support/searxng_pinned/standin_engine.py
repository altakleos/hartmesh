"""A SearXNG engine that asks one local stand-in source and passes its rows on.

Mounted into the pinned image by ``test_searxng_pinned_sources.py``. The
instance treats it like any engine: a 403 from the source is "access denied"
and sets the engine aside for a time.
"""

from json import loads

categories = ["general"]
paging = False
search_url = None


def request(query, params):
    params["url"] = search_url
    return params


def response(resp):
    return [dict(row) for row in loads(resp.text)["results"]]
