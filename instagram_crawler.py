import json
import re
import sys
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from curl_cffi import requests as curl_requests
import httpx
import jmespath
from bs4 import BeautifulSoup
from sns_core import SocialPost, PostAuthor


INSTAGRAM_EPOCH_MS = 1314220021721
EMBED_IMPERSONATE_PROFILES = ("chrome", "safari", "edge")

EMBED_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9",
    "cache-control": "no-cache",
    "pragma": "no-cache",
    "upgrade-insecure-requests": "1",
}


def _safe_print(msg: str) -> None:
    """Print message safely without throwing UnicodeEncodeError on Windows cp950 console."""
    try:
        print(msg)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(msg.encode(encoding, errors="replace").decode(encoding, errors="replace"))


def parse_post(data: Dict) -> Dict:
    print(f"parsing post data {data.get('shortcode')}")
    result = jmespath.search("""{
        id: id,
        shortcode: shortcode,
        src: display_url,
        video_url: video_url,
        taken_at: taken_at_timestamp,
        is_video: is_video,
        captions: edge_media_to_caption.edges[0].node.text,
        username: owner.username,
        full_name: owner.full_name,
        profile_pic_url: owner.profile_pic_url,
        videos_url: edge_sidecar_to_children.edges[?node.is_video==`true`].node.video_url,
        images_url: edge_sidecar_to_children.edges[?node.is_video==`false`].node.display_url,
        sidecar_media: edge_sidecar_to_children.edges[].node.{is_video: is_video, display_url: display_url, video_url: video_url}
    }""", data)
    return result


def fetch_data_from_graphql(url):
    pattern = r"/(reel|reels|p)/([^/]+)/?"
    match = re.search(pattern, url)

    if not match:
        return None
    shortcode = match.group(2)
    response_dict = scrape_post_by_graphql(shortcode)
    if not response_dict:
        response_dict = scrape_post_by_embed(shortcode)
    if not response_dict:
        return None

    post_dict = parse_post(response_dict)
    images_url = []
    videos_url = []
    media_items: list[tuple[str, bool]] = []

    if post_dict.get("is_video"):
        video_url = post_dict.get("video_url")
        if video_url:
            videos_url.append(video_url)
            media_items.append((video_url, True))
        else:
            # Video URL is unavailable (e.g. copyright-restricted Reel via embed endpoint);
            # return None so the caller can fall back to an alternative preview URL.
            print(f"Instagram video_url missing for {shortcode}, falling back")
            return None
    else:
        sidecar_media = post_dict.get("sidecar_media") or []
        if sidecar_media:
            for item in sidecar_media:
                if not isinstance(item, dict):
                    continue
                if item.get("is_video"):
                    v_url = item.get("video_url")
                    if v_url:
                        videos_url.append(v_url)
                        media_items.append((v_url, True))
                else:
                    i_url = item.get("display_url")
                    if i_url:
                        images_url.append(i_url)
                        media_items.append((i_url, False))
        else:
            images_url = post_dict.get("images_url") or []
            videos_url = post_dict.get("videos_url") or []
            if not images_url and post_dict.get("src"):
                images_url.append(post_dict.get("src"))
            media_items = [(u, False) for u in images_url if u] + [(u, True) for u in videos_url if u]

    images_url = [u for u in images_url if u]
    videos_url = [u for u in videos_url if u]
        
    taken_at_timestamp = post_dict.get('taken_at')
    if not taken_at_timestamp:
        taken_at_timestamp = _timestamp_from_media_id(post_dict.get('id'))
    created_at = datetime.fromtimestamp(taken_at_timestamp) if taken_at_timestamp else None

    username = (post_dict.get('username') or '').strip()
    full_name = (post_dict.get('full_name') or '').strip()
    if not full_name and username:
        full_name = scrape_full_name_from_page(url) or ''

    if full_name and username:
        author_name = f"{full_name} (@{username})"
    else:
        author_name = username or full_name

    post = SocialPost(post_link=url,
                      author=PostAuthor(name=author_name,
                                        url=post_dict['profile_pic_url']),
                      text=post_dict['captions'], images=images_url, videos=videos_url,
                      created_at=created_at)
    post.media_items = media_items
    return post


def _timestamp_from_media_id(media_id: Any) -> Optional[float]:
    """Decode Unix timestamp (seconds) from Instagram 64-bit Snowflake media ID."""
    if media_id is None:
        return None
    try:
        numeric_id = int(str(media_id).split("_", 1)[0])
        if numeric_id <= 0:
            return None
        ts_seconds = ((numeric_id >> 23) + INSTAGRAM_EPOCH_MS) / 1000.0
        if ts_seconds <= INSTAGRAM_EPOCH_MS / 1000.0:
            return None
        return ts_seconds
    except (ValueError, TypeError):
        return None


def _extract_full_name_from_og_title(html: str) -> Optional[str]:
    """Extract Instagram display name from og:title meta tag (e.g. 'Name on Instagram: ...')."""
    soup = BeautifulSoup(html, "lxml")
    og_title = soup.find("meta", property="og:title")
    content = (og_title.get("content") if og_title else None) or ""
    match = re.match(r"^(.+?)\s+on Instagram(?::|$)", content.strip())
    if not match:
        return None
    full_name = match.group(1).strip()
    return full_name or None


def scrape_full_name_from_page(url: str) -> Optional[str]:
    """Best-effort fetch of Instagram display name from post page og:title."""
    try:
        result = curl_requests.get(
            url,
            headers=EMBED_HEADERS,
            impersonate="chrome",
            timeout=5,
        )
        if result.status_code == 200 and result.text:
            return _extract_full_name_from_og_title(result.text)
    except Exception as e:
        _safe_print(f"scrape_full_name_from_page failed ({url}): {e}")
    return None


def scrape_post_by_graphql(shortcode: str) -> Dict:
    print(f"scraping instagram post via graphql: {shortcode}")
    doc_id = "10015901848480474"
    url = f"https://www.instagram.com/graphql/query/?doc_id={doc_id}&variables={quote(json.dumps({'shortcode': shortcode}))}"
    headers = {
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://www.instagram.com",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "X-Ig-App-Id": "936619743392459"
    }
    try:
        result = httpx.get(
            url=url,
            headers=headers,
            timeout=30.0
        )
        if result.status_code == 200:
            data = json.loads(result.content)
            data_dict = data.get("data", {})
            media = data_dict.get("xdt_shortcode_media") or data_dict.get("shortcode_media")
            if not media:
                _safe_print(f"scrape_post_by_graphql returned empty media for {shortcode}")
            return media
        _safe_print(f"scrape_post_by_graphql returned status={result.status_code} for {shortcode}")
    except Exception as e:
        _safe_print(f"scrape_post_by_graphql failed: {e}")
    return None


def _extract_embed_shortcode_media(html: str) -> Tuple[Optional[Dict], str]:
    """Parse shortcode_media from Instagram /embed/captioned HTML."""
    soup = BeautifulSoup(html, "lxml")
    script_tags = soup.find_all("script", string=re.compile(r"s\.handle"))
    if not script_tags:
        return None, "missing_s_handle_script"

    found_json = False
    found_context = False
    for script_tag in script_tags:
        match = re.search(r"s\.handle\((\{.*?\})\);", script_tag.string or "", re.DOTALL)
        if not match:
            continue
        found_json = True
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None, "invalid_s_handle_json"

        for entry in data.get("require", []):
            if not isinstance(entry, list) or len(entry) < 4 or not isinstance(entry[3], list):
                continue
            for item in entry[3]:
                if not isinstance(item, dict):
                    continue
                context_json = item.get("contextJSON")
                if not context_json:
                    continue
                found_context = True
                try:
                    context_dict = json.loads(context_json)
                except json.JSONDecodeError:
                    continue
                gql_data = context_dict.get("gql_data")
                if isinstance(gql_data, dict) and gql_data.get("shortcode_media"):
                    return gql_data["shortcode_media"], "ok"

    if not found_json:
        return None, "missing_s_handle_json"
    if not found_context:
        return None, "missing_context_json"
    return None, "empty_gql_data"


def scrape_post_by_embed(
    shortcode: str,
    max_retries: int = 3,
    retry_delay: float = 1.5,
) -> Optional[Dict]:
    url = f"https://www.instagram.com/p/{shortcode}/embed/captioned"

    for attempt in range(max_retries):
        profile = EMBED_IMPERSONATE_PROFILES[attempt % len(EMBED_IMPERSONATE_PROFILES)]
        try:
            result = curl_requests.get(
                url,
                headers=EMBED_HEADERS,
                impersonate=profile,
                timeout=15,
            )
            final_url = str(getattr(result, "url", url))
            if result.status_code != 200:
                body_preview = (result.text or "")[:200].replace("\n", " ")
                _safe_print(
                    f"Instagram embed 抓取失敗 (attempt {attempt + 1}/{max_retries}, profile={profile}): "
                    f"shortcode={shortcode}, status={result.status_code}, "
                    f"final_url={final_url}, preview={body_preview!r}"
                )
            else:
                media, reason = _extract_embed_shortcode_media(result.text)
                if media:
                    return media
                _safe_print(
                    f"Instagram embed 解析失敗 (attempt {attempt + 1}/{max_retries}, profile={profile}): "
                    f"shortcode={shortcode}, status={result.status_code}, "
                    f"final_url={final_url}, reason={reason}"
                )
        except Exception as e:
            _safe_print(
                f"Instagram embed 請求例外 (attempt {attempt + 1}/{max_retries}, profile={profile}): "
                f"shortcode={shortcode}, error={e}"
            )

        if attempt < max_retries - 1 and retry_delay > 0:
            time.sleep(retry_delay)

    return None


if __name__ == "__main__":
    print(fetch_data_from_graphql("https://www.instagram.com/reel/DbidTrgzTtZ/"))