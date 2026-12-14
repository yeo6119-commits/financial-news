# =============================================================
# link_page.py — 링크 요약 페이지 (output/link.html)
#
# 입력칸에 기사 주소를 붙여 넣고 [요약]을 누르면 [실행] 버튼과 같은 방식(브라우저에 저장된 GitHub 토큰)으로
# link.yml 워크플로를 부르고, 끝나면 새로고침해 결과를 보여 준다. 요약 자체는 Actions에서 한다
# (Groq 키는 Actions 비밀값에만 있다 — 공개 페이지에 둘 수 없다). 그래서 결과는 2~4분 뒤에 나온다.
#
# 토큰은 국내 페이지와 같은 이름(fnews_gh_token)으로 저장되어 같은 사이트의 모든 페이지에서 공유된다.
# 요청한 주소는 브라우저에 '처리 중'으로 남고(localStorage), 결과 카드가 생기면 지워진다 — 요청이 조용히 사라지지 않는다.
# =============================================================
import html as H
import json
import os
import sys

import html_generator as hg
import link_summary as ls

OUT_FILE = os.path.join("output", "link.html")
DOMESTIC_PAGE = "financial_news_archive.html"

EXTRA_CSS = """
.back{display:inline-block;font-size:12.5px;font-weight:700;color:var(--teal);text-decoration:none;
background:var(--teal-soft);border-radius:6px;padding:4px 12px;margin:4px 0 2px}
.back:hover{background:var(--teal);color:#fff}
.f-note{font-size:12px;color:var(--muted);margin:2px 0 10px;line-height:1.55}
.link-box{margin:12px 0 4px}
.link-box textarea{width:100%;min-height:78px;resize:vertical;font-family:inherit;font-size:13.5px;line-height:1.55;
color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;outline:none}
.link-box textarea:focus{border-color:var(--teal)}
.link-actions{display:flex;align-items:center;gap:9px;margin-top:8px;flex-wrap:wrap}
.link-hint{font-size:11.5px;color:var(--muted);margin-top:6px;line-height:1.5}
.day-h{font-size:13px;font-weight:800;color:var(--ink);margin:20px 0 6px;padding-bottom:4px;border-bottom:1px solid var(--line)}
.day-h .c{font-weight:600;color:var(--muted);margin-left:6px;font-size:12px}
.article.pending{border-style:dashed}
.tag.wait{background:var(--warn-soft);color:var(--warn)}
.tag.tr{background:#eef1f0;color:var(--muted)}
.r-orig{font-size:11.5px;line-height:1.45;color:var(--muted);margin:-1px 0 4px}
.pend-x{float:right;font-family:inherit;font-size:16px;line-height:1;color:var(--muted);background:none;border:0;cursor:pointer;padding:0 2px}
.f-empty{font-size:13px;color:var(--muted);padding:26px 4px;line-height:1.7}
.article.pending h3{word-break:break-all;font-size:13.5px}
"""

# 페이지 동작 — 주소 검증 → 워크플로 호출(inputs.urls) → 진행 확인 → 완료되면 새로고침.
LINK_JS = r"""
(function(){
var GH = window.__GH__ || {}, MAX = window.__MAX__ || 10;
var KEY = 'fnews_gh_token', PK = 'fnews_link_pending';
var SRC = {}; (window.__SRC__ || []).forEach(function(u){ SRC[u] = 1; });
function $(id){ return document.getElementById(id); }
var ta = $('linkIn'), btn = $('linkGo'), st = $('linkStat'), box = $('pending');
var modal = $('tokenModal'), tin = $('tokenInput');
function token(){ try { return localStorage.getItem(KEY); } catch(e){ return null; } }
function setToken(v){ try { localStorage.setItem(KEY, v); } catch(e){} }
function pend(){ try { return JSON.parse(localStorage.getItem(PK) || '[]'); } catch(e){ return []; } }
function setPend(v){ try { localStorage.setItem(PK, JSON.stringify(v)); } catch(e){} }
function esc(s){ return String(s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
function pad(n){ return (n < 10 ? '0' : '') + n; }
function hhmm(ts){ var d = new Date(ts); return pad(d.getHours()) + ':' + pad(d.getMinutes()); }
function sleep(ms){ return new Promise(function(r){ setTimeout(r, ms); }); }
function say(msg, cls, link){
  st.textContent = msg || ''; st.className = 'run-status' + (cls ? ' ' + cls : '');
  if(msg && link){
    var a = document.createElement('a'); a.href = link.href; a.target = '_blank'; a.rel = 'noopener';
    a.textContent = link.text; a.className = 'run-link';
    st.appendChild(document.createTextNode(' · ')); st.appendChild(a);
  }
}
function busy(on){ btn.classList.toggle('busy', on); btn.disabled = on; btn.querySelector('.btn-txt').textContent = on ? '요약 중' : '요약'; }
function headers(t){
  return { 'Authorization': 'Bearer ' + t, 'Accept': 'application/vnd.github+json',
           'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json' };
}
function api(path){ return 'https://api.github.com/repos/' + GH.owner + '/' + GH.repo + '/actions/workflows/' + path; }
var ACTIONS = 'https://github.com/' + GH.owner + '/' + GH.repo + '/actions/workflows/' + (GH.workflow_link || 'link.yml');

function openModal(){ modal.classList.add('show'); tin.value = token() || ''; tin.focus(); }
function closeModal(){ modal.classList.remove('show'); }
$('tokenCancel').onclick = closeModal;
$('tokenSave').onclick = function(){ var v = tin.value.trim(); if(!v) return; setToken(v); closeModal(); say('토큰이 저장되었습니다', 'ok'); };
$('btnKey').onclick = openModal;
tin.addEventListener('keydown', function(e){ if(e.key === 'Enter') $('tokenSave').click(); });

// 결과 카드가 이미 생긴 주소는 처리 중 목록에서 지운다(주소 그대로 비교 — 서버가 입력 표기를 src로 보관한다)
function drawPending(){
  var all = pend(), list = all.filter(function(p){ return !SRC[p.url]; });
  if(list.length !== all.length) setPend(list);
  box.innerHTML = list.map(function(p){
    var late = Date.now() - p.at > 30 * 60 * 1000;
    return '<div class="article pending"><button class="pend-x" data-u="' + esc(p.url) + '" title="목록에서 지우기">×</button>' +
      '<div class="tags"><span class="tag wait">' + (late ? '결과 없음' : '처리 중') + '</span></div>' +
      '<h3>' + esc(p.url) + '</h3><div class="a-meta">요청 ' + hhmm(p.at) +
      (late ? ' · 30분이 지나도 결과가 없습니다 — <a href="' + ACTIONS + '" target="_blank" rel="noopener">Actions에서 확인</a>' : ' · 보통 2~4분 걸립니다') +
      '</div></div>';
  }).join('');
  return list;
}
box.addEventListener('click', function(e){
  var b = e.target.closest ? e.target.closest('.pend-x') : null; if(!b) return;
  var u = b.getAttribute('data-u'); setPend(pend().filter(function(p){ return p.url !== u; })); drawPending();
});

async function poll(t, startedAt){
  var url = api((GH.workflow_link || 'link.yml') + '/runs') + '?event=workflow_dispatch&per_page=10';
  for(var i = 0; i < 150; i++){
    await sleep(6000);
    try {
      var res = await fetch(url, { headers: headers(t) });
      if(!res.ok) continue;
      var data = await res.json();
      var runs = (data.workflow_runs || []).filter(function(r){ return new Date(r.created_at).getTime() >= startedAt - 60000; });
      if(!runs.length){ say('실행 대기 중…'); continue; }
      var secs = Math.floor((Date.now() - startedAt) / 1000), el = Math.floor(secs / 60) + '분 ' + (secs % 60) + '초';
      var active = runs.filter(function(r){ return r.status !== 'completed'; });
      if(active.length){ say((active[0].status === 'queued' ? '대기 중' : '요약 중') + '… ' + el); continue; }
      var bad = runs.filter(function(r){ return r.conclusion !== 'success'; });
      busy(false);
      if(bad.length){ say('실패: ' + (bad[0].conclusion || 'error') + ' — 로그를 확인하세요', 'err', { href: bad[0].html_url, text: '실행 보기 →' }); return; }
      if(location.search.indexOf('t=') >= 0){ say('완료됐지만 이 페이지에 아직 반영 전입니다 — 잠시 뒤 새로고침하세요', 'ok'); return; }
      say('완료 (' + el + ') · 새로고침합니다', 'ok');
      setTimeout(function(){ location.href = location.pathname + '?t=' + Date.now(); }, 1500);
      return;
    } catch(e){ /* 네트워크 일시 오류는 무시하고 계속 */ }
  }
  busy(false); say('시간 초과 — Actions에서 상태를 확인하세요', 'err', { href: ACTIONS, text: 'Actions 열기 →' });
}

function readUrls(){
  var found = (ta.value.match(/https?:\/\/[^\s<>"'　]+/g) || []).map(function(u){ return u.replace(/[.,;:!?)\]}>」』”’]+$/, ''); });
  var seen = {}, out = [];
  found.forEach(function(u){ if(!seen[u]){ seen[u] = 1; out.push(u); } });
  return out;
}

btn.onclick = async function(){
  if(btn.disabled) return;
  var urls = readUrls();
  if(!urls.length){ say('http:// 또는 https:// 로 시작하는 기사 주소를 붙여 넣어 주세요', 'err'); return; }
  if(urls.length > MAX){ say('한 번에 ' + MAX + '개까지 요약할 수 있습니다 (지금 ' + urls.length + '개)', 'err'); return; }
  var t = token();
  if(!t){ openModal(); return; }
  busy(true); say('요약 요청 중…');
  try {
    var res = await fetch(api((GH.workflow_link || 'link.yml') + '/dispatches'), { method: 'POST', headers: headers(t),
      body: JSON.stringify({ ref: GH.branch || 'main', inputs: { urls: urls.join(' ') } }) });
    if(res.status === 204){
      var at = Date.now(), p = pend();
      urls.forEach(function(u){ if(!p.some(function(x){ return x.url === u; })) p.push({ url: u, at: at }); });
      setPend(p); drawPending(); ta.value = '';
      say('요약 시작됨…'); poll(t, at);
    } else if(res.status === 401 || res.status === 403){
      busy(false); say('토큰이 유효하지 않습니다. 토큰 변경을 눌러 다시 입력하세요', 'err'); openModal();
    } else if(res.status === 404){
      busy(false); say('워크플로(' + (GH.workflow_link || 'link.yml') + ')를 찾을 수 없습니다', 'err');
    } else {
      var msg = ''; try { msg = (await res.json()).message || ''; } catch(e){}
      busy(false); say('요청 실패 (' + res.status + ') ' + msg, 'err');
    }
  } catch(e){ busy(false); say('네트워크 오류: ' + e.message, 'err'); }
};
ta.addEventListener('keydown', function(e){ if(e.key === 'Enter' && (e.metaKey || e.ctrlKey)){ e.preventDefault(); btn.click(); } });

// 처리 중 항목이 남아 있으면(새로고침·다시 열기) 진행 확인을 이어 간다
var left = drawPending();
if(left.length && token()){
  var oldest = Math.min.apply(null, left.map(function(p){ return p.at; }));
  if(Date.now() - oldest < 30 * 60 * 1000){ busy(true); say('이전 요청의 진행을 확인하는 중…'); poll(token(), oldest); }
} else if(!token()){ say('처음이면 요약을 눌러 토큰을 입력하세요 (국내 페이지의 [실행]과 같은 토큰)'); }
})();
"""


def _share_text(it: dict) -> str:
    """카톡 등에 붙여넣을 문구 — 국내 카드의 공유 문구와 같은 모양(제목 줄 + 요약 + 링크)."""
    day = (it.get("pub_date") or "")[:10].replace("-", "/")        # 게재일을 모르면 날짜를 붙이지 않는다(요약한 날은 기사 날짜가 아니다)
    title = it.get("title_ko") or it.get("title") or ""
    head = ("[%s] %s" % (day, title)).strip() if day else title
    lines = ["- " + l.lstrip("*-• ").strip() for l in (it.get("summary") or "").splitlines() if l.strip()]
    return "\n".join([head] + lines + [it.get("url") or ""])


def _card(it: dict) -> str:
    url = H.escape(it.get("url") or "#")
    ok = bool(it.get("ok"))
    lang = it.get("lang")
    tags = '<span class="tag path">%s</span>' % H.escape(it.get("press") or "출처 미상")
    if lang == "en":
        tags += '<span class="tag tr">영문 → 한국어</span>'
    if not ok:
        tags += '<span class="tag fail">요약 실패</span>'
    show_title = it.get("title_ko") or it.get("title") or it.get("url") or ""
    orig = '<div class="r-orig">원제: %s</div>' % H.escape(it["title"]) if it.get("title_ko") else ""
    meta = it.get("pub_date") or ""                    # 게재일만 — 모르면 줄을 아예 내지 않는다(요약한 날짜는 보여 주지 않는다)
    meta_html = '<div class="a-meta">%s</div>' % H.escape(meta) if meta else ""
    if ok:
        lis = "".join("<li>%s</li>" % H.escape(l.lstrip("*-• ").strip()) for l in it["summary"].splitlines() if l.strip())
        body = '<ul class="summary">%s</ul>' % lis
        copy_btn = ('<button type="button" class="copy-sum" title="공유용 요약 보기·복사" aria-label="요약 복사" data-copy="%s"></button>'
                    % H.escape(_share_text(it), quote=True).replace("\n", "&#10;"))
    else:
        body = '<div class="a-meta nosum">요약 미제공 — %s</div>' % H.escape(it.get("fail") or "원인을 알 수 없습니다")
        copy_btn = ""
    return f"""
<div class="article{' has-sum' if ok else ''}" data-id="{H.escape(it['id'])}">
 {copy_btn}
 <div class="tags">{tags}</div>
 <h3><a href="{url}" target="_blank" rel="noopener">{H.escape(show_title)}</a></h3>
 {orig}{meta_html}
 {body}
 <div class="card-actions"><a class="src-link" href="{url}" target="_blank" rel="noopener">원문 보기 →</a></div>
</div>"""


def _blocks(items: list) -> str:
    """요약한 날짜별로 묶는다(최신순)."""
    if not items:
        return ('<div class="f-empty">아직 요약한 링크가 없습니다. 위 입력칸에 다른 곳에서 본 기사 주소를 붙여 넣고 [요약]을 누르세요.</div>')
    out, cur = [], None
    for it in items:
        day = (it.get("requested_at") or "")[:10]
        if day != cur:
            n = sum(1 for x in items if (x.get("requested_at") or "")[:10] == day)
            out.append('<div class="day-h">%s<span class="c">%d건</span></div>' % (H.escape(day), n))
            cur = day
        out.append(_card(it))
    return "".join(out)


def render(store: dict, cfg: dict, out_path: str = OUT_FILE) -> str:
    items = store.get("items", [])
    gh = dict(cfg.get("github") or {})
    gh_conf = {"owner": gh.get("owner", ""), "repo": gh.get("repo", ""), "branch": gh.get("branch", "main"),
               "workflow_link": gh.get("workflow_link", "link.yml")}
    mx = int((cfg.get("link") or {}).get("max_urls_per_run", 10))
    src = sorted({s for it in items for s in (it.get("src") or []) + [it.get("url") or ""] if s})
    n_ok = sum(1 for it in items if it.get("ok"))
    now = store.get("updated") or "-"
    keep = int((cfg.get("link") or {}).get("keep", 500))
    gh_js = json.dumps(gh_conf, ensure_ascii=False).replace("<", "\\u003c")
    src_js = json.dumps(src, ensure_ascii=False).replace("<", "\\u003c")     # </script>·<!-- 로 스크립트가 끊기지 않게
    note = ("다른 곳에서 본 기사 주소를 붙여 넣으면 뉴스 수집과 같은 형식(개조식 3~4줄, 해석·전망 없이 본문 사실만)으로 요약합니다. "
            "GitHub Actions에서 처리하므로 결과는 2~4분 뒤에 나타납니다(국내 페이지 [실행]과 같은 토큰을 씁니다). "
            "한국어 글은 Groq, 영문 글은 Claude가 한국어로 번역·요약하고 제목도 번역해 원제와 함께 보여 줍니다. "
            "이 페이지와 저장소는 공개이므로 사내 문서나 로그인이 필요한 링크는 넣지 마세요. 읽지 못한 주소도 사유와 함께 남습니다.")
    doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>링크 요약</title>
{hg.FAVICON_LINKS}
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/pretendard/1.3.9/static/pretendard.min.css">
<style>{hg.CSS}{EXTRA_CSS}</style></head><body>
<header class="hd"><div class="hd-text"><div class="eyebrow">Link Summary</div>
<h1>링크 요약</h1>
<div class="gen-meta">최종 갱신 {H.escape(now)} · 누적 {len(items)}건 (요약 {n_ok}건) · 요청한 주소만 요약</div></div>{hg.MASCOT_HTML}</header>
<a class="back" href="{DOMESTIC_PAGE}">← 국내 뉴스</a>
<div class="ledger-line">{H.escape(note)}</div>
<div class="link-box">
  <textarea id="linkIn" placeholder="요약할 기사 주소를 붙여 넣으세요 (여러 개는 줄바꿈으로 구분, 한 번에 최대 {mx}개)" spellcheck="false"></textarea>
  <div class="link-actions">
    <button class="btn-run" id="linkGo" title="붙여 넣은 주소를 요약"><span class="spin"></span><span class="btn-txt">요약</span></button>
    <button class="btn-key" id="btnKey">토큰 변경</button>
    <span class="run-status" id="linkStat"></span>
  </div>
  <div class="link-hint">Cmd/Ctrl+Enter로도 요약할 수 있습니다. 같은 주소를 다시 넣으면 이미 요약된 결과를 맨 위로 올립니다.</div>
</div>
<div id="pending"></div>
{_blocks(items)}
<footer>링크 요약 — 누적 {len(items)}건 · 최근 {keep}건까지 보관</footer>
<div class="modal" id="tokenModal">
  <div class="modal-box">
    <h3>GitHub 토큰 입력</h3>
    <p>요약 요청(Actions 실행)에 개인 토큰이 필요합니다. 입력한 토큰은 이 브라우저에만 저장되며 서버로 전송되지 않습니다. 국내 페이지에 입력한 토큰과 같은 것이 쓰입니다.<br><br>
    발급: GitHub → Settings → Developer settings → Personal access tokens (classic) → Generate new token → <b>repo</b>, <b>workflow</b> 체크</p>
    <input type="password" id="tokenInput" placeholder="ghp_..." autocomplete="off">
    <div class="modal-btns"><button id="tokenCancel">취소</button><button class="primary" id="tokenSave">저장</button></div>
  </div>
</div>
<div class="modal" id="shareModal">
  <div class="modal-box share-box">
    <h3>공유용 요약</h3>
    <textarea id="shareText" rows="9" spellcheck="false"></textarea>
    <div class="share-note" id="shareNote">내용을 고친 뒤 복사할 수 있습니다</div>
    <div class="modal-btns"><button id="shareClose">닫기</button><button class="primary" id="shareCopy">복사</button></div>
  </div>
</div>
<script>window.__GH__ = {gh_js}; window.__MAX__ = {mx}; window.__SRC__ = {src_js};</script>
<script>{hg.COPY_JS}</script>
<script>{LINK_JS}</script></body></html>"""
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(doc)
    os.replace(tmp, out_path)
    return out_path


if __name__ == "__main__":
    import yaml
    with open("config.yaml", encoding="utf-8") as fh:
        print(render(ls.load_store(), yaml.safe_load(fh)))
    sys.exit(0)
