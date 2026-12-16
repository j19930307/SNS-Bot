import asyncio
import base64
import hashlib
import hmac
import re
import threading
import time
from urllib.parse import quote, urlencode, urlparse

import requests

from sns_core import SocialPost, PostAuthor


_signing_lock = threading.Lock()
_signing_key = None


def _get_signing_key(timeout, rejected=None):
    global _signing_key
    with _signing_lock:
        if _signing_key is not None and _signing_key != rejected:
            return _signing_key
        headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://weverse.io/'}
        page = requests.get('https://weverse.io/', headers=headers, timeout=timeout)
        page.raise_for_status()
        bundles = dict.fromkeys(re.findall(r'https://cdn-v2pstatic\.weverse\.io/weverse3/[^"\s<>]+\.js', page.text))
        for url in bundles:
            bundle = requests.get(url, headers=headers, timeout=timeout)
            bundle.raise_for_status()
            match = re.search(r'''bt=o\(\(\)=>Qe\(\(\)=>["']([^"']+)['"]''', bundle.text)
            if match:
                _signing_key = match.group(1).encode()
                return _signing_key
        raise RuntimeError('Weverse signing configuration unavailable')


async def warm_signing_config():
    """Warm once at startup without blocking the Discord event loop."""
    try:
        await asyncio.to_thread(_get_signing_key, 2)
    except (requests.RequestException, RuntimeError):
        pass  # A subsequent request can retry; never log signed URLs or keys.


def _signed_request(path, params, timeout=15):
    """Sign a request with the cached public web configuration."""
    headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://weverse.io/'}
    key = _get_signing_key(timeout)
    params = {'appId': 'be4d79eb8fc7bd008ee82c8ec4ff6fd4', 'language': 'zh-tw',
              'os': 'WEB', 'platform': 'WEB', 'wpf': 'pc', **params}
    query = urlencode(sorted(params.items()), quote_via=quote, safe='')
    path = f'{path}?{query}'
    for attempt in range(2):
        stamp = str(int(time.time() * 1000))
        signature = base64.b64encode(hmac.new(key, (path[:255] + stamp).encode(), hashlib.sha1).digest()).decode()
        url = 'https://global.apis.naver.com/wev-web/wevweb' + path + '&' + urlencode({'wmd': signature, 'wmsgpad': stamp}, quote_via=quote)
        result = requests.get(url, headers=headers, timeout=timeout)
        if result.status_code not in (401, 403) or attempt:
            return result
        key = _get_signing_key(timeout, rejected=key)


async def search_communities(keyword: str):
    """Return artist names and numeric IDs; unavailable or malformed responses yield []."""
    if not isinstance(keyword, str) or not keyword.strip():
        return []

    def search():
        try:
            result = _signed_request('/community/v1.0/search', {
                'keyword': keyword.strip(), 'pageNo': 1, 'limit': 25,
                'fields': 'communityId,communityName'}, timeout=2)
            result.raise_for_status()
            data = result.json()['data']
            if not isinstance(data, list):
                return []
            choices = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                name, community_id = item.get('communityName'), item.get('communityId')
                if isinstance(community_id, bool) or not isinstance(community_id, (int, str)):
                    continue
                community_id = str(community_id)
                if (not isinstance(name, str) or not name.strip() or len(name) > 100
                        or not community_id.isascii() or not community_id.isdecimal()
                        or len(community_id) > 100):
                    continue
                choices.append((name, community_id))
                if len(choices) == 25:
                    break
            return choices
        except (requests.RequestException, RuntimeError, KeyError, TypeError, ValueError, AttributeError):
            return []

    return await asyncio.to_thread(search)


async def community_exists(community_id: str) -> bool:
    """Check the public artist feed; raise RuntimeError if verification is inconclusive."""
    def check():
        try:
            result = _signed_request(f'/community/v1.0/community-{community_id}/ARTIST/tabContent', {
                'fields': 'artistPosts.fieldSet(postsV1).limit(20),artistMembers.filterType(MOMENT).fieldSet(artistMembersV1)'})
            if result.status_code == 404 and result.json().get('errorCode') == 'common_404':
                return False
            result.raise_for_status()
            if not isinstance(result.json()['content']['artistPosts']['data'], list):
                raise ValueError('Invalid artist posts')
            return True
        except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise RuntimeError('Weverse validation unavailable') from exc

    return await asyncio.to_thread(check)


def _load_weverse_client():
    # Keep other bot features usable until the shared dependency is upgraded.
    try:
        from sns_core.clients.weverse import WeverseAPI, download_video
    except ImportError as exc:
        raise RuntimeError('Weverse preview requires sns-core with sns_core.clients.weverse') from exc
    return WeverseAPI, download_video


async def fetch_data(url: str) -> SocialPost:
    from datetime import datetime, timezone
    parsed = urlparse(url)
    match = re.fullmatch(r'/[^/]+/(?:artist|fan)/([0-9]+-[0-9]+)/?', parsed.path)
    if parsed.scheme != 'https' or parsed.netloc != 'weverse.io' or not match:
        raise ValueError('Invalid Weverse post URL')
    api_type, download = _load_weverse_client()
    api = api_type()
    data = await asyncio.to_thread(api.fetch_post, match.group(1))
    if not isinstance(data, dict):
        raise ValueError('Invalid Weverse post response')
    author = data.get('author') if isinstance(data.get('author'), dict) else {}
    stamp = data.get('publishedAt')
    created = None
    if type(stamp) is int and 0 <= stamp <= 253402300799999:
        created = datetime.fromtimestamp(stamp / 1000, timezone.utc)
    post = SocialPost(post_link=url, author=PostAuthor(name=author.get('profileName') or 'Weverse',
                      url=author.get('profileImageUrl') or ''), text=data.get('plainBody') or '',
                      created_at=created)
    post.weverse_attachments = data.get('orderedAttachments') if isinstance(data.get('orderedAttachments'), list) else []
    post.weverse_api = api
    post.weverse_download = download
    return post


# 測試用
if __name__ == "__main__":
    import asyncio

    # 測試網址
    test_url = "https://weverse.io/stayc/artist/2-169128050"


    async def main():
        print("🚀 開始爬取 Weverse 貼文")
        try:
            result = await fetch_data(test_url)
            print("\n✅ 成功爬取資料:")
            print(result)
        except Exception as e:
            print(f"\n❌ 爬取失敗: {e}")


    asyncio.run(main())
