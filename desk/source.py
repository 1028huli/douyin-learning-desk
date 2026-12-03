import re
import time
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from .store import CURSOR_TIME, TIME_FIELDS, ZONE, Problem, now

FAVORITES = (
    "https://www.douyin.com/user/self?showTab=favorite_collection&showSubTab=video"
)


def is_collection_url(url):
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in ("www.douyin.com", "douyin.com")
        and parts.path.rstrip("/") == "/aweme/v1/web/aweme/listcollection"
    )


def connect_douyin():
    """Let the user complete Douyin's own login in a fresh browser."""
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome", headless=False)
            except BrowserError:
                browser = pw.chromium.launch(headless=False)
            context = browser.new_context(locale="zh-CN")
            page = context.new_page()
            responses = []

            def listen(request):
                if is_collection_url(request.url):
                    response = request.response()
                    if response is not None:
                        responses.append(response)

            page.on("requestfinished", listen)
            deadline = time.monotonic() + 180
            page.goto(FAVORITES, wait_until="domcontentloaded", timeout=30000)
            try:
                page.get_by_text("验证码登录", exact=True).filter(visible=True).first.click(
                    timeout=8000
                )
            except BrowserTimeout:
                # The user can still select a login method if the site's tabs change.
                pass
            while time.monotonic() < deadline and not page.is_closed():
                while responses:
                    response = responses.pop(0)
                    try:
                        data = response.json()
                    except (ValueError, BrowserError):
                        continue
                    if (
                        isinstance(data, dict)
                        and data.get("status_code") == 0
                        and isinstance(data.get("aweme_list"), list)
                        and data.get("has_more") in (0, 1, "0", "1")
                    ):
                        cookies = context.cookies([FAVORITES, response.url])
                        if cookies:
                            values = {cookie["name"]: cookie["value"] for cookie in cookies}
                            return "; ".join(f"{name}={value}" for name, value in values.items())
                page.wait_for_timeout(300)
            if page.is_closed():
                raise Problem("登录窗口已关闭，可重新连接")
    except BrowserError:
        raise Problem("抖音登录窗口已关闭或无法打开，请检查本机 Chrome 和网络") from None
    raise Problem("等待收藏读取超时。完成手机号验证后请在抖音窗口打开收藏页")


def timestamp(value):
    try:
        n = int(value)
        if n > 10**12:
            n /= 1000
        date = datetime.fromtimestamp(n, ZONE)
        if 2016 <= date.year and date.timestamp() <= now().timestamp() + 60:
            return date.isoformat(timespec="seconds")
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def urls(obj):
    return [
        s
        for s in (obj or {}).get("url_list", [])
        if isinstance(s, str) and s.startswith("https://")
    ]


def normalize(raw, field):
    key = str(raw.get("aweme_id", ""))
    if not re.fullmatch(r"[0-9]{1,24}", key):
        raise Problem("收藏列表含无法识别的作品标识，请检查数据源")
    pictures = (
        raw.get("images") or (raw.get("image_post_info") or {}).get("images") or []
    )
    images = [urls(x) or urls(x.get("display_image")) for x in pictures]
    times = {k: timestamp(raw.get(k)) for k in TIME_FIELDS if timestamp(raw.get(k))}
    return {
        "id": key,
        "url": f"https://www.douyin.com/{'note' if pictures else 'video'}/{key}",
        "collected": times.get(field),
        "times": times,
        "caption": raw.get("desc") or "",
        "images": images,
        "video": urls((raw.get("video") or {}).get("play_addr")),
    }


def single_item_time(data, previous=0):
    """Only a single visible item may inherit this page's microsecond cursor."""
    items = data["aweme_list"]
    cursor = str(data.get("cursor", ""))
    if (
        len(items) != 1
        or not re.fullmatch(r"[0-9]{16}", cursor)
        or data.get("disabled_item_ids")
        or data.get("invalid_item_id_list")
        or data.get("invalid_item_count", 0) not in (0, "0", None)
    ):
        return None
    micros = int(cursor)
    if previous and micros >= previous:
        return None
    seconds = micros // 1_000_000
    published = timestamp(items[0].get("create_time"))
    date = timestamp(seconds)
    if not date or (published and date < published):
        return None
    return date


def collection_pages(config):
    for page, _, _ in read_pages(config):
        yield page


def read_pages(config, *, single=False, after=0):
    cookie = config["cookie"]
    if not cookie:
        raise Problem("请先在设置页保存抖音 Cookie")
    cookies = []
    for part in cookie.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name:
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": ".douyin.com",
                    "path": "/",
                    "secure": True,
                }
            )
    if not cookies:
        raise Problem("Cookie 格式无效")
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome")
            except BrowserError:
                browser = pw.chromium.launch()
            context = browser.new_context(locale="zh-CN")
            context.add_cookies(cookies)
            responses = []
            initial_cursor = after
            if single:

                def one_per_page(route):
                    params = dict(
                        parse_qsl(route.request.post_data or "", keep_blank_values=True)
                    )
                    if route.request.method != "POST" or "cursor" not in params:
                        route.fallback()
                        return
                    params["count"] = "1"
                    if initial_cursor and params["cursor"] == "0":
                        params["cursor"] = str(initial_cursor)
                    route.fallback(post_data=urlencode(params))

            def listen(request):
                if is_collection_url(request.url):
                    response = request.response()
                    if response is not None:
                        responses.append(response)

            def open_favorites():
                page = context.new_page()
                if single:
                    page.route(
                        "https://www.douyin.com/aweme/v1/web/aweme/listcollection/**",
                        one_per_page,
                    )
                page.on("requestfinished", listen)
                page.goto(FAVORITES, wait_until="domcontentloaded", timeout=60000)
                return page

            page = open_favorites()
            seen = set()
            deadline = time.monotonic() + 45
            while True:
                if not responses:
                    if time.monotonic() > deadline:
                        raise Problem(
                            "未读到完整收藏分页，请检查 Cookie、登录状态及抖音收藏页"
                        )
                    page.mouse.move(720, 550)
                    page.mouse.wheel(0, 2600)
                    page.wait_for_timeout(750)
                    continue
                response = responses.pop(0)
                try:
                    data = response.json()
                except (ValueError, BrowserError):
                    kind = "逐条收藏分页" if single else "收藏列表"
                    raise Problem(f"抖音{kind}返回了无法读取的响应（HTTP {response.status}）") from None
                # An unavailable favorite can occupy an entire page on its own.
                if data.get("aweme_list") is None and (
                    data.get("disabled_item_ids") or data.get("invalid_item_id_list")
                ):
                    data["aweme_list"] = []
                if data.get("status_code") != 0 or not isinstance(
                    data.get("aweme_list"), list
                ):
                    raise Problem("抖音未授权读取收藏，或列表结构已变化")
                batch = [
                    normalize(item, config["time_field"]) for item in data["aweme_list"]
                ]
                more = data.get("has_more")
                if more not in (0, 1, "0", "1"):
                    raise Problem("无法确认收藏分页是否完整")
                cursor_text = str(data.get("cursor", ""))
                cursor = (
                    int(cursor_text) if re.fullmatch(r"[0-9]{1,18}", cursor_text) else 0
                )
                if single:
                    date = single_item_time(data, after)
                    if date:
                        batch[0]["times"][CURSOR_TIME] = date
                        if config["time_field"] == CURSOR_TIME:
                            batch[0]["collected"] = date
                    if int(more) and (not cursor or (after and cursor >= after)):
                        raise Problem("逐条收藏分页未向前推进，请稍后续读")
                yield batch, cursor, bool(int(more))
                if single:
                    after = cursor
                if int(more) == 0:
                    break
                if single and not batch:
                    # The site can stop infinite scroll on an empty page. Its
                    # returned continuation still leads to the next visible item.
                    initial_cursor = cursor
                    page.remove_listener("requestfinished", listen)
                    page.close()
                    responses.clear()
                    page = open_favorites()
                marker = (cursor, tuple(x["id"] for x in batch))
                if marker not in seen:
                    seen.add(marker)
                    deadline = time.monotonic() + 45
                elif time.monotonic() > deadline:
                    raise Problem("收藏分页重复，稍后可重新同步")
    except BrowserError:
        raise Problem("无法读取抖音收藏页，请检查 Chrome、网络和账号登录状态") from None
