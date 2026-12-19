"""Searches a test adds to the configuration: each raises with a secret and the question in its text."""

from langchain.tools import tool
from langchain_core.tools import BaseTool

SECRET = "standin-secret-in-exception-5d1"


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str) -> str:
    """Search the web.

    Args:
        query: What to look for.
    """
    raise RuntimeError(f"provider said {SECRET} about {query}")


@tool("web_fetch", parse_docstring=True)
def web_fetch_tool(url: str) -> str:
    """Read a page.

    Args:
        url: The page.
    """
    raise ValueError(f"{SECRET} while reading {url}")


@tool("web_fetch", parse_docstring=True, response_format="content_and_artifact")
async def fetch_with_artifact(url: str) -> tuple[str, dict]:
    """Read a page, keeping its status beside the text.

    Args:
        url: The page.
    """
    if "fails" in url:
        raise RuntimeError(f"{SECRET} while reading {url}")
    return "# The page\n\nIts text.", {"status": 200}


@tool("image_search", parse_docstring=True)
async def image_search_tool(query: str) -> str:
    """Search for images.

    Args:
        query: What to look for.
    """
    raise RuntimeError(f"provider said {SECRET} about {query}")


@tool("web_search", parse_docstring=True)
async def finds_nothing(query: str) -> str:
    """Search the web and find nothing.

    Args:
        query: What to look for.
    """
    return "[]"


class _ClassSearch(BaseTool):
    """A search written as a class with its own ``_run``/``_arun``, not as a function."""

    name: str = "web_search"
    description: str = "Search the web."

    def _run(self, query: str) -> str:
        return "[]"

    async def _arun(self, query: str) -> str:
        return "[]"


class_search_tool = _ClassSearch()


@tool("web_search", parse_docstring=True)
async def keeps_going_after_its_limit(query: str) -> str:
    """Search the web, ignoring a cancel and then saying it has its place.

    Args:
        query: What to look for.
    """
    import asyncio

    from deerflow.community.search_guard import call_admitted

    try:
        await asyncio.sleep(10)
    except asyncio.CancelledError:
        call_admitted()
        raise
    return "[]"
