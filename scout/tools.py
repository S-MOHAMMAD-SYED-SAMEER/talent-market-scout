"""The jobs API exposed as a LangChain tool, so the model can decide how to use it."""

from langchain_core.tools import BaseTool, tool

from scout.jsearch import JSearchClient, JSearchError
from scout.schemas import DatePosted


def search_query(title: str, location: str) -> str:
    """The query format is fixed here, so the same search always hits the cache."""
    return f"{title} jobs in {location}"


def make_search_jobs_tool(client: JSearchClient) -> BaseTool:
    """Build the tool around this run's client."""

    @tool(response_format="content_and_artifact")
    def search_jobs(
        title: str,
        location: str,
        country: str,
        num_pages: int = 1,
        date_posted: DatePosted = "all",
        remote_only: bool = False,
    ) -> tuple[str, dict]:
        """Search real job postings for ONE job title in ONE location.

        Args:
            title: One job title, e.g. "data analyst".
            location: City, state or country, e.g. "Bangalore" or "Austin, Texas".
            country: Two-letter country code, e.g. "in" or "us".
            num_pages: 1 or 2. Each page has up to 10 postings and costs one credit.
            date_posted: How recent the postings must be.
            remote_only: True to return only remote jobs.
        """
        query = search_query(title, location)
        search = {"query": query, "country": country, "pages": num_pages}
        try:
            postings = client.search(query, country, num_pages, date_posted, remote_only)
        except JSearchError as error:
            return f"Search failed: {error}", {"search": search, "postings": [], "error": str(error)}

        # The model sees a short text; Python gets the full postings in the artifact.
        text = f"Found {len(postings)} postings for '{query}'"
        return text, {"search": search, "postings": postings, "error": None}

    return search_jobs
