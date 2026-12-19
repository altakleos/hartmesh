"""Searches a test adds to the configuration: each raises with a secret and the question in its text."""

from langchain.tools import tool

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
