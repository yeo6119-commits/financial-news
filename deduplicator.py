# =============================================================
# deduplicator.py — 중복 제거 (v2.3)
# 배치 내: 해시 + 유사도 / 과거 delivered: 완전 일치만 (후속 보도 보호)
# =============================================================
import hashlib
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

import db as dbm


# ----------------------------------------------------------
# 제목 정규화
# ----------------------------------------------------------
def normalize_title(title: str, cfg: dict) -> str:
    t = title or ""
    for tag in cfg["title_normalize"]["remove_brackets"]:
        t = t.replace(tag, "")
    t = re.sub(r"^\s*\[[^\]]{1,12}\]", "", t)          # 남은 짧은 대괄호 태그
    t = re.sub(r"[\"'“”‘’『』「」<>《》]", "", t)      # 따옴표류
    t = re.sub(r"[^\w가-힣 ]", " ", t)                  # 특수문자 통일
    t = re.sub(r"\s+", " ", t).strip().lower()
    return t


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:24]


# ----------------------------------------------------------
# simhash (본문 fingerprint)
# ----------------------------------------------------------
def simhash(text: str, bits: int = 64) -> int:
    if not text:
        return 0
    tokens = re.findall(r"[가-힣]{2,}|[a-zA-Z]{3,}", text.lower())
    v = [0] * bits
    for tok in tokens:
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        for i in range(bits):
            v[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(bits):
        if v[i] > 0:
            out |= 1 << i
    return out


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def title_sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


# ----------------------------------------------------------
# 제목 핵심 토큰 (한국어 중복 판정용)
#  - 조사/접미 제거 없이 2글자 이상 명사·숫자·영문 추출
#  - "신한투자증권 정보보호 171억 투자"와
#    "신한투자증권, 정보보호에 171억 투자…AI 보안" 를 같은 사건으로 인식
# ----------------------------------------------------------
STOPWORDS = {"기자", "단독", "속보", "종합", "오늘", "밝혀", "위해",
             "관련", "대상", "지난", "이번", "회사", "기대", "목표", "총력",
             "가동", "완성", "전사적", "선제", "반영", "확대", "강화", "대응",
             "시대", "체계", "기준", "안전성", "신뢰", "모범사례", "가이드라인"}


# 조사·접미 — 같은 명사가 '공무원연금공단' / '공무원연금공단과' 로 갈리는 것 방지
#
# ※ '이'는 조사 목록에서 뺀다 (JOSA_KEEP_TRAILING_I).
#    회사명 끝음절과 충돌한다: '네이버페이' → '네이버페', '카카오페이' → '카카오페',
#    '애플페이' → '애플페'. 반면 '네이버페이와'는 조사 '와'가 먼저 잡혀 '네이버페이'로
#    남기 때문에, 같은 회사가 두 토큰으로 갈려 중복 판정의 핵심 고유명사가 증발했다.
#    (실측: 481건 중 38건 토큰 오염. 우리은행-네이버페이 연금 기사 겹침 0.29→0.43)
#    제거 시 부작용 확인: 기존 데이터에서 신규 병합 0건 / 해제 0건.
JOSA_KEEP_TRAILING_I = True      # check.sh 회귀검사 마커 — 되돌리지 말 것
_JOSA = ("으로써", "으로서", "에서는", "에게는", "으로는", "이라는", "라는",
         "에서", "에게", "으로", "이라", "까지", "부터", "보다", "처럼", "마다",
         "와의", "과의", "의", "은", "는", "가", "을", "를", "에", "로",
         "과", "와", "도", "만", "께", "요")


def _strip_josa(tok: str) -> str:
    """한국어 조사 제거 — 어간이 2자 이상 남을 때만 적용."""
    for j in _JOSA:                      # 긴 조사부터 검사
        if len(tok) - len(j) >= 2 and tok.endswith(j):
            return tok[: -len(j)]
    return tok


def title_tokens(norm_title: str) -> set:
    toks = re.findall(r"[가-힣]{2,}|[a-zA-Z]{2,}|\d+[가-힣]*", norm_title)
    toks = [_strip_josa(t) for t in toks]
    return {t for t in toks if t not in STOPWORDS and len(t) >= 2}


def token_overlap(a: set, b: set) -> float:
    """자카드 유사도 — 짧은 쪽 기준으로 보정 (제목 길이 편차 흡수)"""
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / min(len(a), len(b))


def same_day(a: dict, b: dict) -> bool:
    da = (a.get("pub_date") or "")[:10]
    db_ = (b.get("pub_date") or "")[:10]
    return bool(da) and da == db_


# ----------------------------------------------------------
# 대표 기사 점수 (높을수록 대표)
# ----------------------------------------------------------
TRUSTED_PRESS = ["전자신문", "머니투데이", "한국경제", "매일경제", "서울경제",
                 "연합뉴스", "조선비즈", "이데일리", "뉴스핌", "ZDNet"]
BLOCKED_PRESS = ["Fintechtoday", "핀테크투데이"]


# 브리핑·게시판형 묶음기사 — 여러 회사 소식을 한데 모은 글.
#   이런 기사가 클러스터 대표가 되면, 나중에 필터·검토에서 '종합기사'로 걸릴 때
#   묶여 있던 진짜 기사들까지 통째로 사라진다(실측: 우리카드 라운지 건 3개 소실).
#   대표 자격을 낮춰서 개별 기사가 대표가 되게 한다.
_ROUNDUP_RE = re.compile(
    r"^\s*\[[^\]]*(브리핑|브리프|게시판|소식|종합|모아보기|한눈에|이모저모|위클리|"
    r"데일리|투데이|은행가|증권가|보험가|카드가|금융가|\d+시)[^\]]*\]|"
    r"(뉴스\s*브리핑|금융가\s*소식|업계\s*소식)|\s外\s*$|\s外$")


def company_token_set(title: str, comp_kw: list, cfg: dict) -> set:
    """제목에서 잡힌 회사명을 토큰으로 변환한 집합.

    회사 일치는 이미 별도 게이트 조건이므로, 겹침 점수에까지 회사명이
    들어가면 이중 계산이 된다. 실측: "KB국민은행, 블록체인 국제결제망" vs
    "KB국민은행, 공동구매정기예금 출시"의 공통 토큰이 'kb','국민은행'뿐인데
    겹침 0.40이 나와 전혀 다른 사건이 같은 사건으로 묶였다.
    """
    out = set()
    for h in company_hits(title, comp_kw):
        out |= title_tokens(normalize_title(h, cfg))
    return out


# 제목 판정에서만 무시하는 일반어.
#   금융 기사 제목에 습관적으로 붙는 말들이라, 이것만 겹쳐도 무관한 기사가
#   같은 사건으로 묶인다. 실측: "하나증권 …2030 투자자 공략" vs
#   "하나증권, 푸투증권과 외국인통합계좌 개시…해외 투자자 공략" → 공통이
#   '투자자·공략'뿐인데 겹침 0.40으로 묶였다.
#   ※ 요약 기반 판정에는 적용하지 않는다 — 거기선 이 단어들이 정상 신호다.
TITLE_GENERIC = {
    "공략", "투자자", "고객", "서비스", "출시", "도입", "추진", "계획",
    "전략", "시장", "사업", "지원", "제공", "운영", "개시", "진행",
    "실시", "시행", "개선", "성장", "혁신", "협력", "맞손", "선봬",
    "나선다", "박차", "속도", "본격화", "첫선", "공개", "발표",
}


def content_overlap(a_tok: set, b_tok: set, a_comp: set, b_comp: set,
                    min_common: int = 2) -> float:
    """회사명과 일반어를 뺀 '내용 토큰'만으로 겹침을 잰다.

    회사명을 빼는 이유: 회사 일치는 이미 별도 게이트라 이중 계산이 된다.
    일반어를 빼는 이유: 습관적 표현만 겹쳐도 무관한 기사가 묶인다.
    양쪽 다 2개 미만이거나 공통이 min_common개 미만이면 근거 부족으로 0.

    한국어 복합명사(블록체인 ⊂ 블록체인망, 결제 ⊂ 기업결제)는 정확히
    일치하지 않으면 안 세어지므로 이 방식은 '놓침'이 생긴다. 놓친 건
    요약 기반 2차 판정(dedup_by_summary)이 잡는다 — 그쪽이 훨씬 정확하다.
    """
    a = a_tok - a_comp - TITLE_GENERIC
    b = b_tok - b_comp - TITLE_GENERIC
    if len(a) < 2 or len(b) < 2:
        return 0.0
    if len(a & b) < min_common:
        return 0.0
    return token_overlap(a, b)


def _score(a: dict) -> tuple:
    press = a.get("press") or ""
    title = a.get("title") or ""
    return (
        0 if _ROUNDUP_RE.search(title) else 1,     # 묶음기사는 대표 후순위
        a.get("extract_ok", 0),
        len(a.get("body") or ""),
        any(p in press for p in TRUSTED_PRESS),
        -(0 if a.get("pub_date") is None else 0),   # 발행 순서는 정렬로 처리
    )


# ----------------------------------------------------------
# 본체
# ----------------------------------------------------------
def company_hits(title: str, comp_kw: list) -> set:
    """제목에 등장하는 회사명 집합.

    dedup은 classify보다 먼저 돌기 때문에 article["company"]가 아직 비어 있다.
    회차 간 판정에서 '같은 회사인가'를 보려면 제목에서 직접 뽑아야 한다.
    """
    t = (title or "").replace(" ", "")
    return {c for c in comp_kw if c.replace(" ", "") in t}


# 기관명 접미사 — "KB국민, JP모건..." 처럼 헤드라인에서 '은행'을 생략하는
# 경우가 흔하다. company_keywords 원본 목록(다른 필터에도 쓰임)은 건드리지
# 않고, 이 요약 기반 판정에서만 접미사를 뗀 '어간'으로도 매칭한다.
_ORG_SUFFIXES = ("은행", "증권", "카드", "손해보험", "생명", "캐피탈",
                 "저축은행", "자산운용", "금융지주", "금융그룹", "금융", "보험")


def _company_stems(title: str, comp_kw: list) -> set:
    """제목에서 회사명을 찾되, 접미사 생략형도 같은 것으로 취급해 어간을 반환.

    원본 키워드(예: 'KB증권', '토스')는 길이 상관없이 그대로 매칭 — 이미 큐레이션된
    고유명사라 안전하다. 접미사를 뗀 파생 어간은 길이 3자 미만이면 버린다.
    'KB금융' → '금융' 제거 시 'KB'(2자)만 남으면 다른 모든 KB계열과 충돌하고,
    '기업은행' → '은행' 제거 시 '기업'(2자)만 남으면 '기업결제' 같은 일반 문구와
    오매칭된다. 'KB국민은행' → '은행' 제거한 'KB국민'(4자)은 특정성이 충분해 유지.
    """
    t = (title or "").replace(" ", "")
    stems = set()
    for c in comp_kw:
        bare = c.replace(" ", "")
        if bare in t:
            stems.add(bare)          # 원본 키워드는 길이 무관 (이미 고유함)
        for suf in _ORG_SUFFIXES:
            if bare.endswith(suf) and len(bare) - len(suf) >= 3:
                stem = bare[:-len(suf)]
                if stem in t:
                    stems.add(stem)
                break
    return stems


# 요약 겹침이 기준선(summary_dup_threshold)에 못 미쳐도 같은 사건으로 보는 보조 신호 —
#   같은 날·같은 회사 기사끼리, 요약 겹침이 완화 기준(summary_dup_relaxed) 이상이면서
#     (a) 요약에 같은 구체 숫자가 2개 이상 겹치거나  (b) 제목의 내용 토큰도 겹칠 때.
#   실측(2026-12-21, 12월 화면 기사 같은 날·같은 회사 799쌍): 우리은행 AI 에이전트 도입 기사 4건이
#   요약 겹침 0.36~0.37로 기준(0.40) 바로 아래라 모두 살아남았다. 이 쌍들은 '10영업일·6영업일' 같은
#   숫자를 공통으로 담고 있었다. (a)로 14쌍 중 12쌍, (b)로 7쌍 중 6쌍이 같은 사건이었다.
#   병합돼도 대표 카드의 '비슷한 기사'로 남으므로 기사가 사라지지는 않는다.
_FACT_TRIVIAL_RE = re.compile(r"\d{1,2}|\d{4}년?|\d+(?:월|일|분기|위|차)")
# '392억 원'/'392억원', '100만 명'/'100만명' — 띄어쓰기에 따라 다른 숫자로 갈린다.
#   억·조·천 뒤의 단위어는 떼고, '만'은 단위어째 뗀다(조사 제거가 '100만'의 '만'을 이미 조사로 보고 떼기 때문).
#   ('2000원'은 그대로 — 떼면 연도 모양이 되어 버려진다)
_FACT_UNIT_RE = re.compile(r"(?<=[천억조])(?:원|명|건|개|곳)$|(?<=\d)만(?:원|명|건|개|곳)?$")


def _fact_tokens(toks: set) -> set:
    """요약 토큰 중 구체 숫자(금액·건수·기간 등). 연·월·일·분기·순위·차수와 한두 자리 숫자는 뺀다."""
    return {_FACT_UNIT_RE.sub("", t) for t in toks
            if re.search(r"\d", t) and not _FACT_TRIVIAL_RE.fullmatch(t)}


def _relaxed_overlap(a: dict, b: dict, dc: dict):
    """완화 규칙으로 두 기사가 같은 사건이면 요약 겹침 값을, 아니면 None.
    같은 날·같은 회사인지는 호출하는 쪽이 이미 확인했다고 본다."""
    relaxed = dc.get("summary_dup_relaxed", 0)
    if not relaxed:
        return None
    ov = token_overlap(a["_sum_tokens"], b["_sum_tokens"])
    if ov < relaxed:
        return None
    if len(_fact_tokens(a["_sum_tokens"]) & _fact_tokens(b["_sum_tokens"])) >= dc.get("summary_dup_min_facts", 2):
        return ov
    if content_overlap(a["_ttok"], b["_ttok"], a["_tcomp"], b["_tcomp"]) >= dc.get("summary_dup_title_overlap", 0.30):
        return ov
    return None


# 인사·조직개편 발표 — 같은 금융그룹이 하루 이내에 낸 것은 계열사가 달라도 한 건으로 본다.
#   실측(2026-12-24): 하나은행 '부행장 4명 승진' 두 건조차 요약 겹침 0.13(매체마다 다른 인사를 골라 적음),
#   하나금융·하나증권 기사는 회사명이 달라 요약 규칙이 아예 닿지 않았다. NH(12/3·12/10)·신한(12/23)도 같은 모양.
_REORG_RE = re.compile(
    # '승진하면 금리 인하' 같은 상품 기사, '광고모델 발탁', '대표 상품 추천'은 걸리지 않게 좁힌다
    r"승진(?!하면|했|\s?시\b|\s?때|\s?축하)|조직\s?(?:개편|재편|재정비|대수술|격상)|(?:그룹|본부|부문|조직|실|단|부)\s?신설|"
    r"(?:연말|정기|대규모|수시|조직|임원|부장|부서장|본부장|행장|부행장|부사장|\d{4}|\d+명)\s?인사(?!이트|말|정보)|"
    r"인사\s?(?:단행|실시|태풍)|(?:대거|임원|부행장|대표|행장|사장)\s?(?:발탁|중용)|"
    r"(?:새|신임|차기)\s?(?:대표|행장|사장|회장|부행장|부사장)(?!\s?상품|\s?서비스|적)|"
    r"(?:대표|행장|사장|회장|부행장|부회장|부사장|수장|CEO)[^…,]{0,6}?(?:내정|선임|교체|후보)|"
    r"(?:임원|인력)\s?(?:\d+명|인사|교체|발탁|물갈이)|\d+명\s?(?:승진|발탁|내정|교체|보직)|"
    r"(?:경영진|사장단)[^…]{0,6}?(?:재편|교체|개편|윤곽|추천)|새\s?경영진|보직\s?(?:이동|배치)|"
    r"\d\s?총괄|총괄\s?(?:부회장|사장)\s?체제|각자\s?대표\s?체제|^\[프로필\]")
_HOLDING_GROUPS = (
    ("hana", re.compile(r"하나(?:금융|은행|증권|카드|캐피탈|생명|손해?보험|손보|자산운용|저축은행|F&I|벤처스|TI)")),
    ("shinhan", re.compile(r"신한")),
    ("kb", re.compile(r"KB(?![A-Za-z])|국민은행|국민카드")),
    ("woori", re.compile(r"우리(?:금융|은행|카드|투자증권|자산운용|FIS|에프아이에스|종합금융)")),
    ("nh", re.compile(r"NH(?![A-Za-z])|농협")),
)
# 행장·대표 연임 발표 — 인사 발표와 같은 취급이되 '연임'끼리만 묶는다(다른 인사 기사에 가려지지 않게).
#   실측(2026-12-24): 강태영 농협은행장 연임 3장이 요약 겹침 0.16~0.37로 모두 남았다.
#   발표 전 관측 기사('연임 여부'·'연임이냐'·'연임 기로')는 걸리지 않게 좁힌다 — 걸리면 발표 기사가 그 뒤에 숨는다.
_REAPPOINT_TITLE_RE = re.compile(
    r"단임['’\"”]?\s?(?:관행\s?)?(?:벽['’\"”]?\s?(?:깬|깨|넘|허)|깼)|"
    r"(?:행장|대표|사장|회장)\s?연임\s?(?:확정|추천|성공|결정)")
_REAPPOINT_SUMMARY_RE = re.compile(
    r"(?:행장|대표|사장|회장)(?:의)?\s?연임(?:\s?(?:추천|확정|결정|성공)|\s*\(|\s*$)")
_REORG_DIGITAL_RE = re.compile(r"AI|AX|인공지능|디지털")
_REORG_GROUPWIDE_RE = re.compile(r"(?:하나|신한|KB|우리|NH|농협)\s?(?:금융|지주)")


def _reorg_key(title: str, company, summary: str = "") -> str | None:
    """인사·조직개편 발표면 묶음 키(금융그룹, 그룹 밖이면 회사명)를, 아니면 None.
    행장·대표 연임 발표는 키에 ':연임'을 붙인다(제목 또는 요약 첫 줄로 판정).
    두 그룹 이상이 함께 나오는 제목('신한·하나금융…')은 비교 기사라 None."""
    kind = ""
    if not _REORG_RE.search(title):
        first = next((l for l in (summary or "").split("\n") if l.strip()), "")
        if not (_REAPPOINT_TITLE_RE.search(title) or _REAPPOINT_SUMMARY_RE.search(first)):
            return None
        kind = ":연임"
    groups = [g for g, rx in _HOLDING_GROUPS if rx.search(title)]
    if len(groups) > 1:
        return None
    if groups:
        return groups[0] + kind
    return company + kind if company and company != "금융권" else None


def _same_reorg(a: dict, b: dict, dc: dict) -> bool:
    if not a.get("_reorg") or a.get("_reorg") != b.get("_reorg"):
        return False
    try:
        da, db_ = (date.fromisoformat((x.get("pub_date") or "")[:10]) for x in (a, b))
    except ValueError:
        return False
    return abs((da - db_).days) <= dc.get("reorg_window_days", 1)


def _reorg_front(cluster: list) -> None:
    """인사·조직개편 묶음의 대표를 AI·디지털이 제목에 있는 지주 단위 기사로 바꾼다(동점이면 원래 순서)."""
    if len(cluster) < 2 or not any(m.get("_reorg") for m in cluster):
        return

    def pref(m):
        t = m.get("title") or ""
        return (0 if m.get("_reorg") else 1, 0 if _REORG_DIGITAL_RE.search(t) else 1,
                0 if _REORG_GROUPWIDE_RE.search(t) else 1)
    best = min(cluster, key=pref)
    if best is not cluster[0]:
        cluster.remove(best)
        cluster.insert(0, best)


def _gov_actor(title: str, cfg: dict) -> set:
    """정부·공공기관 AI 자료 제목(filter.gov_material)이면 {"정부자료"} — 회사 없는 기사의 중복 비교용."""
    import filter as _flt
    return {"정부자료"} if _flt.gov_material(_flt.normalize_title(title or "", cfg), cfg) else set()


def _prep_article(a: dict, cfg: dict, comp_kw: list) -> None:
    """요약 기반 대조에 쓰는 토큰·회사 정보를 기사 dict에 붙인다."""
    flat = (a.get("summary") or "").replace("\n", " ")
    a["_sum_tokens"] = title_tokens(normalize_title(flat, cfg))
    a["_comp_hits"] = _company_stems(a.get("title"), comp_kw)
    # 제목에 앱 이름만 있는 기사('하나원큐에 … 공급')는 분류된 회사(하나은행)로도 비교한다
    company = (a.get("company") or "").replace(" ", "")
    if company and company != "금융권":
        a["_comp_hits"].add(company)
    import filter as _flt
    # 회사가 없는 업권 기사는 발표 주체 기관(금융보안원=금보원 등)을 회사처럼 본다.
    #   회사가 있는 기사에는 적용하지 않는다 — 같은 기관과 일한 두 회사의 기사가 묶이면 안 된다.
    if not a["_comp_hits"]:
        flat_title = (a.get("title") or "").replace(" ", "")
        for name, forms in (cfg.get("dedup", {}).get("actor_aliases") or {}).items():
            if any(f in flat_title for f in forms):
                a["_comp_hits"].add(name)
        # 정부 AI 자료는 기관 표기가 제각각('개보위'·'개인정보위'·'정부')이라 한 묶음으로 보고 요약 겹침으로 가른다
        a["_comp_hits"] |= _gov_actor(a.get("title"), cfg)
    a["_ttok"] = title_tokens(normalize_title(a.get("title") or "", cfg))
    a["_tcomp"] = company_token_set(a.get("title") or "", comp_kw, cfg)
    a["_reorg"] = None
    if cfg.get("dedup", {}).get("reorg_merge"):
        # 여기의 normalize_title은 소문자화·문장부호 제거를 해서 'NH'·'KB'·'[프로필]'이 안 맞는다 —
        #   원제목에서 한자 약칭만 한글로 바꾼 것(filter.normalize_title)으로 판정한다
        a["_reorg"] = _reorg_key(_flt.normalize_title(a.get("title") or "", cfg), a.get("company"),
                                 a.get("summary"))


def _past_entry(p: dict, cfg: dict, comp_kw: list, obj=None, same_run: bool = False) -> dict:
    """과거(또는 같은 회차 앞 청크) 기사 하나를 대조용 항목으로 만든다.
    obj: 같은 회차 기사의 원본 dict — 묶인 기사를 대표의 _dup_members에 붙일 때 쓴다."""
    e = {"id": p.get("id"), "title": p["title"], "company": p.get("company"), "pub_date": p.get("pub_date"),
         "url": p.get("url") or "", "summary": p["summary"], "_obj": obj, "_same_run": same_run}
    _prep_article(e, cfg, comp_kw)
    return e


def _match_past(a: dict, past_info: list, thr: float, dc: dict):
    """a와 같은 사건인 과거 항목을 찾아 (항목, 겹침)을 반환. 없으면 None.
    기준선(thr) 이상이면 날짜 무관, 완화 규칙은 같은 날일 때만."""
    for pe in past_info:
        if _same_reorg(a, pe, dc):
            return pe, token_overlap(a["_sum_tokens"], pe["_sum_tokens"])
        if not (a["_comp_hits"] & pe["_comp_hits"]):
            continue
        ov = token_overlap(a["_sum_tokens"], pe["_sum_tokens"])
        if ov < thr:
            if not same_day(a, pe):
                continue
            ov = _relaxed_overlap(a, pe, dc)
            if ov is None:
                continue
        return pe, ov
    return None


def dedup_by_summary(articles: list[dict], cfg: dict, conn=None, prior=None) -> None:
    """요약 완료 후 2차 중복 판정 — 제목만으론 못 잡는 '같은 사건, 다른 제목'을 잡는다.

    prior: 같은 회차에서 앞서 처리돼 이미 저장된 청크의 기사들. delivered는 회차가 끝나야 켜지므로
    DB 조회만으로는 이 기사들이 '과거'로 보이지 않는다. 실측(2026-12): 같은 회차 안에서 청크(40건)를
    넘어 갈라진 같은 사건 기사가 그대로 화면에 남았다(KB증권·토스뱅크·우리은행 해킹 등 요약 겹침 0.45~0.52).

    실측(2026-07-26): "KB국민, JP모건 키넥시스 활용 송금 서비스 출시" vs
    "KB국민은행, 블록체인 기반 국제결제망으로 기업결제 서비스 혁신" — 제목 토큰
    겹침 0.25(임계 0.35 미달)로 살아남았지만, 요약 겹침은 0.52로 명백히 같은 사건.
    제목이 매체마다 완전히 다른 문장으로 쓰이는 반면, Groq 요약은 개조식으로
    정규화돼 있어 같은 사건이면 핵심 사실(주체·기술명·숫자)이 그대로 겹친다.

    적용 범위를 좁게 잡는다 — 같은 날 + 같은 회사(제목에서 추출) + 요약 겹침 高만
    묶는다. 이미 검증(2026-07-24 세션)에서 회사 무관 조건으로는 15쌍 중 1쌍이
    오병합됐으나, 이번엔 시간 여유가 없어 같은 조건(같은 회사)만 우선 반영한다.
    """
    dc = cfg["dedup"]
    thr = dc.get("summary_dup_threshold", 0.5)
    try:
        import filter as _flt
        comp_kw = _flt.company_keywords(cfg)
    except Exception:
        comp_kw = []

    cands = [a for a in articles if not a.get("excluded") and a.get("summary_ok")
             and a.get("summary")]
    # 후보가 1건이어도 과거 기사와의 대조는 해야 한다. 예전엔 2건 미만이면 여기서 바로 반환해
    # 새 기사가 적은 회차(대부분의 정기 실행)에서는 회차 간 요약 대조가 통째로 생략됐다.
    if not cands:
        return

    for a in cands:
        _prep_article(a, cfg, comp_kw)

    cands.sort(key=_score, reverse=True)
    clusters: list[list[dict]] = []
    for a in cands:
        hit = None                     # (클러스터, 겹침 값)
        for cl in clusters:
            rep = cl[0]
            # 인사·조직개편 발표는 회사명·요약이 달라도 합류 — 묶음의 첫 발표 기사와만 비교(날짜 체인 방지)
            anchor = next((m for m in cl if m.get("_reorg")), None)
            if anchor is not None and _same_reorg(a, anchor, dc):
                hit = (cl, token_overlap(a["_sum_tokens"], anchor["_sum_tokens"]))
                break
            # 기준선 이상이면 대표와의 겹침으로 합류 (기존 규칙)
            if same_day(a, rep) and (a["_comp_hits"] & rep["_comp_hits"]):
                ov = token_overlap(a["_sum_tokens"], rep["_sum_tokens"])
                if ov >= thr:
                    hit = (cl, ov)
                    break
            # 완화 규칙(숫자·제목 보조 신호)은 묶음 안 아무 멤버와든 — 같은 사건 기사가
            #   대표와는 표현이 멀어도 다른 멤버와는 가까운 경우가 흔하다(행장 인터뷰 기사 등).
            for m in cl:
                if same_day(a, m) and (a["_comp_hits"] & m["_comp_hits"]):
                    ov = _relaxed_overlap(a, m, dc)
                    if ov is not None:
                        hit = (cl, ov)
                        break
            if hit:
                break
        if hit:
            hit[0].append(a)
            a["_cl_ov"] = hit[1]
        else:
            clusters.append([a])

    for cl in clusters:
        if len(cl) < 2:
            continue
        _reorg_front(cl)
        rep = cl[0]
        rep.pop("_cl_ov", None)
        rep.setdefault("_dup_members", [])
        for dup in cl[1:]:
            ov = dup.pop("_cl_ov", None)
            if ov is None:
                ov = token_overlap(dup["_sum_tokens"], rep["_sum_tokens"])
            reorg = bool(dup.get("_reorg")) and dup.get("_reorg") == rep.get("_reorg")
            dup["excluded"] = 1
            dup["exclude_reason"] = "중복(%s | 대표: %s)" % (
                "인사·조직개편" if reorg else "요약기준 %.2f" % ov, rep["title"][:26])
            dup["_dup_ref"] = rep["title"]
            dup["_dup_score"] = ov
            rep["_dup_members"].append((dup["title"], dup.get("press") or "",
                                        "인사·조직개편" if reorg else f"요약겹침 {ov:.2f}",
                                        dup.get("naver_url") or dup.get("original_url") or ""))
            # dup이 앞 단계(제목 기준)에서 이미 자기 클러스터의 '대표'였다면,
            # 그 멤버들이 고아가 되어 화면에 별도 사건처럼 남는다.
            #   실측: 한컴위드 안면인증 기사 10건이 2개 사건으로 쪼개져 보였다
            #   (ziksir 기사가 1번 클러스터의 멤버이자 2번 클러스터의 대표).
            #   멤버를 새 대표로 옮기고 참조도 갱신한다.
            for m in dup.pop("_dup_members", []):
                rep["_dup_members"].append(m)
            dup["_dup_members"] = []

    # --- 회차 간: 과거 delivered 기사의 요약과 대조 ---
    #   제목 토큰은 한국어 복합명사 때문에 '블록체인망 vs 블록체인'을 못 잡는다.
    #   요약은 개조식으로 정규화돼 있어 같은 사건이면 핵심 사실이 그대로 겹친다.
    if conn is None and not prior:
        return
    past_info = []
    if conn is not None:
        try:
            for p in dbm.find_delivered_summaries(conn, days=dc.get("cross_run_days", 3)):
                past_info.append(_past_entry(dict(p), cfg, comp_kw))
        except Exception:
            past_info = []
    # 같은 회차의 앞 청크 — 아직 delivered가 아니라 DB 조회에는 안 잡힌다
    for p in (prior or []):
        if p.get("excluded") or not p.get("summary_ok") or not p.get("summary"):
            continue
        past_info.append(_past_entry(
            {"title": p.get("title"), "summary": p["summary"], "company": p.get("company"),
             "pub_date": p.get("pub_date"),
             "url": p.get("naver_url") or p.get("original_url") or ""},
            cfg, comp_kw, obj=p, same_run=True))
    if not past_info:
        return
    for a in articles:
        if a.get("excluded") or not a.get("_sum_tokens"):
            continue
        hit = _match_past(a, past_info, thr, dc)
        if not hit:
            continue
        pe, ov = hit
        ptitle, pcompany, pdate, purl = pe["title"], pe["company"], pe["pub_date"], pe["url"]

        def _mark(x, sc):
            """x를 pe의 중복으로 표시 — 사유 형식은 similar.py가 읽는 것에 맞춘다."""
            x["excluded"] = 1
            reorg = bool(x.get("_reorg")) and x.get("_reorg") == pe.get("_reorg")
            if pe["_same_run"]:
                # 같은 회차 앞 청크 기사 — 같은 회차 안의 중복과 같은 형식으로 남긴다.
                #   similar.py는 '중복(… | 대표: 제목)'만 같은 회차 카드에 연결하고, '기열람(…)'은
                #   더 이른 회차의 카드에만 붙인다. 형식을 틀리면 '비슷한 기사'에 안 나온다.
                x["exclude_reason"] = "중복(%s | 대표: %s)" % (
                    "인사·조직개편" if reorg else "요약기준 %.2f" % sc, ptitle[:26])
                if pe["_obj"] is not None:
                    pe["_obj"].setdefault("_dup_members", []).append(
                        (x.get("title"), x.get("press") or "",
                         "인사·조직개편" if reorg else f"요약겹침 {sc:.2f}",
                         x.get("naver_url") or x.get("original_url") or ""))
            else:
                # '동일 사건 <점수>: <제목>' 형식으로 읽는다 — 붙여 쓰면 연결되지 않는다
                x["exclude_reason"] = "기열람(%s 동일 사건 %.2f: %s)" % (
                    "인사·조직개편" if reorg else "요약", sc, ptitle[:24])
            x["_dup_ref"] = ptitle
            x["_dup_ref_company"] = pcompany
            x["_dup_ref_date"] = pdate
            x["_dup_ref_url"] = purl
            x["_dup_score"] = sc

        _mark(a, ov)
        # 이 기사가 배치 클러스터의 대표였다면 멤버들도 같은 과거 기사로 옮긴다.
        #   안 그러면 대표만 사라지고 멤버들이 별도 사건처럼 남고, 멤버의 사유가
        #   사라진 대표를 가리켜 '비슷한 기사'에서 길을 잃는다.
        if a.pop("_dup_members", None):
            for sib in articles:
                if sib is not a and sib.get("_dup_ref") == a["title"]:
                    _mark(sib, sib.get("_dup_score") or ov)
        a["_dup_members"] = []


# 이번 실행에서 사후 중복으로 화면에서 내린 기사 — main이 제외 목록(감사 패널)에 더한다.
LATE_DROPPED: list = []


def dedup_filled_summary(conn, cfg: dict, art_id: int):
    """요약이 나중에 채워진 기사(backfill·본문 재추출)를 이미 반영된 비슷한 기사와 대조해,
    같은 사건이면 화면에서 내린다. 내렸으면 감사 패널용 dict, 아니면 None.

    왜: 요약 기반 중복 판정(dedup_by_summary)은 새 기사가 요약된 직후에만 돈다. Groq 한도로 요약이
    비어 저장된 기사는 비교할 요약이 없어 판정을 통과하고, 다음 회차에 요약이 채워져도 다시 판정하지
    않았다. 실측(2026-12-08): 카카오뱅크 '내 신용정보' 개편 기사 두 건(요약 겹침 0.54)이 이렇게 남았다.

    어떻게: 같은 규칙(_match_past: 기준선 + 완화 규칙)으로, 이 기사의 게재일 ±cross_run_days일에 반영된
    기사(이번 회차 대기분 포함)와 대조한다. 같은 사건이면 `dup_of`에 대표 id를 적는다 — 행은 지우지 않고
    `delivered=1`도 그대로 둔다. 그래야 ① 같은 URL이 다시 수집돼도 '기열람'으로 막히고 ② 요약 캐시가 살고
    ③ cleanup이 지우지 않는다. 화면·이력·과거 비교 쿼리는 `dup_of IS NULL`만 본다.

    기사는 사라지지 않는다: excluded_log에 사유를 남겨 대표 카드의 '비슷한 기사'에 나오고,
    이 기사가 다른 기사들의 대표였다면 그 기사들의 참조도 새 대표로 옮긴다.
    """
    dc = cfg.get("dedup", {})
    row = conn.execute(
        """SELECT id, title, summary, summary_ok, company, pub_date, press, naver_url, original_url, run_id, dup_of
           FROM articles WHERE id=?""", (art_id,)).fetchone()
    if not row or row["dup_of"] is not None or not row["summary_ok"] or not row["summary"]:
        return None
    import filter as _flt
    if _flt.award_summary(row["summary"], cfg):        # 요약이 채워지고 보니 시상 기사
        drop = _hide_by_rule(conn, dict(row), conn.execute("SELECT MAX(id) FROM runs").fetchone()[0], "무관(시상)")
        LATE_DROPPED.append(drop)
        conn.commit()
        return drop
    if _flt.csr_summary(row["title"], row["summary"], cfg):
        drop = _hide_by_rule(conn, dict(row), conn.execute("SELECT MAX(id) FROM runs").fetchone()[0], "무관(사회공헌)")
        LATE_DROPPED.append(drop)
        conn.commit()
        return drop
    if not dc.get("backfill_dedup", True):
        return None
    x = dict(row)
    x["url"] = x.get("naver_url") or x.get("original_url") or ""
    try:
        import filter as _flt
        comp_kw = _flt.company_keywords(cfg)
    except Exception:
        comp_kw = []
    _prep_article(x, cfg, comp_kw)
    try:
        day = date.fromisoformat((x.get("pub_date") or "")[:10])
    except ValueError:
        return None
    if not x["_comp_hits"]:
        return None
    span = timedelta(days=dc.get("cross_run_days", 3))
    cur_run = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    cands = conn.execute(
        """SELECT id, title, summary, company, pub_date, run_id,
                  COALESCE(NULLIF(naver_url, ''), original_url) AS url
           FROM articles
           WHERE id != ? AND excluded=0 AND dup_of IS NULL AND summary_ok=1 AND summary IS NOT NULL
             AND (delivered=1 OR run_id=?) AND substr(pub_date, 1, 10) BETWEEN ? AND ?""",
        (x["id"], cur_run, (day - span).isoformat(), (day + span).isoformat())).fetchall()
    past_info = []
    for c in cands:
        e = _past_entry(dict(c), cfg, comp_kw)
        e["_run_id"] = c["run_id"]
        past_info.append(e)
    hit = _match_past(x, past_info, dc.get("summary_dup_threshold", 0.5), dc)
    if not hit:
        return None
    pe, ov = hit
    drop = _hide_as_dup(conn, x, pe, ov, cur_run)
    conn.commit()
    return drop


def _hide_as_dup(conn, x: dict, pe: dict, ov: float, cur_run: int) -> dict:
    """x를 pe(대표)의 중복으로 화면에서 내린다 — `dup_of`에 대표 id, 제외 로그에 사유. 커밋은 호출하는 쪽이 한다."""
    # 대표가 이번 회차 대기분이면 같은 회차 형식('중복')으로 — similar.py가 같은 회차 카드에만 연결한다
    reorg = bool(x.get("_reorg")) and x.get("_reorg") == pe.get("_reorg")
    if pe.get("_run_id") == cur_run:
        reason = "중복(%s | 대표: %s)" % ("인사·조직개편" if reorg else "요약기준 %.2f" % ov, pe["title"][:26])
    else:
        reason = "기열람(%s 동일 사건 %.2f: %s)" % ("인사·조직개편" if reorg else "요약", ov, pe["title"][:24])
    from db import now_kst
    conn.execute("UPDATE articles SET dup_of=? WHERE id=?", (pe["id"], x["id"]))
    conn.execute(
        """INSERT INTO excluded_log (run_id, title, url, press, reason, pub_date, collected_at)
           VALUES (?,?,?,?,?,?,?)""",
        (cur_run, x["title"], x["url"], x.get("press"), reason, x.get("pub_date"), now_kst().isoformat()))
    # 이 기사를 대표로 가리키던 제외 기록(제목·본문 중복 등)을 새 대표로 옮긴다 — 안 그러면 '비슷한 기사'가 길을 잃는다
    for lid, lreason in conn.execute(
            "SELECT id, reason FROM excluded_log WHERE reason LIKE '중복(%)' OR reason LIKE '기열람(%)'").fetchall():
        n = 26 if "대표: " in (lreason or "") else 24
        if (lreason or "").endswith((x["title"] or "")[:n] + ")") and len(lreason) > n + 1:
            conn.execute("UPDATE excluded_log SET reason=? WHERE id=?",
                         (lreason[:-(n + 1)] + (pe["title"] or "")[:n] + ")", lid))
    drop = {"title": x["title"], "press": x.get("press"), "pub_date": x.get("pub_date"), "exclude_reason": reason}
    LATE_DROPPED.append(drop)
    return drop


def dedup_displayed_bulk(conn, cfg: dict, days: int = 60, dry_run: bool = False) -> dict:
    """이미 화면에 올라간 같은 사건 기사를 한 번에 정리한다 — 요약 중복 판정이 도입되기 전(또는 청크 경계·요약 지연으로
    놓친) 쌍이 대상이다. 같은 사건끼리 묶어 대표 1건만 남기고 나머지는 `dup_of`로 내린다(dedup_filled_summary와 같은 방식).

    규칙: 새 기사 판정과 같은 규칙(_match_past: 기준선 + 완화 규칙)을 쓴다. 기준선은 게재일 ±cross_run_days일,
    완화 규칙은 같은 날이고, 완화 규칙은 묶음 안 아무 멤버와 비교한다. 기준선 판정은 대표하고만 비교한다(체인 방지).
    대표: 묶음기사가 아니고 → 본문 추출 성공 → 신뢰 매체 → 먼저 반영된 순 (새 기사 판정의 대표 우선순위와 같은 취향).
    안전장치: 내릴 기사가 대상의 `dedup.bulk_cleanup_max_ratio`(기본 0.15)를 넘으면 아무것도 하지 않고 중단한다.
    dry_run이면 DB를 바꾸지 않고 계획만 돌려준다.
    반환: {"candidates": n, "clusters": [[(기사, 점수) ...]], "hidden": n, "aborted": bool}
    """
    dc = cfg.get("dedup", {})
    thr = dc.get("summary_dup_threshold", 0.5)
    span = dc.get("cross_run_days", 3)
    try:
        import filter as _flt
        comp_kw = _flt.company_keywords(cfg)
    except Exception:
        comp_kw = []
    from db import now_kst
    cutoff = (now_kst() - timedelta(days=days)).date().isoformat()
    rows = conn.execute(
        """SELECT id, title, summary, company, pub_date, press, naver_url, original_url, run_id, extract_ok
           FROM articles
           WHERE delivered=1 AND excluded=0 AND dup_of IS NULL AND summary_ok=1 AND summary IS NOT NULL
             AND substr(pub_date, 1, 10) >= ?""", (cutoff,)).fetchall()
    arts = []
    for r in rows:
        a = dict(r)
        a["url"] = a.get("naver_url") or a.get("original_url") or ""
        a["_run_id"] = a["run_id"]
        _prep_article(a, cfg, comp_kw)
        try:
            a["_day"] = date.fromisoformat((a.get("pub_date") or "")[:10])
        except ValueError:
            a["_day"] = None
        arts.append(a)
    res = {"candidates": len(arts), "clusters": [], "hidden": 0, "aborted": False}

    def _rank(a):
        press = a.get("press") or ""
        return (1 if _ROUNDUP_RE.search(a.get("title") or "") else 0,
                0 if a.get("extract_ok") else 1,
                0 if any(p in press for p in TRUSTED_PRESS) else 1,
                a["id"])
    arts.sort(key=_rank)

    clusters: list[list[dict]] = []          # 각 묶음의 [0]이 대표
    by_stem: dict = {}                       # 회사 어간 → 묶음 번호들
    by_reorg: dict = {}                      # 인사·조직개편 키 → 묶음 번호들
    for a in arts:
        if a["_day"] is None or not (a["_comp_hits"] or a["_reorg"]):
            clusters.append([a])
            continue
        hit = None
        seen = set()
        for ci in by_reorg.get(a["_reorg"], ()):
            anchor = next(m for m in clusters[ci] if m["_reorg"] == a["_reorg"])
            if _same_reorg(a, anchor, dc):
                hit = (ci, token_overlap(a["_sum_tokens"], anchor["_sum_tokens"]))
                break
        for stem in (() if hit else a["_comp_hits"]):
            for ci in by_stem.get(stem, ()):
                if ci in seen:
                    continue
                seen.add(ci)
                cl = clusters[ci]
                rep = cl[0]
                if rep["_day"] is not None and abs((a["_day"] - rep["_day"]).days) <= span:
                    h = _match_past(a, [rep], thr, dc)
                    if h:
                        hit = (ci, h[1])
                        break
                for m in cl:                 # 완화 규칙은 묶음 안 아무 멤버와든 (같은 날·같은 회사)
                    if m["_day"] == a["_day"] and (a["_comp_hits"] & m["_comp_hits"]):
                        ov = _relaxed_overlap(a, m, dc)
                        if ov is not None:
                            hit = (ci, ov)
                            break
                if hit:
                    break
            if hit:
                break
        if hit:
            ci = hit[0]
            clusters[ci].append(a)
            a["_bulk_ov"] = hit[1]
        else:
            clusters.append([a])
            ci = len(clusters) - 1
        if not hit or a["_reorg"]:          # 인사 묶음은 계열사 이름으로도 찾을 수 있게 등록
            for stem in a["_comp_hits"]:
                if ci not in by_stem.setdefault(stem, []):
                    by_stem[stem].append(ci)
        if a["_reorg"] and ci not in by_reorg.setdefault(a["_reorg"], []):
            by_reorg[a["_reorg"]].append(ci)
    multi = [cl for cl in clusters if len(cl) > 1]
    for cl in multi:
        _reorg_front(cl)
    res["clusters"] = [[(m, m.get("_bulk_ov")) for m in cl] for cl in multi]
    res["hidden"] = sum(len(cl) - 1 for cl in multi)
    if res["hidden"] > len(arts) * dc.get("bulk_cleanup_max_ratio", 0.15):
        res["aborted"] = True
        return res
    if dry_run:
        return res
    cur_run = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    for cl in multi:
        rep = cl[0]
        for m in cl[1:]:
            _hide_as_dup(conn, m, rep, m.get("_bulk_ov") or 0.0, cur_run)
    conn.commit()
    return res


def run_bulk_once(conn, cfg: dict):
    """설정 `dedup.bulk_cleanup`에 라벨이 있고 그 라벨의 완료 표지(maintenance)가 없을 때만 일괄 정리를 한 번 한다.
    다시 하고 싶으면 라벨을 바꾼다. 실패하면 표지를 남기지 않아 다음 실행에서 다시 시도한다(정리는 멱등).
    안전 상한에 걸려 중단됐으면 표지에 '중단'을 남겨 매 실행 반복하지 않는다. 결과 dict 또는 None(할 일 없음)."""
    dc = cfg.get("dedup", {})
    label = dc.get("bulk_cleanup")
    if not label:
        return None
    key = "bulk_dedup:%s" % label
    if conn.execute("SELECT 1 FROM maintenance WHERE key=?", (key,)).fetchone():
        return None
    from db import now_kst
    res = dedup_displayed_bulk(conn, cfg, days=dc.get("bulk_cleanup_days", 60))
    note = ("중단: 내릴 기사 %d건이 대상 %d건의 상한을 넘음" % (res["hidden"], res["candidates"])
            if res["aborted"] else "대상 %d건 중 %d건을 %d개 묶음에서 내림" % (res["candidates"], res["hidden"], len(res["clusters"])))
    conn.execute("INSERT OR REPLACE INTO maintenance(key, done_at, note) VALUES (?,?,?)",
                 (key, now_kst().isoformat(), note))
    conn.commit()
    res["note"] = note
    return res


def run_award_cleanup_once(conn, cfg: dict):
    """화면에 이미 올라간 시상 기사를 한 번 내린다(설정 `filters.award_cleanup` 라벨당 1회).

    제목과 저장된 요약 첫 줄로 판정한다. 행은 지우지 않고 `dup_of=0`(대표 없음)으로 숨긴다 — `delivered=1`이
    남아 같은 URL이 다시 수집되지 않고, 되돌리려면 NULL로 바꾸면 된다.
    반환: 내린 건수, 할 일이 없으면 None."""
    label = (cfg.get("filters") or {}).get("award_cleanup")
    if not label:
        return None
    key = "award:%s" % label
    if conn.execute("SELECT 1 FROM maintenance WHERE key=?", (key,)).fetchone():
        return None
    import filter as _flt
    from db import now_kst
    rows = conn.execute(
        """SELECT id, title, summary, press, pub_date, naver_url, original_url FROM articles
           WHERE delivered=1 AND excluded=0 AND dup_of IS NULL""").fetchall()
    hits = [dict(r) for r in rows
            if _flt.award_title(_flt.normalize_title(r["title"] or "", cfg), cfg)
            or _flt.award_summary(r["summary"], cfg)]
    note = "%d건 내림" % len(hits)
    if len(hits) > len(rows) * cfg.get("dedup", {}).get("bulk_cleanup_max_ratio", 0.15):
        note, hits = "중단: 내릴 기사 %d건이 상한을 넘음" % len(hits), []
    cur_run = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    for a in hits:
        LATE_DROPPED.append(_hide_by_rule(conn, a, cur_run, "무관(시상)"))
    conn.execute("INSERT OR REPLACE INTO maintenance(key, done_at, note) VALUES (?,?,?)",
                 (key, now_kst().isoformat(), note))
    conn.commit()
    return len(hits)


def run_rule_cleanup_once(conn, cfg: dict):
    """넓힌 인사·증권사 리포트·봉사·전략산업 규칙에 걸리는, 이미 화면에 올라간 기사를 한 번 내린다
    (설정 `filters.rule_cleanup` 라벨당 1회). 반환: 내린 건수, 할 일이 없으면 None.

    제목의 '꼬리표'·'끝' 규칙만 소급한다 — 증권사명 뒤 인용(STOCK_REPORT_RE)은 자사 실적을 말한
    제목('미래에셋證 "…흑자"')에도 맞아서 이미 반영된 기사에는 적용하지 않는다."""
    label = (cfg.get("filters") or {}).get("rule_cleanup")
    if not label:
        return None
    key = "rules:%s" % label
    if conn.execute("SELECT 1 FROM maintenance WHERE key=?", (key,)).fetchone():
        return None
    import filter as _flt
    from db import now_kst
    rows = conn.execute(
        """SELECT id, title, summary, press, pub_date, naver_url, original_url FROM articles
           WHERE delivered=1 AND excluded=0 AND dup_of IS NULL""").fetchall()
    relevance = _flt.relevance_keywords(cfg)
    hits = []
    for r in rows:
        t = _flt.normalize_title(r["title"] or "", cfg)
        if _flt.PERSONNEL_RE.search(t):
            hits.append((dict(r), "무관(인사·부고)"))
        elif _flt.STOCK_REPORT_TAIL_RE.search(t) or _flt.STOCK_REPORT_ANGLE_RE.search(t):
            hits.append((dict(r), "무관(증권사 종목 리포트)"))
        elif _flt.csr_summary(r["title"], r["summary"], cfg):
            hits.append((dict(r), "무관(사회공헌)"))
        elif "전략산업" in t and not _flt._hit(t, relevance):
            hits.append((dict(r), "무관(전략산업 기사)"))
    note = "%d건 내림" % len(hits)
    if len(hits) > len(rows) * cfg.get("dedup", {}).get("bulk_cleanup_max_ratio", 0.15):
        note, hits = "중단: 내릴 기사 %d건이 상한을 넘음" % len(hits), []
    cur_run = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    for a, reason in hits:
        LATE_DROPPED.append(_hide_by_rule(conn, a, cur_run, reason))
    conn.execute("INSERT OR REPLACE INTO maintenance(key, done_at, note) VALUES (?,?,?)",
                 (key, now_kst().isoformat(), note))
    conn.commit()
    return len(hits)


def _hide_by_rule(conn, a: dict, cur_run: int, reason: str) -> dict:
    """규칙에 걸린 기사를 화면에서 내린다 — `dup_of=0`(대표 없음)과 제외 로그. 커밋은 호출하는 쪽이 한다."""
    from db import now_kst
    url = a.get("url") or a.get("naver_url") or a.get("original_url") or ""
    conn.execute("UPDATE articles SET dup_of=0 WHERE id=?", (a["id"],))
    conn.execute(
        """INSERT INTO excluded_log (run_id, title, url, press, reason, pub_date, collected_at)
           VALUES (?,?,?,?,?,?,?)""",
        (cur_run, a["title"], url, a.get("press"), reason, a.get("pub_date"), now_kst().isoformat()))
    return {"title": a["title"], "press": a.get("press"), "pub_date": a.get("pub_date"), "exclude_reason": reason}


def dedup_before_summary(articles: list[dict], cfg: dict, conn=None) -> dict:
    """요약 전 중복 판정 — 같은 사건인 기사는 요약(LLM 호출)하기 전에 걸러 시간·토큰을 아낀다.

    왜: 요약 후에야 중복으로 버려지는 기사가 14일간 434건(하루 31건)이었다. 오늘 한 실행은 첫 40건 묶음에서
    26건을 요약한 뒤 12건(46%)을 중복으로 버렸다. 요약은 분당 4~5건이 한계라 이 헛수고가 실행 시간을 좌우한다.

    어떻게(요약 없이 본문만으로):
      1) 과거와 같은 사건 — 최근 반영된 같은 회사 기사의 요약 핵심어가 이 기사 본문(앞 1,500자)에 얼마나 들어 있나.
         cov = |과거 요약 토큰 ∩ 본문 토큰| / |과거 요약 토큰| >= presummary_past_threshold(0.65) 이고 공통 6개 이상.
      2) 묶음 안 중복 — 같은 날·같은 회사 기사끼리 본문 핵심어 겹침(짧은 쪽 기준) >= presummary_batch_threshold(0.50).
         점수가 높은 기사 하나(대표)만 남기고 나머지는 요약하지 않는다.
    실측(2026-10-29, 요약 후 중복으로 버려졌던 기사와 정상 반영 기사 각 120건 안팎): 과거 0.65에서 포착 57%, 묶음 0.50에서 54%.
    오탐 후보로 잡힌 쌍을 눈으로 보니 대부분 실제 같은 사건이었다(현대해상 AX 페스티벌, 삼성화재 AI 어드바이저 등).
    나머지는 기존 요약 기반 판정(dedup_by_summary)이 그대로 잡는다 — 이 함수는 안전망을 대체하지 않고 앞당길 뿐이다.

    걸러진 기사는 사라지지 않는다: excluded/exclude_reason/_dup_ref*가 기존 중복과 같은 형식으로 남고
    제외 로그·검수 목록·'비슷한 기사' 팝업에 그대로 나온다(원칙 4).
    반환: {"past": 과거와 같은 사건 건수, "batch": 묶음 내 중복 건수}
    """
    dc = cfg["dedup"]
    res = {"past": 0, "batch": 0}
    if not dc.get("presummary", True):
        return res
    t_past = dc.get("presummary_past_threshold", 0.65)
    t_batch = dc.get("presummary_batch_threshold", 0.50)
    min_common = dc.get("presummary_min_common", 6)
    min_body = dc.get("presummary_min_body", 300)
    lead = dc.get("presummary_body_chars", 1500)
    try:
        import filter as _flt
        comp_kw = _flt.company_keywords(cfg)
    except Exception:
        comp_kw = []

    cands = [a for a in articles if not a.get("excluded") and len(a.get("body") or "") >= min_body]
    for a in cands:
        a["_btok"] = title_tokens(normalize_title(a["body"][:lead], cfg))
        a["_pcomp"] = _company_stems(a.get("title"), comp_kw) or _gov_actor(a.get("title"), cfg)
    if not cands:
        return res

    # 1) 과거 반영 기사와 같은 사건
    past_info = []
    if conn is not None:
        try:
            past = dbm.find_delivered_summaries(conn, days=dc.get("cross_run_days", 3))
        except Exception:
            past = []
        for p in past:
            flat = (p["summary"] or "").replace("\n", " ")
            ptok = title_tokens(normalize_title(flat, cfg))
            if len(ptok) >= 4:
                past_info.append((ptok, _company_stems(p["title"], comp_kw) or _gov_actor(p["title"], cfg),
                                  p["title"], p["company"], p["pub_date"], p["url"]))
    for a in cands:
        best = None
        for ptok, pcomp, ptitle, pcompany, pdate, purl in past_info:
            if not (a["_pcomp"] & pcomp):
                continue
            inter = len(ptok & a["_btok"])
            if inter < min_common:
                continue
            cov = inter / len(ptok)
            if cov >= t_past and (best is None or cov > best[0]):
                best = (cov, ptitle, pcompany, pdate, purl)
        if best:
            cov, ptitle, pcompany, pdate, purl = best
            a["excluded"] = 1
            a["exclude_reason"] = "기열람(동일 사건 %.2f: %s)" % (cov, ptitle[:24])       # similar.py가 읽는 형식
            a["_dup_ref"], a["_dup_ref_company"], a["_dup_ref_date"], a["_dup_ref_url"] = ptitle, pcompany, pdate, purl
            a["_dup_score"] = cov
            for _m in a.pop("_dup_members", []):          # 제목 기준 묶음의 대표였다면 멤버도 같은 과거 기사를 가리키게
                for sib in articles:
                    if sib is not a and sib.get("_dup_ref") == a["title"]:
                        sib["_dup_ref"], sib["_dup_ref_company"], sib["_dup_ref_date"], sib["_dup_ref_url"] = ptitle, pcompany, pdate, purl
            a["_dup_members"] = []
            res["past"] += 1

    # 2) 같은 묶음 안의 같은 사건 — 대표 1건만 요약
    rest = sorted((a for a in cands if not a.get("excluded")), key=_score, reverse=True)
    clusters: list[list[dict]] = []
    for a in rest:
        for cl in clusters:
            rep = cl[0]
            if not same_day(a, rep) or not (a["_pcomp"] & rep["_pcomp"]):
                continue
            inter = len(a["_btok"] & rep["_btok"])
            if inter >= min_common and inter / max(1, min(len(a["_btok"]), len(rep["_btok"]))) >= t_batch:
                cl.append(a)
                break
        else:
            clusters.append([a])
    for cl in clusters:
        if len(cl) < 2:
            continue
        rep = cl[0]
        rep.setdefault("_dup_members", [])
        for dup in cl[1:]:
            ov = len(dup["_btok"] & rep["_btok"]) / max(1, min(len(dup["_btok"]), len(rep["_btok"])))
            dup["excluded"] = 1
            dup["exclude_reason"] = "중복(본문유사 %.2f | 대표: %s)" % (ov, rep["title"][:26])   # similar.py가 읽는 형식
            dup["_dup_ref"] = rep["title"]
            dup["_dup_score"] = ov
            rep["_dup_members"].append((dup["title"], dup.get("press") or "", f"본문겹침 {ov:.2f}",
                                        dup.get("naver_url") or dup.get("original_url") or ""))
            for m in dup.pop("_dup_members", []):          # dup이 앞 단계 묶음의 대표였다면 멤버를 새 대표로 옮긴다
                rep["_dup_members"].append(m)
            dup["_dup_members"] = []
            res["batch"] += 1
    return res


def dedup(conn, articles: list[dict], cfg: dict) -> list[dict]:
    """excluded 안 된 기사들에 대해:
    1) 과거 delivered 완전 일치 → 기열람 제외
    2) 배치 내 해시·유사도 중복 → 대표 1건 외 중복 표시
    반환: 동일 리스트 (excluded/exclude_reason/dup_of 갱신)"""
    thr = cfg["dedup"]["title_similarity_threshold"]
    # 회차 간(기열람) 완화 임계 — 같은 회사일 때만 적용
    cross_thr = cfg["dedup"].get("cross_run_threshold", 0.38)
    try:
        import filter as _flt
        comp_kw = _flt.company_keywords(cfg)
    except Exception:
        comp_kw = []

    # 정규화·해시·fingerprint 부여
    for a in articles:
        a["norm_title"] = normalize_title(a["title"], cfg)
        a["norm_title_hash"] = sha(a["norm_title"])
        a["body_hash"] = sha(a["body"]) if a.get("body") else None
        a["body_fingerprint"] = format(simhash(a.get("body") or ""), "x")
        a["_tokens"] = title_tokens(a["norm_title"])

    # 1-a) 과거 delivered 완전 일치 (URL / 정규화 제목)
    for a in articles:
        if a.get("excluded"):
            continue
        hit = dbm.url_or_title_delivered(conn, a["url_hash"], a["norm_title_hash"])
        if hit:
            a["excluded"] = 1
            a["exclude_reason"] = "기열람(delivered 완전 일치)"
            a["_dup_ref"] = hit.get("title")
            a["_dup_ref_company"] = hit.get("company")
            a["_dup_ref_date"] = hit.get("pub_date")
            a["_dup_ref_url"] = hit.get("url")

    # 1-b) 과거 delivered 재탕 제외 — 두 방식 병행
    #      (i) 본문 simhash 거리 <=3 (완전 재탕)
    #      (ii) 제목 핵심 토큰 겹침 >=0.5 (같은 사건 다른 제목)
    #           같은 보도자료를 매체가 다시 쓴 경우 본문 지문은 벌어져도
    #           제목의 회사·브랜드·핵심어는 공유됨
    past = dbm.find_delivered_for_dedup(conn, days=3)
    if past:
        past_info = []
        for p in past:
            past_info.append((p["body_fingerprint"], p["title"],
                              title_tokens(normalize_title(p["title"], cfg)),
                              company_hits(p["title"], comp_kw),
                              p["company"], p["pub_date"], p["url"],
                              company_token_set(p["title"], comp_kw, cfg)))
        for a in articles:
            if a.get("excluded"):
                continue
            atok = a["_tokens"]
            acomp = company_hits(a.get("title"), comp_kw)
            actok = company_token_set(a.get("title"), comp_kw, cfg)
            try:
                afp = int(a["body_fingerprint"], 16) if a.get("body") else 0
            except (ValueError, TypeError):
                afp = 0
            for fp, ptitle, ptok, pcomp, pcompany, pdate, purl, pctok in past_info:
                # (i) 본문 완전 재탕
                if afp:
                    try:
                        if hamming(afp, int(fp, 16)) <= 3:
                            a["excluded"] = 1
                            a["exclude_reason"] = f"기열람(본문 재탕: {ptitle[:24]})"
                            a["_dup_ref"] = ptitle
                            a["_dup_ref_company"] = pcompany
                            a["_dup_ref_date"] = pdate
                            a["_dup_ref_url"] = purl
                            break
                    except (ValueError, TypeError):
                        pass
                # (ii) 제목 핵심 토큰 겹침 (같은 사건)
                #   실측: 회차를 넘나드는 실제 중복은 0.35~0.44에 몰려 있고
                #   0.45~0.49 구간은 비어 있다. 0.5 단일 임계로는 거의 다 샜다.
                #   회사가 같으면 완화 임계(cross_run)를 적용해 잡는다.
                #   단, 겹침은 회사명을 뺀 '내용 토큰'으로 잰다 — 회사명이
                #   게이트와 점수에 이중으로 쓰이면 무관한 기사가 묶인다.
                #
                #   회사가 둘 다 잡히는데 서로 다르면(explicit conflict) 겹침이
                #   아무리 높아도 매칭하지 않는다. 예전엔 ov>=0.5 무조건매칭이
                #   이 검사보다 먼저 통과돼, "우리은행 AX" 기사와 "모건스탠리
                #   AI 도입" 기사가 공통 토큰 'ai'·'기업' 둘만으로 묶였다.
                if acomp and pcomp and not (acomp & pcomp):
                    continue
                ov = content_overlap(atok, ptok, actok, pctok)
                same_comp = bool(acomp & pcomp)
                if ov >= 0.5 or (same_comp and ov >= cross_thr):
                    a["excluded"] = 1
                    a["exclude_reason"] = f"기열람(동일 사건 {ov:.2f}: {ptitle[:24]})"
                    a["_dup_ref"] = ptitle
                    a["_dup_ref_company"] = pcompany
                    a["_dup_ref_date"] = pdate
                    a["_dup_ref_url"] = purl
                    a["_dup_score"] = ov
                    break

    # 2) 배치 내 중복 클러스터링
    live = [a for a in articles if not a.get("excluded")]
    for a in live:
        a["_comp"] = company_hits(a.get("title"), comp_kw)
        a["_comp_tok"] = company_token_set(a.get("title"), comp_kw, cfg)
    # 언론사 차단 소스는 대표가 되지 못하게 후순위
    live.sort(key=lambda a: (any(p in (a.get("press") or "") for p in BLOCKED_PRESS), ), )
    def _matches(a, b) -> bool:
        """두 기사가 같은 사건인가.

        회사 충돌 검사를 맨 앞에 둔다. 예전엔 맨 뒤에 있어서, 그 앞의
        title_sim(문자열 유사도)이나 body_hash(본문 완전일치)가 먼저
        True를 반환하면 회사가 달라도 그냥 통과됐다.
        실측: "AI가 서류 맡고 RM은 기업 만난다...우리은행 기업여신 AX 본격화"
        vs "모건스탠리 'AI 도입 기업, 이익률 개선 뚜렷'" — 공통 내용 토큰이
        'ai'·'기업' 둘뿐인데 content_overlap 0.5(무조건 매칭 기준)를 넘겨
        전혀 다른 회사·사건이 하나로 묶였다.
        """
        ca, cb = a.get("_comp"), b.get("_comp")
        if ca and cb and not (ca & cb):
            return False
        # 본문 완전일치는 '본문이 실제로 있을 때'만 신뢰한다.
        #   추출 실패·차단 페이지·짧은 안내문이면 서로 다른 기사도 같은 본문이
        #   되어 버린다. 실측: "한화투자증권 연금상담센터 신설"과 "우리카드
        #   더라운지 서비스"가 '본문동일, 본문지문 0'으로 묶였다.
        #   지문이 0이면 본문에서 유의미한 토큰이 안 나온 것 → 신뢰 불가.
        body_ok = (a.get("body_fingerprint") not in (None, "", "0") and
                   b.get("body_fingerprint") not in (None, "", "0") and
                   len(a.get("body") or "") >= 300 and len(b.get("body") or "") >= 300)
        if a["norm_title_hash"] == b["norm_title_hash"]:
            return True
        if body_ok and a["body_hash"] and a["body_hash"] == b["body_hash"]:
            return True
        if title_sim(a["norm_title"], b["norm_title"]) >= thr:
            return True
        if (body_ok and
                hamming(int(a["body_fingerprint"], 16),
                        int(b["body_fingerprint"], 16)) <= 6):
            return True
        overlap = content_overlap(a["_tokens"], b["_tokens"],
                                  a.get("_comp_tok", set()), b.get("_comp_tok", set()))
        # 같은 날+겹침0.35, 또는 날짜 무관+겹침0.5(강한 겹침)
        return (same_day(a, b) and overlap >= 0.35) or overlap >= 0.5

    clusters: list[list[dict]] = []
    for a in live:
        placed = False
        # 묶음기사(브리핑·게시판)는 filter 단계에서 이미 제외된다.
        #   혹시 새 형태가 새어 들어와도 클러스터의 '다리'가 되지 않도록
        #   여기서도 단독 처리한다(이중 방어).
        if _ROUNDUP_RE.search(a.get("title") or ""):
            clusters.append([a])
            continue
        for cl in clusters:
            rep = cl[0]
            # 대표와 회사가 겹치지 않으면 합류 불가.
            #   전이적 연결만 두면 A-B, B-C로 이어져 A와 C가 무관한데도
            #   한 덩어리가 된다(실측: KB증권 퇴직연금 클러스터가 신한금융
            #   교육생 모집·KB손보 중대재해까지 흡수, 229건→16클러스터).
            #   대표를 기준점으로 고정해 주제 이탈을 막는다.
            #   대표에 회사가 없는 묶음(정부 발표·업계 흐름)은 먼저 들어온 회사가 기준이다.
            #   대표만 보면 회사 없는 기사가 다리가 돼 다른 금융사의 다른 사건이 한 덩어리가 된다
            #   (2026-12-30: 금융위 실증 발표 묶음이 하나금융 39건·우리금융 30건을 삼켰고, 대표가 빠지며 함께 사라짐).
            anchor = next((m["_comp"] for m in cl if m.get("_comp")), None)
            if anchor and a.get("_comp") and not (anchor & a["_comp"]):
                continue
            #   회사 기사가 회사 없는 묶음에 들어가려면 대표와 직접 같은 사건이어야 한다(돌려 잇기 금지).
            if not rep.get("_comp") and a.get("_comp") and not _matches(a, rep):
                continue
            # 대표뿐 아니라 클러스터 내 '아무 멤버와든' 겹치면 합류(전이적 연결).
            #   대표하고만 비교하면 같은 사건이 '성료'류/'개최'류로 쪼개진다.
            #   (SKT·하나금융 해커톤이 2개 클러스터로 갈려 둘 다 노출된 버그)
            if any(_matches(a, m) for m in cl):
                cl.append(a)
                placed = True
                break
        if not placed:
            clusters.append([a])

    for cl in clusters:
        if len(cl) < 2:
            continue
        cl.sort(key=_score, reverse=True)
        rep = cl[0]
        rep["_dup_members"] = []
        for dup in cl[1:]:
            ov = token_overlap(dup["_tokens"], rep["_tokens"])
            ts = title_sim(dup["norm_title"], rep["norm_title"])
            # 어떤 근거로 묶였는지 기록 — 검수·튜닝에 필요
            why = []
            if dup["norm_title_hash"] == rep["norm_title_hash"]:
                why.append("제목동일")
            if dup.get("body_hash") and dup["body_hash"] == rep.get("body_hash"):
                why.append("본문동일")
            if ts >= thr:
                why.append(f"제목유사 {ts:.2f}")
            if ov >= 0.35:
                why.append(f"토큰겹침 {ov:.2f}")
            if dup.get("body") and rep.get("body"):
                try:
                    hd = hamming(int(dup["body_fingerprint"], 16),
                                 int(rep["body_fingerprint"], 16))
                    if hd <= 6:
                        why.append(f"본문지문 {hd}")
                except (ValueError, TypeError):
                    pass
            dup["excluded"] = 1
            dup["exclude_reason"] = "중복(%s | 대표: %s)" % (
                ", ".join(why) or "동일", rep["title"][:26])
            dup["dup_of_title"] = rep["title"]
            dup["_dup_ref"] = rep["title"]
            dup["_dup_score"] = ov
            rep["_dup_members"].append((dup["title"], dup.get("press") or "",
                                        ", ".join(why),
                                        dup.get("naver_url") or dup.get("original_url") or ""))

    return articles
