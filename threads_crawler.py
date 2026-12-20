import asyncio
import json
import re
import sys
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse, urlunparse

from curl_cffi import requests as curl_requests
import jmespath
from nested_lookup import nested_lookup
from selectolax.parser import HTMLParser
from sns_core import PostAuthor, SocialPost


def _safe_print(msg: str) -> None:
    """Print message safely without throwing UnicodeEncodeError on Windows cp950 console."""
    try:
        print(msg)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(msg.encode(encoding, errors="replace").decode(encoding, errors="replace"))


class MediaType(Enum):
    IMAGE = 1
    VIDEO = 2
    CAROUSEL_ALBUM = 8
    TEXT_POST = 19


DEFAULT_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9",
    "cache-control": "no-cache",
    "pragma": "no-cache",
    "upgrade-insecure-requests": "1",
}

THREADS_ERROR_MARKERS = (
    "Not all who wander are lost, but this page is",
    "The link's not working or the page is gone",
)

THREADS_GRAPHQL_DOC_ID = "7448594591874178"
THREADS_GRAPHQL_LSD = "hgmSkqDnLNFckqa7t1vJdn"
THREADS_GRAPHQL_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/114.0.0.0 Safari/537.36"
    ),
    "X-Fb-Lsd": THREADS_GRAPHQL_LSD,
    "X-Ig-App-Id": "238260118697367",
}


def parse_thread(data: Dict[str, Any]) -> Dict[str, Any]:
    """Parse Threads post JSON dataset for the most important fields."""
    result = jmespath.search(
        """{
        text: caption.text,
        published_on: taken_at,
        id: id,
        pk: pk,
        code: code,
        username: user.username,
        full_name: user.full_name,
        user_pic: user.profile_pic_url,
        user_pk: user.pk,
        user_id: user.id,
        carousel_media: carousel_media,
        attachment: text_post_app_info.link_preview_attachment.url,
        post_image: image_versions2.candidates[0].url,
        post_video: video_versions[0].url,
        media_type: media_type,
        linked_inline_media: text_post_app_info.linked_inline_media,
        snippet_attachment_info: text_post_app_info.snippet_attachment_info,
        share_info: text_post_app_info.share_info,
        is_spoiler_media: text_post_app_info.is_spoiler_media,
        text_fragments: text_post_app_info.text_fragments.fragments,
        permalink: permalink
    }""",
        data,
    )

    all_images, all_videos, all_attachments = extract_all_media(result)
    media_items = _extract_ordered_media(result)
    text_attachment, snippet_link = _extract_snippet_attachment(result.get("snippet_attachment_info"))
    if snippet_link and snippet_link not in all_attachments:
        all_attachments.append(snippet_link)

    is_spoiler_media = bool(result.get("is_spoiler_media"))
    if not is_spoiler_media:
        for media in result.get("carousel_media") or []:
            if isinstance(media, dict) and (media.get("text_post_app_info") or {}).get("is_spoiler_media"):
                is_spoiler_media = True
                break

    result["text"] = _apply_text_fragment_spoilers(result.get("text"), result.get("text_fragments"))
    result["is_spoiler_media"] = is_spoiler_media
    result["all_images"] = all_images
    result["all_videos"] = all_videos
    result["all_attachments"] = all_attachments
    result["media_items"] = media_items
    result["text_attachment"] = text_attachment
    
    if result.get("permalink"):
        result["url"] = result["permalink"]
    elif result.get("username") and result.get("code"):
        result["url"] = f"https://www.threads.com/@{result['username']}/post/{result['code']}"
    else:
        result["url"] = ""

    print(f"Parsed thread: username={result.get('username')}, code={result.get('code')}")
    return result


def extract_all_media(result: Dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    all_images: list[str] = []
    all_videos: list[str] = []
    all_attachments: list[str] = []

    media_type = result.get("media_type")

    if media_type == MediaType.IMAGE.value:
        if result.get("post_image") and not result.get("post_video"):
            all_images.append(result["post_image"])

    elif media_type == MediaType.VIDEO.value:
        if result.get("post_video"):
            all_videos.append(result["post_video"])

    elif media_type == MediaType.CAROUSEL_ALBUM.value:
        for media in result.get("carousel_media", []):
            if media.get("video_versions"):
                all_videos.append(media["video_versions"][0]["url"])
            else:
                all_images.append(media["image_versions2"]["candidates"][0]["url"])

    elif media_type == MediaType.TEXT_POST.value:
        linked_inline_media = result.get("linked_inline_media")
        if linked_inline_media:
            linked_media_type = linked_inline_media.get("media_type")
            if linked_media_type == MediaType.VIDEO.value:
                all_videos.append(linked_inline_media["video_versions"][0]["url"])
            elif linked_media_type == MediaType.IMAGE.value:
                all_images.append(linked_inline_media["image_versions2"]["candidates"][0]["url"])
            elif linked_media_type == MediaType.CAROUSEL_ALBUM.value:
                for media in linked_inline_media.get("carousel_media", []):
                    if media.get("video_versions"):
                        all_videos.append(media["video_versions"][0]["url"])
                    else:
                        all_images.append(media["image_versions2"]["candidates"][0]["url"])
        elif result.get("attachment"):
            all_attachments.append(extract_original_url(result["attachment"]))

    return all_images, all_videos, all_attachments


def _extract_ordered_media(result: Dict[str, Any]) -> list[tuple[str, bool]]:
    """Extract ordered (url, is_video) pairs matching the original Threads post order."""
    ordered: list[tuple[str, bool]] = []
    media_type = result.get("media_type")

    if media_type == MediaType.IMAGE.value:
        if result.get("post_image") and not result.get("post_video"):
            ordered.append((result["post_image"], False))
    elif media_type == MediaType.VIDEO.value:
        if result.get("post_video"):
            ordered.append((result["post_video"], True))
    elif media_type == MediaType.CAROUSEL_ALBUM.value:
        for media in result.get("carousel_media", []):
            if media.get("video_versions"):
                ordered.append((media["video_versions"][0]["url"], True))
            else:
                ordered.append((media["image_versions2"]["candidates"][0]["url"], False))
    elif media_type == MediaType.TEXT_POST.value:
        linked_inline_media = result.get("linked_inline_media")
        if linked_inline_media:
            linked_media_type = linked_inline_media.get("media_type")
            if linked_media_type == MediaType.VIDEO.value:
                ordered.append((linked_inline_media["video_versions"][0]["url"], True))
            elif linked_media_type == MediaType.IMAGE.value:
                ordered.append((linked_inline_media["image_versions2"]["candidates"][0]["url"], False))
            elif linked_media_type == MediaType.CAROUSEL_ALBUM.value:
                for media in linked_inline_media.get("carousel_media", []):
                    if media.get("video_versions"):
                        ordered.append((media["video_versions"][0]["url"], True))
                    else:
                        ordered.append((media["image_versions2"]["candidates"][0]["url"], False))

    return ordered


def _is_spoiler_fragment(fragment: Dict[str, Any]) -> bool:
    """Return True if a Threads text fragment is marked as a spoiler."""
    if str(fragment.get("fragment_type") or "").lower() == "spoiler":
        return True
    styling_info = fragment.get("styling_info")
    if isinstance(styling_info, dict):
        styling_types = styling_info.get("styling_types") or []
        if any(str(t).upper() == "SPOILER" for t in styling_types):
            return True
    return False


def _apply_text_fragment_spoilers(
    fallback_text: Optional[str],
    fragments: Optional[list[Dict[str, Any]]],
) -> Optional[str]:
    """Wrap Threads spoiler text fragments in Discord ||...|| syntax when present."""
    if not isinstance(fragments, list) or not fragments:
        return fallback_text

    valid_fragments = [frag for frag in fragments if isinstance(frag, dict)]
    if not valid_fragments or not any(_is_spoiler_fragment(frag) for frag in valid_fragments):
        return fallback_text

    parts: list[str] = []
    for frag in valid_fragments:
        piece = frag.get("plaintext") or ""
        if not piece:
            continue
        if _is_spoiler_fragment(frag):
            safe_piece = piece.replace("||", "|\u200b|")
            parts.append(f"||{safe_piece}||")
        else:
            parts.append(piece)

    rendered = "".join(parts)
    return rendered if rendered else fallback_text


def _extract_snippet_attachment(
    snippet_info: Optional[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Extract Threads text attachment (snippet_attachment_info) text, optional title, and optional link."""
    if not isinstance(snippet_info, dict):
        return None, None

    fragments = (snippet_info.get("text_fragments") or {}).get("fragments") or []
    parts = [
        frag.get("plaintext") or ""
        for frag in fragments
        if isinstance(frag, dict)
    ]
    raw_text = "".join(parts)
    text = (_apply_text_fragment_spoilers(raw_text, fragments) or "").strip()
    title = (snippet_info.get("title") or "").strip() or None

    link_preview = snippet_info.get("link_preview_attachment")
    link_url = None
    if isinstance(link_preview, dict) and link_preview.get("url"):
        link_url = extract_original_url(link_preview["url"])

    if not text and not title:
        return None, link_url

    return {"title": title, "text": text}, link_url


def extract_original_url(threads_url: str) -> str:
    parsed_url = urlparse(threads_url)
    query_params = parse_qs(parsed_url.query)
    u_param = query_params.get("u")
    if u_param and u_param[0]:
        return unquote(u_param[0])
    return threads_url


def to_fzthreads_url(url: str) -> str:
    """Rewrite Threads URLs to fzthreads.com for fallback Discord preview embedding."""
    pattern = r"threads\.com/@([\w.]+)/post/([\w-]+)"
    match = re.search(pattern, url)
    if match:
        username, post_code = match.groups()
        return f"https://www.fzthreads.com/@{username}/post/{post_code}"

    # If it is a share link or short link, attempt fast redirect resolution
    if "/t/" in url or "/share/" in url:
        try:
            response = curl_requests.get(
                url,
                headers=DEFAULT_HEADERS,
                impersonate="chrome",
                allow_redirects=False,
                timeout=5,
            )
            redirect_loc = response.headers.get("location") or response.headers.get("Location")
            if redirect_loc:
                redirect_match = re.search(pattern, redirect_loc)
                if redirect_match:
                    username, post_code = redirect_match.groups()
                    return f"https://www.fzthreads.com/@{username}/post/{post_code}"
        except Exception:
            pass

    parsed_url = urlparse(url)
    netloc = parsed_url.netloc
    if "threads.com" in netloc:
        netloc = netloc.replace("threads.com", "fzthreads.com")
    else:
        return url

    return urlunparse(
        (
            parsed_url.scheme or "https",
            netloc,
            parsed_url.path,
            parsed_url.params,
            "",
            parsed_url.fragment,
        )
    )


to_alternative_threads_url = to_fzthreads_url


def _log_rate_limit_headers(response: Any, *, request_name: str, request_url: str) -> None:
    retry_after = response.headers.get("Retry-After")
    rate_limit_headers = {
        key: value
        for key, value in response.headers.items()
        if key.lower().startswith("x-ratelimit") or key.lower() in {"retry-after"}
    }
    print(
        f"{request_name} response status={response.status_code}, "
        f"url={request_url}, "
        f"retry_after={retry_after}, "
        f"rate_limit_headers={rate_limit_headers}"
    )


def _fetch_page_html(url: str) -> Tuple[str, str, int]:
    response = curl_requests.get(
        url,
        headers=DEFAULT_HEADERS,
        impersonate="chrome",
        timeout=30,
    )
    if response.status_code >= 400:
        _log_rate_limit_headers(response, request_name="Threads HTML fetch", request_url=url)
    response.raise_for_status()
    return response.text, str(response.url), response.status_code


def _shortcode_to_post_id(post_code: str) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    post_id = 0
    normalized_code = post_code.split("?")[0].replace("/", "").strip()

    for letter in normalized_code:
        post_id = post_id * 64 + alphabet.index(letter)

    return str(post_id)


def _fetch_thread_items_from_graphql(post_code: str) -> Tuple[list, int]:
    variables = json.dumps(
        {
            "check_for_unavailable_replies": True,
            "first": 10,
            "postID": _shortcode_to_post_id(post_code),
            "__relay_internal__pv__BarcelonaIsLoggedInrelayprovider": True,
            "__relay_internal__pv__BarcelonaIsThreadContextHeaderEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsThreadContextHeaderFollowButtonEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaUseCometVideoPlaybackEnginerelayprovider": False,
            "__relay_internal__pv__BarcelonaOptionalCookiesEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsViewCountEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaShouldShowFediverseM075Featuresrelayprovider": False,
        },
        separators=(",", ":"),
    )
    response = curl_requests.post(
        "https://www.threads.com/api/graphql",
        headers=THREADS_GRAPHQL_HEADERS,
        data={
            "variables": variables,
            "doc_id": THREADS_GRAPHQL_DOC_ID,
            "lsd": THREADS_GRAPHQL_LSD,
        },
        impersonate="chrome",
        timeout=30,
    )
    if response.status_code >= 400:
        _log_rate_limit_headers(
            response,
            request_name="Threads GraphQL fetch",
            request_url="https://www.threads.com/api/graphql",
        )
    response.raise_for_status()
    payload = response.json()

    errors = payload.get("errors") or []
    if errors:
        print(f"Threads GraphQL errors: {errors}")
        return [], response.status_code

    edges = jmespath.search("data.data.edges", payload) or []
    if not edges:
        return [], response.status_code

    thread_items = edges[0].get("node", {}).get("thread_items") or []
    return thread_items, response.status_code


def _extract_thread_items_from_html(html: str) -> list:
    parser = HTMLParser(html)
    thread_items = []

    for script in parser.css("script[type='application/json']"):
        content = script.text()
        if not content or '"ScheduledServerJS"' not in content:
            continue
        has_thread_items = "thread_items" in content
        has_media_post = '"text_post_app_info"' in content
        if not has_thread_items and not has_media_post:
            continue

        try:
            data = json.loads(content)
        except json.JSONDecodeError as error:
            print(f"JSON parse failed: {error}")
            continue

        if has_thread_items:
            thread_items.extend(nested_lookup("thread_items", data))

        if has_media_post:
            for media in nested_lookup("media", data):
                if isinstance(media, dict) and media.get("code") and isinstance(media.get("user"), dict):
                    thread_items.append({"post": media})

    return thread_items


def _extract_parent_posts_from_html(
    html: str,
    target_pk: Optional[Any],
    target_code: str,
) -> list[Dict[str, Any]]:
    """Extract ancestor/parent posts for a Threads reply from containing_thread in HTML."""
    if not target_pk:
        return []

    parser = HTMLParser(html)
    target_pk_str = str(target_pk)
    parent_posts: list[Dict[str, Any]] = []
    seen_codes: set[str] = {target_code}

    for script in parser.css("script[type='application/json']"):
        content = script.text()
        if not content or '"ScheduledServerJS"' not in content or "containing_thread" not in content:
            continue

        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            continue

        for media in nested_lookup("media", data):
            if not isinstance(media, dict) or str(media.get("pk")) != target_pk_str:
                continue
            tp_info = media.get("text_post_app_info")
            if not isinstance(tp_info, dict):
                continue
            containing_thread = tp_info.get("containing_thread")
            if not isinstance(containing_thread, dict):
                continue
            edges = (containing_thread.get("posts") or {}).get("edges") or []
            for edge in edges:
                node = (edge or {}).get("node") if isinstance(edge, dict) else None
                if not isinstance(node, dict):
                    continue
                code = node.get("code")
                if not code or code in seen_codes or not isinstance(node.get("user"), dict):
                    continue
                seen_codes.add(code)
                parent_posts.append(parse_thread(node))
            if parent_posts:
                return parent_posts

    return parent_posts


def _extract_html_title(html: str) -> str:
    parser = HTMLParser(html)
    title_node = parser.css_first("title")
    return title_node.text(strip=True) if title_node else ""


def _is_threads_error_page(html: str) -> bool:
    return any(marker in html for marker in THREADS_ERROR_MARKERS)


def _log_response_diagnostics(
    *,
    requested_url: str,
    final_url: str,
    status_code: int,
    html: str,
) -> None:
    title = _extract_html_title(html)
    preview = re.sub(r"\s+", " ", html)[:200]
    is_error_page = _is_threads_error_page(html)
    _safe_print(
        "Threads response diagnostics: "
        f"requested_url={requested_url}, "
        f"final_url={final_url}, "
        f"status_code={status_code}, "
        f"title={title!r}, "
        f"is_error_page={is_error_page}, "
        f"html_preview={preview!r}"
    )


def _find_matching_post(
    thread_items: list,
    username: str,
    post_code: str,
) -> Optional[Dict[str, Any]]:
    return next(
        (
            parse_thread(thread["post"])
            for item in thread_items
            for thread in (item if isinstance(item, list) else [item])
            if thread.get("post")
            and thread["post"].get("user")
            and thread["post"]["user"].get("username") == username
            and thread["post"].get("code") == post_code
        ),
        None,
    )


async def _try_graphql_fallback(username: str, post_code: str) -> Optional[Dict[str, Any]]:
    print("Trying Threads GraphQL fallback...")
    thread_items, status_code = await asyncio.to_thread(_fetch_thread_items_from_graphql, post_code)
    print(f"Threads GraphQL status_code={status_code}, thread_items={len(thread_items)}")

    if not thread_items:
        return None

    result = _find_matching_post(thread_items, username, post_code)
    if result:
        parent_posts: list[Dict[str, Any]] = []
        seen_codes: set[str] = {post_code}
        for item in thread_items:
            for thread in (item if isinstance(item, list) else [item]):
                post = thread.get("post") if isinstance(thread, dict) else None
                if not isinstance(post, dict):
                    continue
                code = post.get("code")
                if code == post_code:
                    break
                if code and code not in seen_codes and isinstance(post.get("user"), dict):
                    seen_codes.add(code)
                    parent_posts.append(parse_thread(post))
        result["parent_posts"] = parent_posts
        print("Threads GraphQL fallback parsed successfully")
    else:
        print("Threads GraphQL fallback did not find the target post")
    return result


async def _resolve_share_link(url: str) -> Optional[str]:
    """Fast resolution of Threads share links via HTTP redirect header."""
    def _fetch_redirect():
        response = curl_requests.get(
            url,
            headers=DEFAULT_HEADERS,
            impersonate="chrome",
            allow_redirects=False,
            timeout=10,
        )
        if response.status_code in (301, 302, 303, 307, 308):
            return response.headers.get("location") or response.headers.get("Location")
        return None

    try:
        return await asyncio.to_thread(_fetch_redirect)
    except Exception as error:
        print(f"Fast share link redirect resolution failed: {error}")
        return None


async def scrape_thread(url: str, max_retries: int = 2) -> dict:
    pattern = r"threads\.com/@([\w.]+)/post/([\w-]+)"
    match = re.search(pattern, url)
    username, post_code = match.groups() if match else (None, None)

    # Fast path for share links (/share/...)
    if not username or not post_code:
        redirect_loc = await _resolve_share_link(url)
        if redirect_loc:
            redirect_match = re.search(pattern, redirect_loc)
            if redirect_match:
                username, post_code = redirect_match.groups()
                print(f"Fast resolved share link: username={username}, post_code={post_code}")

    fetch_url = f"https://www.threads.com/@{username}/post/{post_code}" if (username and post_code) else url

    for attempt in range(max_retries):
        try:
            print(f"Fetch attempt {attempt + 1}/{max_retries}...")
            html, current_url, status_code = await asyncio.to_thread(_fetch_page_html, fetch_url)
            _log_response_diagnostics(
                requested_url=fetch_url,
                final_url=current_url,
                status_code=status_code,
                html=html,
            )

            # If username/post_code wasn't matched from initial URL (e.g. /share/ link), match from redirected URL
            if not username or not post_code:
                redirect_match = re.search(pattern, current_url)
                if redirect_match:
                    username, post_code = redirect_match.groups()
                    fetch_url = f"https://www.threads.com/@{username}/post/{post_code}"
                    print(f"Resolved URL to post: username={username}, post_code={post_code}")

            if not username or not post_code:
                print(f"Unable to extract username and post code from URL ({url}) or redirected URL ({current_url})")

            thread_items = _extract_thread_items_from_html(html)

            if thread_items and username and post_code:
                result = _find_matching_post(thread_items, username, post_code)
                if result:
                    result["parent_posts"] = _extract_parent_posts_from_html(
                        html,
                        result.get("pk"),
                        post_code,
                    )
                    print("Threads post parsed successfully from HTML")
                    return result

                print("Matching Threads post not found in payload")

            if username and post_code:
                graphql_result = await _try_graphql_fallback(username, post_code)
                if graphql_result:
                    return graphql_result
            else:
                print("No username/post_code available for GraphQL fallback")

            error_code = "threads_error_page" if _is_threads_error_page(html) else "no_thread_items"
            if error_code == "no_thread_items" and attempt < max_retries - 1:
                wait_time = 1.5
                print(f"Threads returned empty shell ({error_code}), retrying after {wait_time} seconds...")
                await asyncio.sleep(wait_time)
                continue

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            html_path = f"threads_page_{timestamp}.html"
            with open(html_path, "w", encoding="utf-8") as file:
                file.write(html)
            print(f"Saved debug HTML to {html_path}")
            return {
                "error": error_code,
                "url": current_url,
                "html_path": html_path,
                "status_code": status_code,
            }

        except Exception as error:
            print(f"Threads fetch failed: {error}")
            if attempt == 0 and username and post_code:
                graphql_result = await _try_graphql_fallback(username, post_code)
                if graphql_result:
                    return graphql_result
            if attempt < max_retries - 1:
                wait_time = (attempt + 1) * 2
                print(f"Retrying after {wait_time} seconds...")
                await asyncio.sleep(wait_time)

    print("Failed to fetch Threads post")
    return {}


async def _resolve_attached_media(social_post: Optional[SocialPost]) -> None:
    """Resolve attached external links (e.g. Instagram Reels) to extract actual video URLs into social_post.videos."""
    if not social_post or not social_post.links:
        return

    import instagram_crawler

    for link in social_post.links:
        if "instagram.com" in link:
            try:
                print(f"Resolving attached Instagram link in Threads post: {link}")
                ig_post = await asyncio.to_thread(instagram_crawler.fetch_data_from_graphql, link)
                if ig_post and ig_post.videos:
                    for v in ig_post.videos:
                        if v not in social_post.videos:
                            social_post.videos.append(v)
                            if getattr(social_post, "media_items", None) is not None:
                                social_post.media_items.append((v, True))
                if ig_post and ig_post.images and not social_post.images:
                    for img in ig_post.images:
                        if img not in social_post.images:
                            social_post.images.append(img)
                            if getattr(social_post, "media_items", None) is not None:
                                social_post.media_items.append((img, False))
            except Exception as error:
                print(f"Failed to resolve attached Instagram link ({link}): {error}")


async def fetch_data_from_browser(url: str) -> Tuple[Optional[SocialPost], Optional[SocialPost]]:
    main_post = await scrape_thread(url)
    if not main_post:
        print("Failed to fetch the main Threads post")
        return None, None

    if main_post.get("error"):
        print(f"Threads crawler error: {main_post['error']}")
        if main_post.get("html_path"):
            print(f"Debug HTML saved to: {main_post['html_path']}")
        return None, None

    quoted_post = None
    if main_post.get("share_info"):
        share_info = main_post["share_info"]
        quoted = share_info.get("quoted_post") or share_info.get("quoted_attachment_post")
        if quoted and quoted.get("code"):
            try:
                quoted_post = convert_to_social_post(parse_thread(quoted))
            except Exception as error:
                print(f"Quoted post conversion failed: {error}")

    main_social_post = convert_to_social_post(main_post)
    await _resolve_attached_media(main_social_post)

    parent_social_posts: list[SocialPost] = []
    for parent in main_post.get("parent_posts") or []:
        try:
            parent_social_post = convert_to_social_post(parent)
            await _resolve_attached_media(parent_social_post)
            parent_social_posts.append(parent_social_post)
        except Exception as error:
            print(f"Parent post conversion failed: {error}")
    main_social_post.parent_posts = parent_social_posts

    if quoted_post:
        await _resolve_attached_media(quoted_post)

    return main_social_post, quoted_post


def convert_to_social_post(thread: Dict[str, Any]) -> SocialPost:
    published_on = thread.get("published_on")
    if not published_on:
        from instagram_crawler import _timestamp_from_media_id

        published_on = _timestamp_from_media_id(thread.get("pk") or thread.get("id"))
    created_at = datetime.fromtimestamp(published_on) if published_on else None
    username = (thread.get("username") or "").strip()
    full_name = (thread.get("full_name") or "").strip()
    if full_name and username and full_name != username:
        author_name = f"{full_name} (@{username})"
    else:
        author_name = username or full_name
    post = SocialPost(
        post_link=thread["url"],
        author=PostAuthor(name=author_name, url=thread["user_pic"]),
        text=thread["text"],
        images=(thread.get("all_images") or []),
        videos=(thread.get("all_videos") or []),
        links=(thread.get("all_attachments") or []),
        created_at=created_at,
    )
    post.text_attachment = thread.get("text_attachment")
    post.media_items = thread.get("media_items") or []
    post.is_spoiler_media = bool(thread.get("is_spoiler_media"))
    return post


if __name__ == "__main__":
    test_url = "https://www.threads.com/@g.na_z_la/post/DbXjNuDk9R3"

    print("=" * 60)
    print("Testing Threads crawler")
    print("=" * 60)

    async def main():
        social_post, share_info = await fetch_data_from_browser(test_url)

        if social_post:
            print("\nMain post:")
            print(social_post)
        else:
            print("\nFailed to fetch main post")

        if share_info:
            print("\nQuoted post:")
            print(share_info)

    asyncio.run(main())
