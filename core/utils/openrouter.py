from urllib.parse import urlsplit

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_HEADERS = {
    "HTTP-Referer": "https://videolingo.io",
    "X-OpenRouter-Title": "VideoLingo",
    "X-Title": "VideoLingo",
}


def is_openrouter_url(url):
    """Return True when url points to openrouter.ai."""
    host = (urlsplit(str(url or "").strip()).hostname or "").lower()
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def openrouter_headers(url):
    """Return OpenRouter app attribution headers when url targets OpenRouter."""
    return dict(OPENROUTER_HEADERS) if is_openrouter_url(url) else {}
