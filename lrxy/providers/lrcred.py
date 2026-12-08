"""LRC.RED API client for fetching word-synchronized lyrics.

Searches LRC.RED's catalog by track metadata, then downloads the matching
lyrics by ISRC. Responses are processed into lrxy's standardized format.

The API requires these metadata fields for a successful lookup:
- artist: Primary artist name
- title: Track title
- album: Album title
- duration: Track duration in seconds (as string)

Note:
    LRC.RED returns extended LRC with word-level timestamps when available,
    so the lyrics can be embedded directly or converted to other formats.
"""

import json
import logging
import re
from difflib import SequenceMatcher

import requests

from .types import MetadataParams, ProviderResponse, LyricData


SEARCH_API: str = "https://lrc.red/search.json"
LYRICS_API: str = "https://lrc.red/s/{isrc}.lrc"
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "lrxy (+https://github.com/pxeemo/lrxy; pxeemo@gmail.com)",
}
WORD_TIMESTAMP = re.compile(r"<\d{1,2}(?::\d{2})+\.\d+>")
LINE_TIMESTAMP = re.compile(r"\[\d{1,2}(?::\d{2})+\.\d+\]")
logger = logging.getLogger(__name__)


def _normalize(text: str | None) -> str:
    """Normalize a string so metadata from different sources can be compared."""
    text = (text or "").casefold()
    text = re.sub(r"[\(\[].*?[\)\]]", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _similarity(left: str | None, right: str | None) -> float:
    return SequenceMatcher(None, _normalize(left), _normalize(right)).ratio()


def _duration_seconds(value: str | float | None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _best_hit(params: MetadataParams, hits: list[dict]) -> dict:
    """Pick the search result that best matches the local track metadata."""
    local_duration = _duration_seconds(params.get("duration"))
    best_hit = hits[0]
    best_score = float("-inf")

    for hit in hits:
        score = (
            _similarity(params["title"], hit.get("title")) * 2
            + _similarity(params["artist"], hit.get("artist")) * 2
            + _similarity(params["album"], hit.get("album")) * 0.5
        )
        hit_duration = _duration_seconds(hit.get("duration"))
        if local_duration is not None and hit_duration is not None:
            score -= min(abs(local_duration - hit_duration) / 30, 2)

        if score > best_score:
            best_score = score
            best_hit = hit

    return best_hit


def lrcred_api(params: MetadataParams) -> ProviderResponse:
    """Fetch lyrics from LRC.RED using track metadata.

    Args: params (MetadataParams): Dictionary containing track metadata with keys:
        artist (str): artist name
        title (str): track title
        album (str): album name
        duration (str): track duration in seconds

    Returns: Standardized APIResponse structure with consistent fields (LyricData):
        success (bool): Indicating overall operation success
        error (str | None): Error category (only when success=False)
        message (str | None): Detailed error description (only when success=False)
        data (LyricData | None): Lyric data dictionary (only when success=True)

    Example:
        ```python
        from lrxy.providers import lrcred_api

        result = lrcred_api({
            "artist": "Radiohead",
            "title": "No Surprises",
            "album": "OK Computer",
            "duration": "216"
        })

        if result['success']:
            print(f"Lyrics found with {result['data']['timing']} timing")
        else:
            print(f"Error ({result['error']}): {result['message']}")
        ```
    """
    result: ProviderResponse = {
        "success": False,
        "error": None,
        "message": None,
        "data": None,
    }
    query = " ".join(filter(None, [params["title"], params["artist"]]))

    try:
        response = requests.get(
            SEARCH_API,
            params={"q": query},
            headers=HEADERS,
            timeout=10.0,
        )
        response.raise_for_status()
        hits = response.json().get("hits") or []
        logger.debug("Search hits: %s\n", json.dumps(hits))

        if not hits:
            result["error"] = "notfound"
            result["message"] = "No music found for the given track metadata"
            return result

        isrc = _best_hit(params, hits)["isrc"]
        response = requests.get(
            LYRICS_API.format(isrc=isrc),
            headers=HEADERS,
            timeout=10.0,
        )
        response.raise_for_status()
        lyric = response.text
        logger.debug("Track's lyric: %s\n", lyric)

        has_lyric = bool(lyric.strip())
        timing = None
        if has_lyric:
            if WORD_TIMESTAMP.search(lyric):
                timing = "Word"
            elif LINE_TIMESTAMP.search(lyric):
                timing = "Line"
            else:
                timing = "None"

        lyric_data: LyricData = {
            "format": "lrc",
            "timing": timing,
            "instrumental": False,
            "hasLyric": has_lyric,
            "lyric": lyric if has_lyric else None,
        }

        result["success"] = True
        result["data"] = lyric_data

    except requests.exceptions.RequestException as e:
        if e.response is not None and e.response.status_code == 404:
            result["error"] = "notfound"
            result["message"] = "No music found for the given track metadata"
        else:
            result["error"] = "network"
            result["message"] = f"Failed to fetch: {e}"

    return result
