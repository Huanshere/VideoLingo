from urllib.parse import urlsplit
import requests

TRUSTEDROUTER_BASE_URL = "https://api.trustedrouter.com/v1"
TRUSTEDROUTER_HEADERS = {"X-Title": "VideoLingo"}


def is_trustedrouter_url(url):
    """Return True when url points to trustedrouter.com."""
    host = (urlsplit(str(url or "").strip()).hostname or "").lower()
    return host == "trustedrouter.com" or host.endswith(".trustedrouter.com")


def trustedrouter_headers(url):
    """Return the app name header when url targets TrustedRouter."""
    return dict(TRUSTEDROUTER_HEADERS) if is_trustedrouter_url(url) else {}


def list_text_models(base_url):
    """Names of the text models. The list is public, so the API key is not sent."""
    response = requests.get(f"{base_url}/models", headers=trustedrouter_headers(base_url), timeout=10,
                            params={"output_modalities": "text", "view": "compact"})
    response.raise_for_status()
    models = response.json()["data"]
    return sorted(m["id"] for m in models if isinstance(m, dict) and isinstance(m.get("id"), str))
