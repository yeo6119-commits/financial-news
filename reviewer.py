"""검토 에이전트 — 필터를 통과한 기사가 '진짜' 금융사의 디지털·AI 사안인지
   LLM으로 재검한다. 규칙(HARD_EXCLUDE 등)이 놓친 오탐을 걸러내는 최종 관문.

파이프라인에서 classify 다음, summarize 앞에 위치한다.
  · 규칙 필터: 명시적 키워드로 거른다 (빠르지만 새 표현은 놓침)
  · 검토 에이전트: 문맥을 읽어 판단한다 (느리지만 놓친 것도 잡음)

무관 판정 시 article["excluded"]=1 로 표시하고 사유를 남긴다.
요약(Groq 호출)을 어차피 하므로, 그 앞에서 거르면 무관 기사의 요약 비용도 아낀다.
"""
import os
import queue
import threading
import time
import requests

import filter as flt

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# 판정 기준 — 프롬프트에 그대로 들어간다.
SYSTEM = """너는 한국 금융 뉴스 분류기다. 기사가 '금융회사의 디지털·AI 관련 활동'인지 판정한다.

관련 있음(YES)의 예:
- AI·인공지능 도입/개발/적용 (신용평가, 상담, 챗봇, 리스크관리 등)
- 디지털 서비스·앱·플랫폼 출시/개편/고도화
- 데이터·클라우드·API·마이데이터·오픈뱅킹
- 핀테크·블록체인·디지털자산·가상자산·스테이블코인·간편결제
- 디지털 전환(DX/AX) 전략·조직·투자·역량강화
  → 임직원 대상 AX 워크숍·AI 교육도 그 회사의 전환 전략이므로 YES
- 디지털 채널로 제공되는 국경간 서비스
  → 해외송금 인프라, 외국인 비대면 계좌, 글로벌 QR결제망 등은 YES
- 보안 기술 (양자내성암호·PQC·제로트러스트·이상거래탐지)
- 디지털·데이터 역량 확보를 위한 인수·합병·지분투자
- 금감원·금융보안원·예금보험공사 등 감독기관·금융 유관기관이 AI를 직접 개발·도입·구축
  (규제·감독 제도를 다루는 기사와 다름)
- 핀테크·간편결제사의 사업 재편·서비스 통합·법인 정리
  → "토스페이먼츠 흡수합병", "결제사업 통합" 등은 디지털 금융 구조 변화이므로 YES

관련 없음(NO)의 예:
- 혜택·이벤트·캠페인·포인트·경품 (앱에서 하더라도 마케팅임)
- 금융상품 (펀드·신탁·특판·RP·ELS·예적금·대출상품)
- 실적·순위·수상·브랜드평판
- 인사·사외이사·조직개편·부고
- 오프라인 점포·지점·PB센터 개설
- 고객·청소년 대상 금융교육, 봉사·기부·CSR·후원
- 제도 자체를 다루는 규제·감독·제재·소송·국정감사
- 디지털과 무관한 대출 확대·점포망 확장·단순 실적 전망

판정 원칙:
- 기사의 핵심 주제가 디지털·AI·데이터·핀테크 기술이면 YES.
- 애매하면 YES로 답한다. 이 검토는 명백한 오탐만 걸러내는 2차 관문이고,
  1차 필터가 이미 관련성을 확인했다. 지나치게 엄격하면 정상 기사를 잃는다.

반드시 YES 또는 NO 한 단어만 답하라."""


def review(article: dict, cfg: dict) -> dict:
    """기사 1건을 검토. 무관하면 excluded=1 표시."""
    rc = cfg.get("reviewer", {})
    if not rc.get("enabled", False):
        return article
    if article.get("excluded"):          # 이미 앞 단계에서 제외됨
        return article

    title = article.get("title", "")
    #   감독·유관기관의 AI 개발·도입은 규칙으로 확정 — 모델은 '감독기관 = 제도 기사'로 보고 뺀 적이 있다.
    #   정부 AI 자료(filter.gov_material)도 마찬가지 — '금융사 활동이 아니다'로 빠지면 안 된다.
    #   금융당국 AI 발표는 업계동향 규칙(업권어)으로 들어와도 건너뛴다 — 'AI 에이전트 실증' 대표 기사를 뺀 적이 있다.
    norm = flt.normalize_title(title, cfg)
    if article.get("_gov") or flt.regulator_ai(norm, cfg) or flt.agency_ai(norm, cfg):
        article["reviewed"] = "YES"
        return article
    body = article.get("body") or ""
    lead = body[:500]                    # 본문 앞부분만
    user = f"제목: {title}\n본문: {lead}\n\n이 기사는 금융사의 디지털·AI 활동인가? YES/NO:"

    headers = {"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}",
               "Content-Type": "application/json"}
    payload = {
        "model": rc.get("model", "openai/gpt-oss-20b"),
        "max_tokens": rc.get("max_tokens", 500),  # 추론 모델은 추론 토큰이 예산을 잠식함
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": user}],
    }
    for _k in ("reasoning_effort", "reasoning_format"):
        if rc.get(_k):
            payload[_k] = rc[_k]

    for attempt in range(rc.get("max_retries", 2)):
        try:
            r = requests.post(GROQ_URL, json=payload, headers=headers, timeout=20)
            if r.status_code == 200:
                ans = r.json()["choices"][0]["message"]["content"].strip().upper()
                if ans.startswith("NO"):
                    article["excluded"] = 1
                    article["exclude_reason"] = "검토 에이전트: 디지털·AI 무관 판정"
                    article["reviewed"] = "NO"
                else:
                    article["reviewed"] = "YES"
                return article
            if r.status_code == 429:      # 레이트리밋 — 잠시 대기
                wait = r.headers.get("retry-after")
                time.sleep(min(float(wait) if wait else 2 ** attempt, 20))
                continue
            # 그 외 오류: 판정 보류(통과시킴). 검토 실패로 기사를 잃지 않는다.
            article["reviewed"] = f"보류({r.status_code})"
            return article
        except Exception as e:
            article["reviewed"] = f"보류({str(e)[:20]})"
            return article
    article["reviewed"] = "보류(재시도 초과)"
    return article


def review_many(articles: list, cfg: dict, progress_every: int = 20) -> None:
    """반영 대상 기사들을 순회 검토. 무관 판정된 것은 excluded=1 이 된다."""
    rc = cfg.get("reviewer", {})
    if not rc.get("enabled", False):
        return
    targets = [a for a in articles if not a.get("excluded")]
    reviewed_no = 0
    for i, a in enumerate(targets, 1):
        review(a, cfg)
        if a.get("reviewed") == "NO":
            reviewed_no += 1
        if i % progress_every == 0:
            print(f"  검토 {i}/{len(targets)} (무관 {reviewed_no}건 제외)")
    if targets:
        print(f"  검토 완료: {len(targets)}건 중 {reviewed_no}건 무관 제외")


_DONE = object()


def review_ahead(articles: list, cfg: dict, progress_every: int = 20):
    """검토를 백그라운드 스레드에서 앞서 진행하며, 검토를 마친 기사를 입력 순서대로 넘기는 제너레이터.

    요약(Groq gpt-oss-120b)과 검토(Groq gpt-oss-20b)는 모델이 달라 분당 토큰 한도(8,000)가 따로 적용된다.
    예전엔 청크 전체를 검토한 뒤에야 요약을 시작해 두 시간이 더해졌다. 이렇게 하면 검토가 요약 뒤에서
    동시에 진행돼 검토 시간이 요약 시간에 가려진다. 결과(제외 판정·순서)는 review_many와 같다.
    무관 판정(excluded=1)된 기사도 그대로 넘기므로 호출하는 쪽에서 걸러야 한다.
    """
    rc = cfg.get("reviewer", {})
    if not rc.get("enabled", False):
        yield from articles
        return

    q: queue.Queue = queue.Queue()
    stop = threading.Event()
    err: list = []

    def work():
        n_no = 0
        targets = [a for a in articles if not a.get("excluded")]
        try:
            for i, a in enumerate(articles, 1):
                if stop.is_set():
                    break
                if not a.get("excluded"):
                    review(a, cfg)
                    if a.get("reviewed") == "NO":
                        n_no += 1
                    if progress_every and i % progress_every == 0:
                        print(f"  검토 {i}/{len(articles)} (무관 {n_no}건 제외)")
                q.put(a)
            if targets and not stop.is_set():
                print(f"  검토 완료: {len(targets)}건 중 {n_no}건 무관 제외")
        except BaseException as e:      # 스레드 안의 오류를 소비자 쪽에서 다시 던진다
            err.append(e)
        finally:
            q.put(_DONE)

    t = threading.Thread(target=work, name="review-ahead", daemon=True)
    t.start()
    try:
        while True:
            a = q.get()
            if a is _DONE:
                break
            yield a
    finally:
        stop.set()          # 소비자가 중간에 끝나도 검토 스레드가 계속 호출하지 않게 한다
        t.join(timeout=30)
    if err:
        raise err[0]
