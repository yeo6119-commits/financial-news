# =============================================================
# link_summary.py — 링크 요약 (output/link.html)
#
# 다른 곳에서 본 기사·글의 주소를 주면 읽어서 뉴스 수집과 같은 형식(개조식 3~4줄)으로 요약한다.
#   · 본문 추출: extractor.py 그대로(네이버 뉴스 셀렉터 → 매체 셀렉터 → trafilatura).
#   · 요약: 한국어는 summarizer.summarize(Groq, 쿼터 소진 시 기존대로 Claude 대체),
#           영문은 해외 트랙과 같은 방식(구독 Claude만, 한국어로 번역·요약 + 제목 번역).
#   · 요약 규칙은 그대로다: 기사 1건 = 호출 1회(배치 금지), 근거 검증(_grounded) 통과해야 반영.
#
# 실행은 GitHub Actions(link.yml)만 한다 — Groq 키가 Actions 비밀값에만 있고, 공개 페이지에 키를 둘 수 없다.
#   페이지(link.html)의 입력칸이 [실행] 버튼과 같은 방식으로 워크플로를 호출한다(주소는 입력값 urls).
# 저장은 link/data/links.json(누적), 페이지는 output/link.html. 다른 트랙과 파일이 겹치지 않는다.
#
# 지킬 것
#   · 어떤 요청도 조용히 사라지지 않는다 — 읽지 못한 주소도 사유와 함께 카드로 남긴다.
#   · 내부·비공개 주소는 열지 않는다(_is_public). 리다이렉트도 한 걸음마다 다시 검사한다.
#   · 사이트가 막으면(401/403/429) 우회하지 않고 사유만 남긴다.
# =============================================================
import argparse
import hashlib
import html as H
import ipaddress
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup, UnicodeDammit

import extractor as ext
import summarizer as smr

KST = timezone(timedelta(hours=9))
DATA_DIR = os.path.join("link", "data")
STORE_FILE = "links.json"
OUT_FILE = os.path.join("output", "link.html")


class FetchError(Exception):
    """주소를 읽지 못한 사유(사람이 읽는 문장) — 카드에 그대로 보인다."""


# ---------------------------------------------------------------- 주소
_URL_RX = re.compile(r"https?://[^\s<>\"'　]+", re.I)
_TRACK_RX = re.compile(r"^(utm_|fbclid$|gclid$|igshid$|mc_|yclid$|mkt_tok$|_hsenc$|_hsmi$|spm$)", re.I)
_TAIL = ".,;:!?)]}>」』”’"


def norm_url(u: str) -> str:
    """같은 글을 같은 키로 — 추적 파라미터·#조각·대소문자 차이를 없앤다."""
    sp = urlsplit((u or "").strip())
    q = [(k, v) for k, v in parse_qsl(sp.query, keep_blank_values=True) if not _TRACK_RX.match(k)]
    return urlunsplit((sp.scheme.lower(), sp.netloc.lower(), sp.path or "/", urlencode(q), ""))


def url_id(u: str) -> str:
    return hashlib.sha1(norm_url(u).encode("utf-8")).hexdigest()[:12]


def parse_urls(text: str) -> list:
    """텍스트에서 http(s) 주소를 순서대로 뽑는다(같은 글은 한 번만). 원문 표기를 그대로 돌려준다."""
    seen, out = set(), []
    for m in _URL_RX.findall(text or ""):
        u = m.rstrip(_TAIL)
        k = norm_url(u)
        if k in seen:
            continue
        seen.add(k)
        out.append(u)
    return out


def _is_public(host: str) -> bool:
    """이름이 풀리는 모든 주소가 공인 주소일 때만 참 — 로컬·사설·링크로컬(클라우드 메타데이터 169.254.x) 차단."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    ips = {i[4][0] for i in infos}
    if not ips:
        return False
    for ip in ips:
        try:
            if not ipaddress.ip_address(ip.split("%")[0]).is_global:
                return False
        except ValueError:
            return False
    return True


# ---------------------------------------------------------------- 가져오기
def fetch_page(url: str, timeout: int = 15, max_bytes: int = 3_000_000, max_redirects: int = 5,
               get=requests.get) -> tuple:
    """(최종 주소, HTML 문자열). 못 읽으면 FetchError(사유).
    리다이렉트는 직접 따라가며 매번 _is_public으로 다시 검사한다. 응답은 max_bytes까지만 읽는다."""
    cur = url
    for _hop in range(max_redirects + 1):
        sp = urlsplit(cur)
        if sp.scheme not in ("http", "https") or not sp.hostname:
            raise FetchError("http·https 주소가 아닙니다")
        if sp.port not in (None, 80, 443):
            raise FetchError("열 수 없는 포트의 주소입니다")
        if not _is_public(sp.hostname):
            raise FetchError("내부·비공개 주소는 열지 않습니다")
        r = None
        for attempt in range(2):                       # 일시적 접속 오류·5xx는 한 번만 더 시도
            try:
                r = get(cur, headers=ext.HEADERS, timeout=timeout, allow_redirects=False, stream=True)
            except requests.RequestException as e:
                r = None
                err = "접속 실패(%s)" % type(e).__name__
            else:
                err = ""
                if r.status_code >= 500:
                    err = "사이트 오류(%d)" % r.status_code
                    r.close()
                    r = None
            if r is not None:
                break
            if attempt == 0:
                time.sleep(2)
        if r is None:
            raise FetchError(err)
        try:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = urljoin(cur, r.headers["location"])
                continue
            if r.status_code in (401, 403, 429):
                raise FetchError("사이트가 자동 접속을 막았습니다(%d) — 본문을 읽을 수 없습니다" % r.status_code)
            if r.status_code in (404, 410):
                raise FetchError("페이지를 찾을 수 없습니다(%d)" % r.status_code)
            if r.status_code != 200:
                raise FetchError("접속 오류(%d)" % r.status_code)
            ctype = (r.headers.get("content-type") or "").lower()
            if "pdf" in ctype or urlsplit(cur).path.lower().endswith(".pdf"):
                raise FetchError("PDF 파일은 아직 요약하지 않습니다")
            if ctype and not any(k in ctype for k in ("html", "xml", "text")):
                raise FetchError("웹 문서가 아닙니다(%s)" % ctype.split(";")[0][:30])
            chunks, n = [], 0
            for ch in r.iter_content(65536):
                chunks.append(ch)
                n += len(ch)
                if n > max_bytes:
                    break
            raw = b"".join(chunks)
        finally:
            r.close()
        m = re.search(r"charset=([\w-]+)", ctype)
        known = [m.group(1)] if m else []
        html = UnicodeDammit(raw, known_definite_encodings=known, is_html=True).unicode_markup
        if not html:
            raise FetchError("내용을 해석하지 못했습니다")
        return cur, html
    raise FetchError("이동(리다이렉트)이 너무 많습니다")


# ---------------------------------------------------------------- 제목·매체·날짜
_SEP_RX = re.compile(r"\s+(?:\||-|–|—|::|·|ㅣ)\s+")


def clean_title(t: str) -> str:
    """'기사 제목 - 매체명' 꼬리를 뗀다. 떼고 남는 게 너무 짧으면(제목 자체에 구분자가 있는 경우) 그대로 둔다."""
    t = re.sub(r"\s+", " ", t or "").strip()
    parts = _SEP_RX.split(t)
    if len(parts) >= 2 and len(parts[0]) >= 8:
        return parts[0].strip()
    return t


def parse_dt(s: str) -> str:
    """게재 시각 문자열 → 'YYYY-MM-DD HH:MM'(KST). 못 읽으면 ''."""
    s = re.sub(r"[\[\]]", "", (s or "")).strip()        # 일부 매체는 '2026-12-14 [14:07:31]'처럼 적는다
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo:
            d = d.astimezone(KST)
        return d.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        pass
    m = re.match(r"(\d{4})[-./년\s]+(\d{1,2})[-./월\s]+(\d{1,2})일?(?:\s*(\d{1,2}):(\d{2}))?", s)
    if m:
        try:
            if m.group(4):
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                int(m.group(4)), int(m.group(5))).strftime("%Y-%m-%d %H:%M")
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).strftime("%Y-%m-%d")
        except ValueError:
            return ""
    return ""


_DATE_LABEL_RX = re.compile(
    r"(?:입력|등록|게재|발행|작성|송고|기사입력|Published(?:\s+on)?)\s*[:：]?\s*"
    r"(\d{4}\s*[-./년]\s*\d{1,2}\s*[-./월]\s*\d{1,2}\s*일?(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?)", re.I)


def page_meta(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")

    def meta(*names):
        for n in names:
            for attr in ("property", "name", "itemprop"):
                tag = soup.find("meta", attrs={attr: n})
                if tag and (tag.get("content") or "").strip():
                    return tag["content"].strip()
        return ""

    title = meta("og:title", "twitter:title")
    if not title and soup.title:
        title = soup.title.get_text()
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(" ") if h1 else ""
    title = H.unescape(title)                         # 일부 매체는 og:title을 두 번 이스케이프한다('&hellip;')
    if soup.title and re.search(r"(…|\.\.\.)\s*$", title.strip()):
        # 매일경제처럼 og:title을 말줄임으로 자르는 매체 — <title>이 같은 말로 시작하면 그쪽이 온전한 제목이다
        full = clean_title(H.unescape(soup.title.get_text()))
        stem = re.sub(r"(…|\.\.\.)\s*$", "", title.strip())
        if len(full) > len(stem) and full.startswith(stem):
            title = full
    pub = meta("article:published_time", "og:article:published_time", "pubdate", "pubDate", "datePublished",
               "parsely-pub-date", "dc.date", "og:regDate", "date")
    if not parse_dt(pub):                             # 네이버 뉴스: data-date-time, 그 밖: <time datetime>
        node = soup.select_one("[data-date-time]")
        pub = node.get("data-date-time") if node else ""
    if not parse_dt(pub):
        node = soup.find("time", attrs={"datetime": True})
        pub = node["datetime"] if node else ""
    if not parse_dt(pub):
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
        pub = m.group(1) if m else ""
    if not parse_dt(pub):
        # 메타에 게재일이 없는 매체(매일경제 증권 등)는 본문 위쪽에 '입력 : 2026.12.14 15:12:49'처럼 적는다.
        #   '수정'은 보지 않는다(게재일이 아니다).
        text = soup.get_text(" ", strip=True)[:30000]
        m = _DATE_LABEL_RX.search(text)
        pub = m.group(1) if m else ""
    host = (urlsplit(url).hostname or "").lower()
    host = re.sub(r"^(www|m|n|news)\.", "", host)
    return {"title": clean_title(title), "press": meta("og:site_name", "application-name"),
            "host": host, "pub_date": parse_dt(pub)}


def extract_body(html: str, url: str, title: str) -> tuple:
    """(본문, 매체명|None). 네이버 뉴스는 전용 셀렉터, 그 밖은 매체 셀렉터 → 구조 분석 폴백."""
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("news.naver.com"):
        body, press = ext._extract_naver(html)
        if body:
            return body, press
    return ext._extract_generic(html, title), None


# ---------------------------------------------------------------- 요약
_WHY = (
    ("레이트리밋", "Groq 일일 한도가 소진됐습니다 — 내일 오전 9시 이후 다시 요청하세요"),
    ("분당한도", "순간 요청량이 초과됐습니다 — 잠시 뒤 다시 요청하세요"),
    ("본문 부족", "본문이 너무 짧아 요약하지 않았습니다"),
    ("형식 검증", "개조식 형식에 맞지 않았습니다 — 요약하기 어려운 글일 수 있습니다"),
    ("환각", "생성된 요약이 원문과 무관해 폐기했습니다"),
)


def why_text(reason: str) -> str:
    reason = reason or ""
    for k, v in _WHY:
        if reason.startswith(k):
            return v + (reason[len("본문 부족"):] if k == "본문 부족" else "")      # '(120자)' 꼬리만 붙인다
    return reason or "원인을 알 수 없습니다"


def default_summarize(art: dict, cfg: dict) -> None:
    """art['body']를 요약해 summary/summary_ok/summary_fail_reason/lang을 채운다."""
    english = smr.is_english(art["body"])
    art["lang"] = "en" if english else "ko"
    if english:
        import foreign as fg                       # 구독 Claude 경로(영문 번역·요약)는 해외 트랙과 같은 코드를 쓴다
        ccfg = fg.claude_cfg(cfg)
        if not fg.claude_ready(ccfg):
            art["summary_ok"], art["summary_fail_reason"] = 0, "영문 글은 구독 Claude가 필요한데 사용할 수 없습니다(토큰 확인)"
            return
        body = smr.compact_body(art["body"], cfg["summarizer"].get("body_chars_en", 2000))
        if len(body) < cfg["summarizer"].get("min_body_chars", 200):
            art["summary_ok"], art["summary_fail_reason"] = 0, "본문 부족(%d자)" % len(body)
            return
        if not fg.summarize_with_claude(art, ccfg):
            art["summary_ok"], art["summary_fail_reason"] = 0, art.get("fail") or "요약 실패"
        return
    if not os.environ.get("GROQ_API_KEY", "").strip():
        art["summary_ok"], art["summary_fail_reason"] = 0, "GROQ_API_KEY가 없어 요약할 수 없습니다"
        return
    smr.summarize(art, cfg)


def default_outlet_name(final_url: str) -> str:
    """기사 페이지가 매체명을 안 밝힐 때: outlets.json(이미 아는 이름) → 사이트 첫 화면이 밝힌 이름.
    추측하지 않는다(domestic 카드와 같은 원칙). 모르면 ''."""
    import outlets
    k = outlets.key_of(final_url)
    if not k:
        return ""
    name = outlets.name_for(final_url, None, outlets.load())
    if name:
        return name
    try:
        return outlets.fetch_name(k, final_url) or ""
    except Exception:
        return ""


def default_translate_title(title: str, cfg: dict) -> str:
    import foreign as fg
    ccfg = fg.claude_cfg(cfg)
    if not fg.claude_ready(ccfg):
        return ""
    return fg.translate_title(title, ccfg)


def process(raw_url: str, cfg: dict, now: str, fetch_fn=None, summarize_fn=None, translate_fn=None,
            name_fn=None) -> dict:
    """주소 하나 → 카드 한 장(실패해도 사유가 든 카드를 돌려준다. 예외를 밖으로 내지 않는다)."""
    lc = cfg.get("link") or {}
    fetch_fn = fetch_fn or (lambda u: fetch_page(u, timeout=lc.get("timeout", 15), max_bytes=lc.get("max_bytes", 3_000_000)))
    summarize_fn = summarize_fn or default_summarize
    translate_fn = translate_fn or default_translate_title
    name_fn = name_fn or default_outlet_name
    n = norm_url(raw_url)
    item = {"id": url_id(raw_url), "url": n, "src": [raw_url], "title": "", "title_ko": "", "press": "",
            "pub_date": "", "summary": "", "ok": 0, "fail": "", "lang": "", "model": "", "requested_at": now}
    try:
        final, html = fetch_fn(raw_url)
        meta = page_meta(html, final)
        item.update(title=meta["title"], press=meta["press"], pub_date=meta["pub_date"])
        _fill_press(item, final, meta, name_fn)
        if urlsplit(final).netloc.lower() != urlsplit(n).netloc.lower():
            item["final_url"] = final
        body, press2 = extract_body(html, final, meta["title"])
        if press2:
            item["press"] = press2
        if not item["title"]:
            item["title"] = urlsplit(final).netloc + urlsplit(final).path[:60]
        if not body:
            item["fail"] = "본문을 읽지 못했습니다 — 유료·로그인이 필요하거나 스크립트로 그려지는 페이지일 수 있습니다"
            return item
        art = {"title": item["title"], "body": body, "company": ""}
        summarize_fn(art, cfg)
        item["lang"] = art.get("lang") or ("en" if smr.is_english(body) else "ko")
        if art.get("summary_ok") and art.get("summary"):
            item["ok"], item["summary"] = 1, art["summary"]
            item["model"] = art.get("summary_model") or ""
            if item["lang"] == "en":
                item["title_ko"] = translate_fn(item["title"], cfg) or ""
        else:
            item["fail"] = why_text(art.get("summary_fail_reason") or art.get("fail") or "")
    except FetchError as e:
        item["fail"] = str(e)
    except Exception as e:                                 # 한 주소의 예상 밖 오류가 나머지를 막지 않게
        item["fail"] = "처리 중 오류: %s" % str(e)[:80]
    return item


def _fill_press(item: dict, final: str, meta: dict, name_fn) -> None:
    """매체명이 비었으면 채운다(없으면 도메인). 네이버 뉴스는 본문 추출이 매체명을 따로 준다."""
    if not item.get("press"):
        try:
            item["press"] = name_fn(final) or ""
        except Exception:
            item["press"] = ""
    if not item.get("press"):
        item["press"] = meta.get("host") or ""


# ---------------------------------------------------------------- 저장
def load_store(data_dir: str = DATA_DIR) -> dict:
    p = os.path.join(data_dir, STORE_FILE)
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        d.setdefault("items", [])
        return d
    except (OSError, ValueError):
        return {"items": [], "updated": ""}


def save_store(store: dict, data_dir: str = DATA_DIR) -> None:
    os.makedirs(data_dir, exist_ok=True)
    p = os.path.join(data_dir, STORE_FILE)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(store, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _refresh_meta(item: dict, raw: str, cfg: dict, fetch_fn=None, name_fn=None) -> None:
    """게재일이 없거나 매체명이 도메인뿐인 옛 카드를 보강한다(요약·제목은 건드리지 않는다). 실패는 조용히 넘긴다."""
    host_like = bool(re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", item.get("press") or ""))
    if item.get("pub_date") and not host_like:
        return
    lc = cfg.get("link") or {}
    fetch_fn = fetch_fn or (lambda u: fetch_page(u, timeout=lc.get("timeout", 15), max_bytes=lc.get("max_bytes", 3_000_000)))
    try:
        final, html = fetch_fn(raw)
        meta = page_meta(html, final)
        if meta["pub_date"] and not item.get("pub_date"):
            item["pub_date"] = meta["pub_date"]
        if host_like:
            item["press"] = meta["press"]               # 페이지가 밝힌 이름(없으면 비어서 아래에서 채운다)
            _fill_press(item, final, meta, name_fn or default_outlet_name)
    except Exception:
        pass


def run(urls: list, cfg: dict, data_dir: str = DATA_DIR, now: str = None, **fns) -> dict:
    """urls(원문 표기 목록)를 처리해 저장소를 갱신해 돌려준다."""
    lc = cfg.get("link") or {}
    now = now or datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    cap = int(lc.get("max_urls_per_run", 10))
    keep = int(lc.get("keep", 500))
    store = load_store(data_dir)
    by_id = {it["id"]: it for it in store["items"]}
    stats = {"new": 0, "ok": 0, "fail": 0, "repeat": 0}
    for i, raw in enumerate(urls):
        iid = url_id(raw)
        old = by_id.get(iid)
        if i >= cap:                                       # 상한을 넘은 주소도 사라지지 않게 카드로 남긴다
            it = {"id": iid, "url": norm_url(raw), "src": [raw], "title": norm_url(raw), "title_ko": "", "press": "",
                  "pub_date": "", "summary": "", "ok": 0, "lang": "", "model": "", "requested_at": now,
                  "fail": "한 번에 처리할 수 있는 %d건을 넘어 건너뛰었습니다 — 다시 요청하세요" % cap}
        elif old and old.get("ok"):
            old["requested_at"] = now                      # 이미 요약된 글은 다시 부르지 않고 맨 위로
            _refresh_meta(old, raw, cfg, **{k: v for k, v in fns.items() if k in ("fetch_fn", "name_fn")})
            if raw not in old.setdefault("src", []):
                old["src"] = (old["src"] + [raw])[-5:]
            stats["repeat"] += 1
            print("  · 이미 요약됨: %s" % old["title"][:50])
            continue
        else:
            it = process(raw, cfg, now, **fns)
        by_id[iid] = it
        stats["ok" if it["ok"] else "fail"] += 1
        stats["new"] += 1
        print("  %s %s%s" % ("✓" if it["ok"] else "✗", (it["title"] or raw)[:50], "" if it["ok"] else " — " + it["fail"]))
    items = sorted(by_id.values(), key=lambda x: x.get("requested_at", ""), reverse=True)[:keep]
    store["items"] = items
    store["updated"] = now
    save_store(store, data_dir)
    print("링크 요약: 새로 %d건(성공 %d · 실패 %d), 이미 요약됨 %d건, 누적 %d건" % (
        stats["new"], stats["ok"], stats["fail"], stats["repeat"], len(items)))
    return store


def main(argv=None) -> int:
    import yaml
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="*", help="요약할 주소(공백으로 구분). 없으면 환경변수 LINK_URLS")
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--out", default=OUT_FILE)
    a = ap.parse_args(argv)
    with open("config.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not (cfg.get("link") or {}).get("enabled", True):
        print("링크 요약: 꺼져 있음")
        return 0
    text = " ".join(a.urls) or os.environ.get("LINK_URLS", "")
    urls = parse_urls(text)
    if not urls:
        print("::error::요약할 http(s) 주소가 없습니다")
        return 1
    print("링크 요약: %d건 요청" % len(urls))
    store = run(urls, cfg, a.data_dir)
    import link_page
    link_page.render(store, cfg, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
