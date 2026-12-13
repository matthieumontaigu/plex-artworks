import re

from client.apple_tv.item import AppleTVItem
from client.apple_tv.search_utils import parse_search_title


def parse_agent_search_item(result: object) -> AppleTVItem | None:
    document = result.get("document") if isinstance(result, dict) else None
    fields = document.get("derivedStructData") if isinstance(document, dict) else None
    if not isinstance(fields, dict):
        return None

    url = fields.get("link")
    if not isinstance(url, str):
        return None

    markdown_link = re.fullmatch(r"\[[^\]]*\]\((https://[^\s]+)\)", url)
    if markdown_link:
        url = markdown_link[1]

    title = parse_search_title(fields.get("title") or fields.get("htmlTitle"))
    return AppleTVItem(url=url, title=title)
