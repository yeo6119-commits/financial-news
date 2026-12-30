# =============================================================
# filter.py — 제외 판별 (v2.4)
# 변경점 (첫 실행 실측 반영):
#   1) prescreen(): 본문 추출 '전에' 제목만으로 1차 스크리닝
#      → 추출 대상 2,200건 → 200건 수준, 실행시간 30분 → 3분
#   2) 관련성 판정은 제목 + 본문 앞 800자에서만 탐색
#      → 푸터·관련기사·광고 오염으로 인한 무관 기사 통과 차단
#   3) 묶음/큐레이션 기사([여전사 풍향계] 등) 제외
# 원칙: 제외는 삭제가 아니라 표시. 사유를 반드시 남긴다.
# =============================================================
import re

# 여러 소식을 묶은 큐레이션 기사 — 단일 주체가 없어 3줄 요약 불가
BUNDLE_PATTERNS = [
    r"^\[.{0,10}(브리핑|풍향계|이모저모|24시|톡톡|NOW|픽|소식|동향|종합|단신|레이더)\]",
    r"^\[(오늘의|데일리|주간|금융|증권|보험|카드|여신)",
    r"外\s*$",
    r"\.\.\.\s*外",
    r"…\s*外",
]

# 제목에 이게 있으면 금융사 언급이 있어도 무관 (업종 무관 기사)
TITLE_NOISE = [
    # 업종 무관
    "홈쇼핑", "면세점", "게임", "교회", "목사", "안경", "복날", "여행객",
    "부동산시장", "임상", "어닝 서프라이즈", "Book Review",
    # 퀴즈·이벤트·정답 안내 (앱테크성 기사)
    "퀴즈", "정답", "앱테크", "행운적금", "감사 이벤트", "출석체크",
    "룰렛", "당첨자", "경품", "리워드 지급",
    # 스포츠 대회 후원 (삼성화재배 바둑 등)
    "바둑", "해설", "배 ", "대회", "우승", "출정식",
    # 사진·인사말 기사
    "인사말하는", "기념촬영", "포토뉴스",
]

# 제목이 이 패턴이면 제외 (정규식)
TITLE_NOISE_PATTERNS = [
    r"\d+월\s*\d+일\s*(오늘의|정답)",   # "7월 9일 오늘의 퀴즈 정답"
    r"정답\s*공개",
    r"^\[N잡",
    r"^\[.{0,6}배\s",                    # [삼성화재배 ...
]


# 네이버 스포츠 섹션 주소 — 네이버가 '스포츠 기사'로 분류해 둔 것이라 제목에 스포츠 단어가 없어도 스포츠다.
#   "이민규 토스 속공 연결하는 신영석"·"오드리박 토스로 2세트 세트포인트 따낸 IBK기업은행"이
#   회사명 '토스'로 통과했다(배구 용어 '토스'). 제목에 종목 단어가 없고 본문 추출까지 실패하면
#   sports_exclude(제목 1개·본문 2개)로는 걸러낼 수단이 없었다.
#   예) https://m.sports.naver.com/volleyball/article/109/0005639939
#   'general'(일반) 섹션은 뺀다 — 하나금융 오티즘 레이스·IBK 'AI 장착, 스포츠엔 뒷심' 같은 금융사 기사가 실린다.
NAVER_SPORTS_RE = re.compile(r"sports\.(?:news\.)?naver\.com/(?!general/)([a-z_]+)/article")


def _hit(text: str, keywords: list) -> list:
    return [k for k in keywords if k in text]


# 본문 앞부분의 '잡음' — 'AI'라는 글자가 있어도 기사 주제를 뜻하지 않는 것들.
#   이미지 설명 "(AI로 제작한 이미지)"가 본문 맨 앞에 붙은 사모펀드 딜 기사가 리드 400자 검사의
#   'AI'로 통과해 AI 기사로 분류됐다(키움PE·브레인 LS전선 EB). 사이트 위젯("AI 핵심 요약 beta")과
#   그래픽 출처("이미지=AI생성")도 같은 식으로 새는 건이 최근 286건 중 11건이었다.
#   '생성·제작'이라는 동사가 이미지·그래픽에 걸릴 때만 지운다 — "AI가 생성한 투자 리포트"처럼
#   주제를 말하는 문장은 건드리지 않는다.
_IMG = r"(?:이미지|사진|그림|일러스트|그래픽|인포그래픽|영상)"
LEAD_NOISE_RES = [
    re.compile(r"AI\s*(?:가|로|를|기술로|기술을\s*활용해)?\s*(?:생성|제작|재구성|합성)"
               r"(?:한|해|했다)?\s*" + _IMG),                    # (AI로 제작한 이미지) · AI 생성 이미지
    re.compile(r"AI\s*(?:가|로|를)?\s*생성(?:한|함)?\s*(?=[.\)\]）>])"),   # …기반으로 AI가 생성]
    re.compile(r"(?:이미지|사진|그림|일러스트|그래픽|삽화)\s*[=:]\s*(?:생성형\s*)?AI\s*(?:활용\s*)?(?:생성|제작)?"),
    re.compile(r"[ⓒ©Ⓒ]\s*AI\b"),                                 # ⓒAI (생성 이미지 출처)
    re.compile(r"AI\s*핵심\s*요약(?:\s*beta)?(?:\s*분석\s*중\.*)?"),   # 사이트 요약 위젯
    re.compile(r"AI\s*(?:가|로)\s*자동\s*생성한\s*요약(?:으로\s*정확하지\s*않을\s*수\s*있어요\.?)?"),
    re.compile(r"\S*AI(?:로\s*이\s*기사\s*(?:더\s*)?깊이\s*읽기|에게\s*(?:이어서\s*)?질문)"),   # 사이트 추천 위젯
]


def strip_lead_noise(text: str) -> str:
    """판정용 본문 앞부분에서 이미지 설명·사이트 위젯 문구를 지운다(요약용 본문은 그대로 둔다)."""
    for rx in LEAD_NOISE_RES:
        text = rx.sub(" ", text)
    return text


def _dedup_companies(hits: list) -> list:
    """부분문자열 관계인 회사명을 하나로 취급.
    예: ['KB금융', 'KB국민은행'] 중 짧은 쪽이 긴 쪽에 포함되면 1개로 셈."""
    out = []
    for h in sorted(hits, key=len, reverse=True):
        if not any(h in o for o in out):
            out.append(h)
    return out


def company_keywords(cfg: dict) -> list:
    """config의 모든 회사·브랜드명 (제목 매칭용)"""
    out = []
    for g in cfg["tier1"].values():
        for companies in g.get("companies", {}).values():
            out += companies
        out += g.get("brands_standalone", [])
        out += g.get("group_keywords", [])
    for g in cfg["tier2"].values():
        for companies in g.get("subgroups", {}).values():
            out += companies
        out += g.get("brands_standalone", [])
    for names in cfg["overseas"]["subgroups"].values():
        out += names
    # 헤드라인 축약형(카뱅·DB손보 등) — 판정 전용. 검색어 생성에는 쓰이지 않는다.
    out += cfg.get("company_aliases", [])
    return list(dict.fromkeys(out))


# 제목에 나타나는 디지털·금융서비스 신호 (검색어가 아닌 판정 전용)
EXTRA_RELEVANCE = [
    # 디지털 자산·인프라 — 그 자체로 디지털/핀테크 사안임이 명확한 것만
    "스테이블코인", "블록체인", "디지털자산", "가상자산", "토큰", "정산", "실증",
    "PoC", "기술검증", "오픈뱅킹",
    # 시스템·조직 — "디지털"/"AI"와 결합해야 의미 있는 일반어는 제외
    #   (제외됨: 시스템·데이터·구축·고도화·제휴·협약·MOU·선정·전산
    #    → 대출상품·MOU·기탁 등 일반 기사에도 흔해 오탐의 주 원인이었음)
    "거버넌스", "클라우드",
    "이상거래", "신용평가모형", "자동화", "무인점포", "비대면",
    # 채널·UX — 디지털 채널임이 제목만으로 분명한 것
    "뱅킹앱", "MTS", "HTS", "간편인증", "메타버스", "슈퍼앱",
    # 디지털 전환·보안 인프라 (2026 실사용 용어 보강)
    #   실측 누락: 하나금융 'AX 워크숍', 농협손보 '양자내성암호/PQC',
    #             KB국민은행 '해외송금 블록체인' 등이 근거 없음으로 걸렸다.
    "디지털전환", "디지털 전환", "DX", "클라우드 전환", "마이크로서비스",
    "제로트러스트", "양자내성암호", "PQC", "동형암호", "생체인증",
    "해외송금", "간편송금", "임베디드 금융", "API 연동", "오픈API",
    "디지털 채널", "비대면 채널", "챗봇", "보이스봇", "RPA",
]

# 애널리스트 리포트/투자의견 — 회사명이 있어도 무조건 제외 (디지털·AI 이니셔티브 아님)
# 외국계 IB·기관의 시황·전망 코멘트 — 종목 리포트와 같은 성격
#   "모건스탠리 '연준보다 AI 지출이 문제'", "스탠다드차타드가 전망한 암호화폐 4종"
FORECAST_HOUSES = ["모건스탠리", "골드만삭스", "JP모건", "뱅크오브아메리카", "BofA",
                   "씨티", "웰스파고", "스탠다드차타드", "SC", "노무라", "UBS",
                   "도이체방크", "바클레이스", "HSBC", "번스타인", "웨드부시"]
FORECAST_WORDS = ["전망", "예상", "예측", "경고", "제시", "지목", "꼽았", "분석",
                  "진단", "평가절하", "목표", "추천", "수익 안겨", "문제", "우려",
                  "리스크", "주목", "선호", "매력", "부담", "기회", "위험"]

STOCK_REPORT_PATTERNS = [
    # 애널리스트 리포트·투자의견
    "목표가", "목표주가", "컨센서스", "투자의견", "매수의견", "매도의견",
    "실적 전망", "실적전망", "주가 조정", "저평가", "고평가", "적정주가",
    "애널리포트", "주목할 종목", "특징주", "종목진단", "이 주의 종목",
    # 시황·주가
    "주가", "은행주", "금융주", "증권주", "증시", "상한가", "하한가",
    "신고가", "52주", "시총", "코스피", "코스닥", "지분 확대", "외인 지분",
    "액면분할", "공매도", "배당수익률",
    # 투자 정보·시장 전망 (디지털·AI 이니셔티브가 아니라 투자 콘텐츠)
    "투자 노하우", "투자노하우", "고점", "저점", "레버리지", "조정 국면",
    "약세장", "강세장", "포트폴리오 전략", "자산배분 전략",
]

# 투자·증시 코너 태그 — [투자 노하우], [머니 톡] 등
INVEST_TAG_RE = re.compile(r"^\s*\[(투자|머니|재테크|증시|마켓|스탁|stock|주식)", re.I)
# 크립토·코인 시황 코너 — [크립토브리핑] 등
CRYPTO_COLUMN_RE = re.compile(
    r"\[(크립토|코인|블록체인|가상자산|디지털자산)\s*(브리핑|브리프|리포트|나우|투데이|위클리|칼럼)", re.I)
# 규제·수상·시황 — 회사명 일부('KB금융그룹')와 겹치므로 구절로 정확히 매칭.
#   관련성(AI·디지털)이 없을 때만 적용해 정상 기사 오차단 방지.
#   ※ '금융그룹 시대'는 제외하지 않는다 (사용자 요청: 해당 기사는 노출).
HARD_EXCLUDE_RE = re.compile(
    # 규제·지정·내부통제 (제도 이슈, 개별사 디지털 사안 아님)
    r"금융그룹\s*지정|빅테크\s*.{0,4}지정|내부통제\s*관건|지주.{0,4}지정|"
    r"동일인\s*지정|규제\s*대상\s*지정|"
    # 수상·순위. '연속'과 '선정' 사이에 순위 표현이 끼는 형태까지 잡는다.
    #   예: "서비스품질지수(KSQI) 11년 연속 1위 은행 선정" → 기존 패턴은 통과했음
    r"\d+년?\s*연속.{0,10}(선정|수상|1위|최우수|대상)|서비스품질지수|\bKSQI\b|"
    r"수탁기관|어워드|시상식|관심도\s*\d*위|"
    r"소비자\s*관심도|최우수\s*(은행|기관|기업)|베스트\s*(뱅크|은행)|"
    r"거래대금|거래량\s*감소|시장\s*침체|'?한겨울'?|"                                 # 시황
    # 실적 발표 — 디지털·AI 사안이 아니고, 회사가 달라도 제목이 비슷해
    # 중복 판정을 오염시킨다("삼성카드 상반기 순익" ↔ "기업은행 상반기 순익").
    #   ※ 기존 목록엔 '순이익'만 있어 헤드라인 축약형 '순익'이 새고 있었다.
    r"(상반기|하반기|[1-4]분기|연간|누적|반기)\s*순익|순익\s*[\d,]+\s*억|"
    r"순익\s*[\d,.]+%|전년\s*(比|대비)\s*[\d.]+\s*%|"
    r"영업이익\s*[\d,]+\s*억|당기순이익\s*[\d,]+\s*억|"
    r"세미나|설명회|포럼\s*개최|회고전|전시회|미술관|갤러리")                          # 세미나·전시

# 증권사가 '다른 종목'을 평가하는 리포트 형식
#   KB증권·신한투자증권·하나증권 등은 수집 대상 자체라 이름만으로는 자를 수 없다.
#   구분 신호는 '역할' — 증권사가 발화자이고 주체는 남의 종목인가.
_BROKER = r'(?:[가-힣A-Za-z]*(?:증권|금융투자|자산운용))'
_QUOTE = r'["\u201c\u201d\u2018\u2019\']'
# 종목 리포트 특유 어휘 (자사 디지털 사업 기사에는 거의 안 쓰인다)
_RPT_WORDS = (r'(?:수혜주|수혜 종목|목표주가|목표가|커버리지|투자의견|밸류에이션|'
              r'눈높이|추정치|실적 랠리|어닝서프라이즈|비중확대|매수 추천|'
              r'성장 기대|실적 전망)')

# (1) 증권사명 뒤에 인용 — 하나증권 "삼미금속, AI 데이터센터…"
STOCK_REPORT_RE = re.compile(_BROKER + r'\s*[,]?\s*' + _QUOTE)
# (2) 인용문이 먼저 오고 증권사명이 뒤 — 어순이 반대인 형태.
#     예: "플랜티넷, …성장 기대" - 교보증권  /  "60만전자 현실화되나" KB증권, 삼성전자…
STOCK_REPORT_LEAD_RE = re.compile(
    r'^\s*' + _QUOTE + r'.{3,60}?' + _QUOTE + r'\s*[-\u2013\u2014]?\s*' + _BROKER)
# (3) 증권사명 + 리포트 어휘 (인용부호가 없는 형태)
#     예: KB증권, 삼성전자 목표주가 상향
STOCK_REPORT_WORD_RE = re.compile(
    _BROKER + r'.{0,30}' + _RPT_WORDS + r'|' + _RPT_WORDS + r'.{0,30}' + _BROKER)


# (4) 제목 끝에 '-증권사' 꼬리 — 애널리스트 노트 형식.
#     예: "SKT, AI 악재 선반영…배당 확대 기대-하나증권" / "LG전자, 냉각사업 가치 재평가 기대-iM증권"
#     (한자 약칭 '-하나證'을 한글로 바꿔 판정하게 되면서 이 형식이 통과하기 시작해 추가)
#     '증권'을 떼고 줄여 쓴 꼬리('-IBK'·'-NH'·'-하나')도 같은 형식이다. 제목 '끝'일 때만 본다.
_BROKER_SHORT = (r'(?:NH|IBK|KB|SK|DB|LS|iM|BNK|DS|키움|하나|신한|삼성|대신|메리츠|미래에셋|한투|한국|'
                 r'유진|흥국|교보|유안타|현대차|한화|다올|상상인|신영|부국|토스증)')
STOCK_REPORT_TAIL_RE = re.compile(
    r'.{6,}[-\u2013\u2014]\s*(?:' + _BROKER + r'|' + _BROKER_SHORT + r')\s*$')

# (5) 제목 끝에 <증권사> 꼬리 — 예: "미래대응기금, 연 30조원 신규 크레딧 수요 기대"<신한투자證>
STOCK_REPORT_ANGLE_RE = re.compile(r'[<〈]\s*' + _BROKER + r'\s*[>〉]\s*$')


def is_broker_report(title: str) -> bool:
    """증권사가 타 종목을 평가하는 리포트 기사인가."""
    return bool(STOCK_REPORT_RE.search(title)
                or STOCK_REPORT_LEAD_RE.search(title)
                or STOCK_REPORT_WORD_RE.search(title)
                or STOCK_REPORT_TAIL_RE.search(title)
                or STOCK_REPORT_ANGLE_RE.search(title))

# 인사·부고·동정 — 디지털·AI 사안 아님
#   '인사'는 '인사이트', '인사말'에도 들어가므로 대괄호 태그/명시 표현만 매칭
PERSONNEL_RE = re.compile(
    # 괄호 안에 빈칸을 넣은 꼬리표('[인사 ]', '[ 인사 ]')도 있다
    r"^\s*[\[【]\s*(인사|부고|동정|화촉|승진)\s*[\]】]|[\[【]\s*인사\s*[\]】]|임원\s?인사|정기\s?인사|인사\s?발령|"
    r"승진\s?인사|^\[신임\]|부고\s?:|"
    # 자연어 인사 (관련성보다 먼저 걸러 'AI 석학 수혈' 같은 인사 기사 제외)
    r"사외이사|사내이사|석학['\s]*수혈|이사회['\s]*.{0,8}(수혈|영입|합류|선임)|"
    r"신임\s*(대표|행장|사장|회장|부사장)|대표\s*내정|CEO\s*내정")

# 여러 회사를 나열한 종합 기사 — 태그 + 구분자 3개 이상
#   예: [주목! e금융] 하나·신한은행·케이뱅크·KB국민·IBK기업...
#       [여의도단신] 키움증권·미래에셋자산운용·한국투자신탁운용·KB자산운용
#   태그 이름은 매체마다 계속 새로 생기므로 이름 열거 대신 구조로 판정
TAG_RE = re.compile(r"^\s*[\[\【]")
SEP_RE = re.compile(r"[·ㆍ／/]")

# 묶음(브리핑·단신) 기사 — 여러 회사 소식을 한 편에 모은 글.
#   구분자 3개 조건만으론 "[은행가] 하나카드 'A'·KB국민은행 'B'"처럼
#   2개짜리가 빠져나간다. 태그 이름과 꼬리표(外/등)로도 판정한다.
#   실측: 이런 기사가 클러스터의 '다리'가 되어 무관한 기사 20여 건을
#   한 덩어리로 끌어모았다(하나은행 시니어라운지 + 삼성전자 카드출시 …).
ROUNDUP_TAG_RE = re.compile(
    r"^\s*[\[\【][^\]\】]*("
    r"브리핑|브리프|게시판|단신|소식|종합|모아보기|한눈에|이모저모|"
    r"위클리|데일리|투데이|은행가|증권가|보험가|카드가|금융가|"
    r"주목!|\d+시"
    r")[^\]\】]*[\]\】]")
# 제목 끝의 '外/등' — 여러 건을 묶었다는 신호
ROUNDUP_TAIL_RE = re.compile(r"(外|等)\s*$|\s(外|等)(?=[\s\"'’”]|$)")


def is_roundup(title: str) -> bool:
    """여러 회사·건을 한데 묶은 브리핑성 기사인가."""
    t = title or ""
    if ROUNDUP_TAG_RE.search(t):
        return True
    if ROUNDUP_TAIL_RE.search(t):
        return True
    # 태그로 시작하면서 구분자가 2개 이상이면 나열형으로 본다
    if TAG_RE.match(t) and len(SEP_RE.findall(t)) >= 2:
        return True
    return False


# 본문 판정 전용 — 제목에 단서가 없을 때 '이 기사가 디지털·AI 사안인가'를 가름.
# 관련성 목록 전체(앱 이름·브랜드 포함)를 쓰면 CSR 기사에 "하나원큐로 신청" 한 줄만
# 스쳐도 통과되므로, 주제어급 키워드만 사용한다.
# 제목에 디지털·AI 단서가 없고 아래 주제에 해당하면 본문을 읽지 않고 제외.
# (본문 추출은 건당 1~6초가 들므로, 확인해봐야 소용없는 건 미리 걸러 시간을 아낀다)
NON_DIGITAL_TOPICS = [
    # 사회공헌·봉사
    "나눔", "봉사", "기탁", "후원", "성금", "헌혈", "김장", "연탄", "장학",
    "사회공헌", "기부", "삼계탕", "취약계층", "결연", "위문", "온기", "사랑의",
    "무더위", "한파", "명절", "다문화", "복지관", "요양원", "보육원",
    # 금리·상품
    "금리", "예금", "적금", "특판", "청약", "환율 우대", "수수료 면제",
    "대출 상품", "보험료", "연금 상품",
    # 실적·재무
    "순이익", "영업이익", "당기순", "실적 발표", "분기 실적", "결산",
    "배당", "자사주", "유상증자", "회사채",
    # 프로모션·이벤트 — 채널이 앱이어도 마케팅이지 디지털 사안이 아님
    #   (제목에 디지털 키워드가 있으면 앞 단계에서 이미 통과하므로 여기 걸리지 않음)
    "이벤트", "캐시백", "지원금", "경품", "사은품", "추첨", "응모", "쿠폰",
    "혜택 제공", "무료 제공", "할인",
    # 사고·분쟁·조직 이슈 — 회사 뉴스지만 디지털 사안이 아님
    "금융사고", "횡령", "배임", "노조", "파업", "합병론", "인수합병", "매각설",
    "소송", "손해배상", "국정감사", "국감",
    # 행사·조직
    "개점", "지점 신설", "점포 이전", "채용", "공모전", "위촉", "임명",
    "간담회", "협의회", "총회", "창립", "시무식", "종무식", "체육대회",
    "골프대회", "마라톤", "음악회", "전시회", "후원 협약",
    # 정책금융 — 업종 나열의 '디지털데이터' 한 단어로 본문 확인을 통과하던 것(2026-12-25 인천시·수은)
    "전략산업",
]

BODY_CORE = [
    "AI", "인공지능", "생성형", "LLM", "머신러닝", "딥러닝", "챗봇", "GPT",
    "에이전트", "디지털", "DT", "DX", "플랫폼", "빅데이터", "데이터 분석",
    "클라우드", "블록체인", "스테이블코인", "가상자산", "디지털자산", "토큰화",
    "핀테크", "오픈뱅킹", "API", "자동화", "무인", "비대면", "온라인", "모바일앱",
    # 결제·채널 인프라 — 디지털 맥락이 분명한 것만.
    #   '결제'·'송금'·'계좌개설' 단독은 일반 은행 업무에도 쓰여 오탐을 부른다.
    #   ("계좌 여세요 이벤트"가 '계좌개설'로 통과한 사고)
    "QR결제", "QR 결제", "간편결제", "간편송금", "페이먼트", "선불충전",
    "결제 단말기", "POS", "NFC", "태그 결제", "결제 플랫폼", "결제 시스템",
    # 계좌·거래 인프라 — 고유 개념만
    "통합계좌", "옴니버스", "비대면 계좌", "온라인 계좌", "계좌 연동",
    "시스템 구축", "고도화", "전산", "IT", "테크", "알고리즘", "로보어드바이저",
    "메타버스", "슈퍼앱", "MTS", "간편결제", "간편송금", "이상거래탐지", "FDS",
]


def body_core_keywords(cfg: dict) -> list:
    return list(dict.fromkeys(BODY_CORE + cfg["classification"]["ai_keywords"]))


# 우리 대상이 아닌 회사 — 회사명에 부분 매칭되지만 금융사가 아님.
#   '토스'가 "앱토스랩스"에, 다른 키워드가 크립토 업체에 오매칭되는 것 차단.
NOT_OUR_COMPANY = ["앱토스", "앱토스랩스", "리플", "서클", "테더", "체이널리시스",
                   "코인베이스", "바이낸스", "크라켄", "점프트레이딩"]

# 핀테크사라도 이 주제는 디지털 사안이 아님 (M&A·실적·채용)
# 관련성 키워드('디지털'·'확대' 등)보다 먼저 걸러야 하는 강한 제외 주제.
#   제목에 '디지털'·'AI'가 있어도 이 맥락이면 디지털 사안이 아니다.
HARD_EXCLUDE = [
    # 채용
    "채용", "인턴 모집", "채용연계", "경력직", "신입 모집", "공채",
    "인재 확보", "인재 모집", "채용 설명회", "수시 모집",
    # 프로모션·제휴 혜택
    "할인", "캐시백", "적립 이벤트", "사전예약", "휴가철", "여행 할인",
    "제휴 혜택", "혜택 확대", "경품", "사은품", "무이자 할부", "맞춤 혜택",
    "캠페인", "이벤트 실시", "이벤트 진행", "특판", "포인트 제공", "쏜다",
    "정조준", "증정", "주식 증정", "상당 지급",   # 마케팅 특화어
    # 교육·예방 행사 (금융교육·예방교육은 CSR성 행사)
    "예방교육", "예방 교육", "금융교육", "금융 교육", "학교 예방",
    # 금융상품 (자산운용·수신·투자 상품)
    "펀드", "신탁", "RP 출시", "특판 RP", "ELS", "DLS", "ELB", "발행어음",
    "랩 서비스", "랩어카운트", "연금 상담", "상담하세요",
    # 카드·상품 라인업
    "카드 라인업", "라인업", "카드 출시", "신상품 출시",
    # 오프라인 점포·센터·거점
    "프라이빗 뱅킹", "PB센터", "PB 센터", "센터 개설", "센터 오픈", "지점 개설",
    "지점 신설", "점포", "영업점 개설", "거점 확대", "지점 확대",
    # 교육·행사 프로그램
    "프로그램 개설", "기 개설", "아카데미", "교육 프로그램", "연수 프로그램",
    "인사이트 프로그램", "글로벌 인사이트",
    # 순위·평판 (HARD_EXCLUDE_RE 보강)
    "브랜드평판", "브랜드 평판", "평판 1위",
]

# 보이스피싱 '미담' — FDS·이상거래탐지 같은 디지털 대응이 아니라
#   창구 직원이 눈치채고 막은 미담. 제목에 '보이스피싱'이 있어도 제외.
PHISHING_ANECDOTE = re.compile(
    r"(막은|막아|차단|지켜|지킨|예방)\s*(공로|미담)?|감사장|표창|의인|"
    r"직원.{0,8}(막|지키|눈치)|계장|출동|수상")

FINTECH_EXCLUDE = ["인수", "매각", "합병", "품은", "지분 취득", "대환대출",
                   "돌파", "순이익", "영업이익", "실적", "분기", "최대 실적",
                   "채용", "인재 찾", "사람 찾", "경력직", "공채"]


def fintech_companies(cfg: dict) -> set:
    """인터넷은행·핀테크사 — 사업 자체가 디지털이므로 본문 확인을 면제한다.

    은행의 삼계탕 나눔 기사는 디지털이 아니지만,
    네이버파이낸셜의 금감원 제재 기사는 그 자체로 핀테크 뉴스다.
    회사 성격에 따라 판정 기준이 달라야 한다.
    """
    out = set()
    g = cfg["tier1"].get("인터넷은행핀테크", {})
    for names in g.get("companies", {}).values():
        out.update(names)
    out.update(g.get("brands_standalone", []))
    return out


def relevance_keywords(cfg: dict) -> list:
    """관련성 키워드 = 검색어 + 로컬 + AI + 보안 + 추가어 + 앱/서비스 브랜드명

    앱·서비스 브랜드명(SOL LINK, 하나원큐, KB Pay...)이 제목에 있으면
    그 자체로 디지털 서비스 기사이므로 관련성 키워드로 취급한다.
    classifier의 BRAND_TO_COMPANY를 재사용해 매핑을 한 곳에서 관리."""
    from classifier import BRAND_TO_COMPANY
    return list(dict.fromkeys(
        cfg["search_service_keywords"]
        + cfg["local_relevance_keywords"]
        + cfg["classification"]["ai_keywords"]
        + cfg["filters"]["security_override"]
        + EXTRA_RELEVANCE
        + list(BRAND_TO_COMPANY.keys())))


# ----------------------------------------------------------
# 1차 스크리닝 — 본문 추출 '전' 호출 (제목만 사용)
# ----------------------------------------------------------
def _policy_screen(article: dict, cfg: dict) -> dict:
    """정책·규제 기사 전용 판정 — 회사명 불필요, 디지털·AI 맥락만 확인.

    금융당국의 제도·규제 기사는 회사명이 없어 일반 필터를 못 통과한다.
    대신 '정책 키워드 + 디지털 맥락'이 함께 있는지로 판정한다.
    """
    title = article.get("title", "")
    ps = cfg["policy_section"]

    # 종합기사·시황 코너는 정책 섹션에서도 배제
    if is_roundup(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(묶음기사)"
        return article
    if TAG_RE.match(title) and len(SEP_RE.findall(title)) >= 3:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(종합기사)"
        return article
    if CRYPTO_COLUMN_RE.search(title) or INVEST_TAG_RE.match(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(시황 코너)"
        return article

    # 디지털·AI 맥락이 제목에 있으면 통과, 없으면 즉시 제외.
    #   정책 기사는 물량이 많아 '본문 확인'을 열면 extractor가 폭증한다.
    #   검색어 자체가 정책 키워드이므로, 제목에 맥락이 없으면 대개 무관 기사.
    if _hit(title, ps["digital_context"]):
        article["excluded"] = 0
        article["exclude_reason"] = None
        article["_needs_body_check"] = False
        return article
    article["excluded"] = 1
    article["exclude_reason"] = "무관(정책이나 제목에 디지털 맥락 없음)"
    return article


_HANJA_RE = re.compile(r"[銀證]")


def normalize_title(title: str, cfg: dict = None) -> str:
    """한자 약칭(우리銀·KB證)을 한글(우리은행·KB증권)로 — 판정 전용(표시 제목은 그대로).
    config hanja_aliases에 적은 것(NH證→NH투자증권)을 먼저, 나머지는 銀→은행·證→증권."""
    if not title or not _HANJA_RE.search(title):
        return title
    aliases = (cfg or {}).get("hanja_aliases") or {}
    for k in sorted(aliases, key=len, reverse=True):
        title = title.replace(k, aliases[k])
    return title.replace("銀", "은행").replace("證", "증권")


# 시상 기사 — 사용자 결정(2026-12-24 "시상 내용은 다 제외해"). 언론사·정부·협회·사내 시상을 가리지 않는다.
#   제목(prescreen)과 요약 첫 줄(요약 뒤)에서 본다. 본문 전체를 보면 '2023년 ○○상을 받은 바 있다' 같은
#   곁가지 언급까지 잘린다. '대상'·'수상'·'최우수'는 흔한 말이라 상 이름 꼴일 때만 잡는다.
AWARD_TITLE_RE = re.compile(
    # 시상 시리즈 꼬리표
    r"\[[^\]]*(?:대상(?!으로|자|\s?(?:고객|확대))|어워드|어워즈|(?i:awards?)|수상|시상|올해의\s?(?:CIO|CAIO|CISO|CEO|FX|PB|애널))[^\]]*\]|"
    r"['’\"”]\s대상(?=[…·,]|$)|"                                        # "'해킹방어' 대상…"
    # '수상' — 순매수상위·우수상품처럼 다른 말에 섞인 것, '수상한 거래'·'수상태양광'은 제외
    r"(?:(?<![가-힣])|(?<=상))수상(?!한|쩍|해\s|\s?(?:거래|징후|송금|계좌|접속|움직임)|\s?태양광|레저|교통|안전|스키|택시|구조|위|대|담|황)|"
    r"(?:리더|특별|공로|혁신|서비스|기술|우수|대|장관|총리|원장)상['’\"”]?\s?수상|"   # '리더상 수상한'
    # '시상' — 출시상품·증시상승 제외
    r"시상식|(?<![가-힣])시상(?!하|품|황|세|승|장|점|태)|"
    r"어워드|어워즈|(?i:(?<![A-Za-z])awards?(?![A-Za-z]))|\d관왕|표창|"
    r"국가품질\S{0,3}상|(?:대통령|총리|장관)\s?표(?=\.\.|…|$)|"              # 제목이 잘린 '…대통령 표..'
    r"(?:장관|총리|대통령|위원장|원장)상(?!대|담|황|품|세|승)|우수상(?!품|담|권|황|위)|(?:리더|공로)상(?![가-힣])|"
    # '최우수'는 상·선정·등급일 때만 — '최우수 설계사 화법을 학습한 AI'는 시상 기사가 아니다
    r"최우수(?:상(?!담|품|권)|['’]?\s?(?:기관|그룹|손보사|지자체|로펌|등급|\d+[곳개팀])|[^,…]{0,10}?선정|['’\"”]?(?=$|[…·∙]))|"
    r"적극행정\s?['‘]?최우수|"
    # '대상' — '고객 대상'·'투자 대상'이 아니라 상 이름일 때만
    r"대상\s?(?:을\s?)?(?:수상|영예|차지|시상|쾌거)|대상['’\"”]?(?:에서|서)?\s?['‘]?(?:금상|은상|동상)|"
    r"(?:특별|최고|종합)\s?대상(?!으로|자|\s?(?:고객|확대|기업|선정))|"
    r"(?:핀테크|브랜드|광고|경영|기업혁신|상공|기부|SW상품|만족|봉사)대상(?!으로|자|\s?확대)|(?:광고|브랜드)\s대상\s?받|상생기업대상|"
    r"[가-힣A-Za-z](?<!고객)대상(?=['\"’”\]]|\s?(?:금상|은상|동상|최우수|우수|특별|종합|받))|"
    r"(?:최우수|베스트)\s?(?:디지털\s?)?(?:은행|뱅크|증권사|보험사|카드사|기관)(?!\s?(?:직원|들))|"
    # 매체명이 붙은 상 이름('뉴스핌 스마트혁신금융대상', '헤럴드 일자리 대상')
    r"(?:매경|매일경제|한경|한국경제|아주경제|아시아경제|서경|서울경제|머니투데이|이데일리|헤럴드(?:경제)?|파이낸셜뉴스|"
    r"전자신문|디지털타임스|조선일보|중앙일보|동아일보|서울신문|국민일보|더벨|더에셋|뉴스핌)"
    r"[^,…\"'“”‘’\[\]]{0,12}?대상(?!으로|을|은|에|이 |의|자)")
AWARD_SUMMARY_RE = re.compile(
    r"(?<![가-힣])수상(?!한|쩍|\s?(?:거래|징후|송금|계좌|접속)|태양광)|(?<=상)수상|시상식|"
    r"(?<![가-힣])시상(?![하품황세승장점태])|상(?:을)?\s받")
# 해외(영문) 제목. '$400,000 awards'(지원금)·'awards contract'(발주)는 시상이 아니다.
AWARD_EN_RE = re.compile(
    r"(?<![A-Za-z])(?:awards?(?![A-Za-z])(?!\s+(?:\$|\d|contract|deal|tender|grant))|accolades?(?![A-Za-z])|"
    r"awarded\s+(?:the\s+)?best|hono(?:u)?red\s+(?:at|with|as)|"
    r"(?:named|voted|recogni[sz]ed as)\s+(?:the\s+)?(?:(?:world|asia|india|singapore)\S{0,2}\s+)?best(?![A-Za-z]))", re.I)


def award_title(title: str, cfg: dict) -> bool:
    """제목으로 보아 시상(수상·시상식·상 이름)을 다룬 기사인가."""
    if not (cfg.get("filters") or {}).get("award_exclude"):
        return False
    t = title or ""
    if re.search(r"개최|모집", t):        # 공모전·챌린지 '참가 안내'는 시상 기사가 아니다 — '…실적으로 시상'
        t = re.sub(r"(?<![가-힣])시상(?!식)", "", t)
    return bool(AWARD_TITLE_RE.search(t))


def award_summary(summary: str, cfg: dict) -> bool:
    """요약 첫 줄(기사의 핵심)이 수상·시상인가. 괄호에 덧붙인 '(경진대회 최우수상)' 같은 언급은 뺀다."""
    if not (cfg.get("filters") or {}).get("award_exclude"):
        return False
    line = next((l for l in (summary or "").split("\n") if l.strip()), "")
    for _ in range(2):                    # 겹괄호까지
        line = re.sub(r"\([^()]*\)", " ", line)
    return bool(AWARD_SUMMARY_RE.search(line))


# 봉사·기부가 본론인 기사 — 핀테크사는 본문 확인을 건너뛰어 제목 단계에서 안 걸린다(2026-12-25 유기견 봉사).
#   '성금'은 '삼성금융'·'합성금리'에, '기부'는 '고향사랑기부'(앱 서비스)에 글자가 겹친다.
CSR_SUMMARY_RE = re.compile(
    r"봉사\s?(?:활동|단)|기탁|(?<!고향사랑)(?<!고향사랑 )기부(?!제|채납)|(?<![가-힣])성금|(?<![가-힣])후원|"
    r"헌혈|연탄|김장\s?(?:나눔|담그|봉사)|장학(?:금|생)|나눔\s?(?:활동|행사|캠페인)|사회공헌\s?(?:활동|캠페인)")
CSR_DIGITAL_EXTRA = ["앱", "데이터", "핀테크", "키오스크", "뱅킹", "QR", "메타버스"]


def csr_summary(title: str, summary: str, cfg: dict) -> bool:
    """요약 첫 줄이 봉사·기부이고 제목·요약 어디에도 디지털·AI 말이 없는가. 하나라도 있으면 남긴다."""
    if not (cfg.get("filters") or {}).get("csr_exclude"):
        return False
    line = next((l for l in (summary or "").split("\n") if l.strip()), "")
    for _ in range(2):                    # 괄호 속 협력처 이름('(w/…봉사단)')은 본론이 아니다
        line = re.sub(r"\([^()]*\)", " ", line)
    if not CSR_SUMMARY_RE.search(line):
        return False
    return not _hit("%s %s" % (title, summary), body_core_keywords(cfg) + CSR_DIGITAL_EXTRA)


# 감독기관·금융 유관기관이 직접 AI를 개발·도입하는 기사 — 제도·감독 기사와 달리 보여 준다(사용자 결정 2026-12-25).
#   기관명이 제목의 주어(맨 앞)일 때만. '한은'은 '신한은행'에, '금융위'는 '금융위기'에 겹치므로 뒤 글자까지 본다.
_AGENCY = (r"(?:금융감독원|금감원|금융위원회|금융위|한국은행|한은|금융보안원|금보원|금융결제원|금결원|"
           r"한국신용정보원|신용정보원|신정원|예금보험공사|예보|서민금융진흥원|서금원|보험개발원|"
           r"한국거래소|예탁결제원|예탁원)")
AGENCY_HEAD_RE = re.compile(r"^\s*(?:[\[【][^\]】]*[\]】]\s*)*(" + _AGENCY + r")(?=[\s,，·…'\"“‘])")
AGENCY_AI_RE = re.compile(r"AI(?![A-Z])|인공지능|생성형|에이전트|챗봇")
AGENCY_ACT_RE = re.compile(r"개발(?!사|자|도구|비)|도입|구축|투입|가동|탑재|오픈(?!AI|뱅킹|API|소스)")
AGENCY_NOT_RE = re.compile(
    r"가이드|지침|규제|제재|점검|주문|당부|경고|위험|위협|해야|의무|기준|원칙|방안|교육|과정|공모|경진|"
    r"(?:개발|도입|구축)\s?지원|"
    r"(?:금융권|금융사|금융회사|은행권|은행들|보험사|증권사|카드사|업계)(?:의)?\s?(?:생성형\s?)?(?:AI|인공지능)")


def agency_ai(title: str, cfg: dict) -> list:
    """감독·유관기관이 자기 AI를 만드는 제목이면 [기관, AI어]를, 아니면 []를 돌려준다."""
    ts = cfg.get("topic_section") or {}
    if not (ts.get("enabled") and ts.get("agency_ai")):
        return []
    m = AGENCY_HEAD_RE.match(title or "")
    if not m:
        return []
    rest = title[m.end():]
    ai = AGENCY_AI_RE.search(rest)
    if not ai or not AGENCY_ACT_RE.search(rest) or AGENCY_NOT_RE.search(rest):
        return []
    return [m.group(1), ai.group()]


# 정부·공공기관의 AI·디지털 법·가이드라인·보고서 — 금융사 이름이 없어도 업계 동향으로 보여 준다
#   (사용자 요청 2026-12-28: AI 기본법, 금융위·과기정통부 AI 가이드라인, NIA 자료 같은 것).
#   ① 제목에 AI 기본법  ② 제목에 정부기관 + AI·디지털, 그리고 제목이나 본문 리드에 '문서를 냈다'는 말.
#   ②를 기관+AI만으로 통과시키면 행사·인재양성·논의 소식이 문서 기사보다 두 배 넘게 딸려 온다
#   (일주일 실측: 기관+AI 147건 중 문서 발간 45건).
GOV_RE = re.compile(
    r"정부(?!\s?(?:간|급))|당국|개보위|개인정보(?:보호)?위|과기(?:정통)?부|과학기술정보통신부|"
    r"(?<![가-힣])금융위(?!기)|금감원|금융감독원|(?<![가-힣])한은|한국은행|행안부|행정안전부|산업부|중기부|공정위|"
    r"방통위|방미통위|국정원|(?<![A-Za-z])(?:KISA|NIA)(?![A-Za-z])|인터넷진흥원|지능정보(?:사회)?(?:진흥)?원|"
    r"금융보안원|금보원|국가\s?(?:AI|인공지능)\s?전략위|고용부|노동부|교육부|문체부|복지부|식약처|지식재산처|"
    r"국세청|관세청|재정경제부|기획예산처|국가데이터처|권익위|인권위")
GOV_FOREIGN_RE = re.compile(
    r"(?:美|中|日|英|獨|佛|印|EU|유럽|미국|중국|일본|영국|독일|프랑스|인도|대만|싱가포르|베트남|홍콩)\s?(?:연방\s?)?(?:금융\s?)?(?:감독\s?)?(?:정부|당국)|"
    r"^\s*(?:[\[【][^\]】]*[\]】]\s*)*(?:美|中|日|英|EU)[\s,，]|지방\s?정부|[시도주]\s정부")
GOV_AI_RE = re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])|인공지능|생성형|에이전트|에이전틱|디지털|데이터|알고리즘|챗봇|(?<![A-Za-z])LLM")
AI_LAW_RE = re.compile(r"(?:AI|인공지능)\s?기본법")
# 행사·인사·의견 글은 문서·법 기사가 아니다
GOV_SKIP_RE = re.compile(
    r"간담회|공청회|토론회|설명회|세미나|포럼|컨퍼런스|콘퍼런스|개최|공모|모집|시상|수상|표창|위촉|채용|맞손|업무\s?협약|MOU|"
    r"기고|칼럼|기자수첩|사설|시론|논단|프리즘|인터뷰|10대|10선|올해의|출시")
_GOV_DOC = (r"(?:가이드\s?라인|가이드(?![가-힣])|가이드북|안내서|해설서|지침|매뉴얼|길잡이|사례집|백서|보고서|입문서|"
            r"모범\s?(?:규준|사례)|실태\s?조사|윤리\s?원칙|(?:처리|판단|평가|보안|활용)\s?기준)")
GOV_DOC_RE = re.compile(
    _GOV_DOC + r"[^.。]{0,25}?(?:발간|발표|공개|마련|제정|개정|배포|공표|내놨|내놓|나왔|나온|펴냈|결과)(?!해야|돼야|되어야)|"
    r"(?:원칙|기준)[^.。,]{0,8}(?:제정|마련)(?!해야|돼야|되어야)|발간|펴냈")


# 금융당국·금융유관기관의 AI·디지털 발표는 문서가 아니어도 보여 준다 — '금융위, AI 에이전트 실증' 발표가
#   '발간·마련' 말이 없다고 통째로 빠졌다(2026-12-30). 다른 부처는 여전히 법·가이드라인·보고서만.
REGULATOR_RE = re.compile(r"(?<![가-힣])금융위(?!기)|금융당국|금감원|금융감독원|금융보안원|금보원")


def regulator_ai(title: str, cfg: dict) -> bool:
    """금융당국·유관기관의 AI·디지털 소식 제목인가."""
    return bool(gov_material(title, cfg)) and bool(REGULATOR_RE.search(title or ""))


def gov_material(title: str, cfg: dict) -> list:
    """정부·공공기관 AI 자료 후보 제목이면 ['AI기본법'] 또는 [기관, AI어]를, 아니면 []를 돌려준다.
    [기관, AI어]는 문서를 냈는지(GOV_DOC_RE)를 본문까지 보고 확정해야 한다(apply_filters)."""
    ts = cfg.get("topic_section") or {}
    if not (ts.get("enabled") and ts.get("gov_material")):
        return []
    title = title or ""
    if GOV_FOREIGN_RE.search(title) or GOV_SKIP_RE.search(title):
        return []
    law = AI_LAW_RE.search(title)
    if law:
        return [law.group()]
    gov, ai = GOV_RE.search(title), GOV_AI_RE.search(title)
    return [gov.group(), ai.group()] if gov and ai else []


def _gov_pass(article: dict, title: str, cfg: dict) -> bool:
    """gov_material에 걸리면 통과 표시를 남기고 True."""
    hit = gov_material(title, cfg)
    if not hit:
        return False
    article["menu_id"] = cfg["topic_section"]["menu_id"]     # classify()가 '업계동향'으로 분류하도록
    article["excluded"] = 0
    article["exclude_reason"] = None
    article["_needs_body_check"] = False
    article["_gov"] = True                                    # 검토 에이전트 건너뜀
    #   AI 기본법과 금융당국 발표는 본문 확인 없이 통과
    article["_needs_gov_check"] = len(hit) == 2 and not REGULATOR_RE.search(title)
    article["matched_keywords"] = ", ".join(hit)
    return True


#   제목으로는 모르는 종목 리포트·지속가능성 공시 기사는 리드에서 확인한다(2026-12-30).
#   "투자의견 '매수'와 목표주가 4만3000원" / "'2025 지속가능성 관련 KSSB 보고서'를 발간"
ANALYST_LEAD_RE = re.compile(
    r"투자\s?의견\s?[^가-힣A-Za-z0-9]{0,3}(?:매수|매도|중립|보유|Buy|BUY|Hold)|"
    r"목표\s?주가(?:를|는|로)?\s?(?:기존\s?)?[\d,.]+\s?(?:만|천)?\s?[\d,]*\s?(?:원|달러)")
ESG_LEAD_RE = re.compile(r"KSSB|TNFD")


def _unwanted_topic(title: str, cfg: dict) -> str:
    """사용자가 보지 않기로 한 주제(해킹·디지털자산)면 제외 사유를, 아니면 ''를 돌려준다.
    해킹은 예외 없음. 디지털자산은 제목에 AI 계열 단어가 함께 있으면 AI 기사로 보고 남긴다."""
    f = cfg.get("filters") or {}
    hk = _hit(title, f.get("hacking_exclude") or [])
    if hk:
        return "해킹(%s)" % hk[0]
    #   지속가능성 공시·주가 전망은 AI 단어가 함께 있어도 제외
    for key, label in (("esg_exclude", "지속가능성 공시"), ("stock_outlook_exclude", "주가 전망")):
        for pat in f.get(key) or []:
            m = re.search(pat, title)
            if m:
                return "%s(%s)" % (label, m.group()[:10])
    for pat in f.get("digital_asset_exclude") or []:
        m = re.search(pat, title)
        if m:
            if _hit(title, f.get("digital_asset_keep_if") or []):
                return ""
            return "디지털자산(%s)" % m.group()[:10]
    return ""


def _rule_topic(title: str, cfg: dict) -> list:
    """topic_section.keyword_rules — 용어 + 맥락어(없으면 용어만)가 제목에 있으면 [용어, 맥락어]를 돌려준다."""
    ts = cfg.get("topic_section") or {}
    if not ts.get("enabled"):
        return []
    for r in ts.get("keyword_rules") or []:
        # ignore: 용어·맥락어가 글자만 겹치는 말('금융사' ⊂ '금융사기', 'AI' ⊂ 'AIA')은 지우고 본다
        text = title
        for word in r.get("ignore") or []:
            text = text.replace(word, " ")
        term = _hit(text, r.get("terms") or [])
        if not term:
            continue
        ctx = _hit(text, r.get("context") or [])
        if ctx or not r.get("context"):
            return [term[0]] + ctx[:1]
    return []


def _law_topic(title: str, cfg: dict) -> list:
    """제목에 'AI 기본법' 류 법 이름과 금융 맥락어가 함께 있으면 [법이름, 맥락어]를, 아니면 []를 돌려준다.
    topic_section이 꺼져 있거나 설정이 없으면 항상 []."""
    ts = cfg.get("topic_section") or {}
    if not ts.get("enabled"):
        return []
    law = _hit(title, ts.get("law_terms") or [])
    ctx = _hit(title, ts.get("law_context") or [])
    return [law[0], ctx[0]] if law and ctx else []


def _topic_screen(article: dict, cfg: dict) -> dict:
    """업계 동향 기사 전용 판정 — 회사명 대신 '업권어 + 디지털 맥락'을 본다.

    "AI가 PB를 바꾼다…자산관리 초개인화"처럼 개별 회사명이 없는 기사를 살린다.
    정책 검색이 무관 기사를 긁어왔던 전철을 피하려고 조건을 둘 다 요구한다:
      (1) 제목에 업권어(금융권·은행권·자산관리…)  → 국내 금융 맥락 고정
      (2) 제목에 디지털·AI 맥락                  → 주제 적합성
    """
    title = article.get("title", "")
    ts = cfg["topic_section"]

    # 일반 기사와 같은 배제 규칙을 먼저 적용 (인사·프로모션·리포트·수상)
    if PERSONNEL_RE.search(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(인사·부고)"
        return article
    if is_broker_report(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(증권사 종목 리포트)"
        return article
    if HARD_EXCLUDE_RE.search(title) or _hit(title, HARD_EXCLUDE):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(프로모션·수상·상품)"
        return article
    if is_roundup(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(묶음기사)"
        return article
    if TAG_RE.match(title) and len(SEP_RE.findall(title)) >= 3:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(종합기사)"
        return article
    if CRYPTO_COLUMN_RE.search(title) or INVEST_TAG_RE.match(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(시황 코너)"
        return article

    has_sector = _hit(title, ts["sector_words"])
    has_digital = _hit(title, ts["digital_context"])
    if has_sector and has_digital:
        article["excluded"] = 0
        article["exclude_reason"] = None
        article["_needs_body_check"] = False
        article["matched_keywords"] = ", ".join(
            dict.fromkeys(has_sector[:2] + has_digital[:2]))
        return article
    # 법·키워드 규칙은 어느 검색으로 잡혔든 똑같이 적용한다. 회사명 검색 경로에만 있으면
    #   업계동향 검색으로 잡힌 "금감원, 법률 AI 도입"이 '업권어 없음'으로 버려진다.
    norm = normalize_title(title, cfg)
    rule = _law_topic(norm, cfg) or _rule_topic(norm, cfg) or agency_ai(norm, cfg)
    if rule:
        article["excluded"] = 0
        article["exclude_reason"] = None
        article["_needs_body_check"] = False
        article["matched_keywords"] = ", ".join(rule)
        return article
    if _gov_pass(article, norm, cfg):
        return article
    article["excluded"] = 1
    article["exclude_reason"] = ("무관(업계동향이나 업권어 없음)" if not has_sector
                                 else "무관(업계동향이나 디지털 맥락 없음)")
    return article


def prescreen(article: dict, cfg: dict, companies: list, relevance: list) -> dict:
    title = normalize_title(article.get("title", ""), cfg)   # 한자 약칭을 한글로(판정 전용)
    f = cfg["filters"]

    # (-1) 해킹·디지털자산 — 사용자가 보지 않기로 한 주제. 업계동향·정책 경로보다 먼저 거른다.
    unwanted = _unwanted_topic(title, cfg)
    if unwanted:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(%s)" % unwanted
        return article

    # 시상 기사 — 회사명·AI 단어가 있어도 제외 (업계동향·정책 경로보다 먼저)
    if award_title(title, cfg):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(시상)"
        return article

    # 업계 동향 기사는 전용 판정 (회사명 불필요). enabled일 때만.
    _ts = cfg.get("topic_section", {})
    if _ts.get("enabled") and article.get("menu_id") == _ts.get("menu_id"):
        return _topic_screen(article, cfg)

    # 정책·규제 기사는 전용 판정 (회사명 불필요). enabled일 때만.
    _ps = cfg.get("policy_section", {})
    if _ps.get("enabled") and article.get("menu_id") == _ps.get("menu_id"):
        return _policy_screen(article, cfg)

    # (0) 애널리스트 리포트·시황 — 회사명이 있어도 종목 분석일 뿐 디지털·AI 사안 아님
    for pat in STOCK_REPORT_PATTERNS:
        if pat in title:
            article["excluded"] = 1
            article["exclude_reason"] = f"무관(주식·리포트: {pat})"
            return article
    if is_broker_report(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(증권사 종목 리포트)"
        return article
    if INVEST_TAG_RE.match(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(투자·증시 코너)"
        return article
    if CRYPTO_COLUMN_RE.search(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(크립토 시황 코너)"
        return article
    # 외국계 IB의 시황 전망 — 회사명 + 전망 동사가 함께 있으면 종목 리포트급
    if _hit(title, FORECAST_HOUSES) and _hit(title, FORECAST_WORDS):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(기관 시황 전망)"
        return article

    # (0-b) 인사·부고
    if PERSONNEL_RE.search(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(인사·부고)"
        return article

    # (0-c) 태그 + 구분자 3개 이상 나열 → 종합 기사
    #       (회사명이 '하나', 'KB국민'처럼 잘려 매칭이 안 되는 경우까지 잡음)
    if is_roundup(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(묶음기사)"
        return article
    if TAG_RE.match(title) and len(SEP_RE.findall(title)) >= 3:
        article["excluded"] = 1
        article["exclude_reason"] = "종합기사(여러 건 나열)"
        return article

    # (1) 묶음/종합 기사
    #  - 회사명이 하나도 없으면: 주체 불명 → 제외
    #  - 회사명이 3곳 이상 나열되면: 여러 소식 종합 기사 → 제외
    #    예: [오늘의 은행] KB국민은행·신한은행·하나은행·IBK기업은행·BNK경남은행
    #        [금융레이더] 농협생명/KB국민카드/현대카드/IBK저축은행
    #  - 회사명이 1~2곳이면: 단일 주제일 수 있으므로 통과
    #    예: [뉴스워커_하나카드] 판다 디자인 트래블로그 → 하나카드 단일 기사
    comp_in_title = _hit(title, companies)
    for pat in BUNDLE_PATTERNS:
        if re.search(pat, title):
            if not comp_in_title:
                article["excluded"] = 1
                article["exclude_reason"] = "묶음기사(단일 주체 없음)"
                return article
            # 태그가 붙은 기사에서 회사가 2곳 이상 언급되면 종합/나열 기사
            # ([뉴스워커_하나카드] 처럼 단일 회사 코너물은 1곳이므로 통과)
            if len(_dedup_companies(comp_in_title)) >= 2:
                article["excluded"] = 1
                article["exclude_reason"] = (
                    "종합기사(%d개사 나열)" % len(_dedup_companies(comp_in_title)))
                return article
            break

    # 제목 태그가 없어도 회사명이 4곳 이상이면 종합 기사로 판단
    if len(_dedup_companies(comp_in_title)) >= 4:
        article["excluded"] = 1
        article["exclude_reason"] = (
            "종합기사(%d개사 나열)" % len(_dedup_companies(comp_in_title)))
        return article

    # (2) 업종 무관 노이즈
    noise = _hit(title, TITLE_NOISE)
    if noise:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(제목 노이즈: %s)" % noise[0]
        return article
    for pat in TITLE_NOISE_PATTERNS:
        if re.search(pat, title):
            article["excluded"] = 1
            article["exclude_reason"] = "무관(퀴즈·이벤트성 제목)"
            return article

    # (3) 스포츠 — 네이버 스포츠 섹션 기사는 제목과 무관하게 제외(회사명 오매칭: '토스'=배구 용어)
    m = NAVER_SPORTS_RE.search(article.get("naver_url") or "") or \
        NAVER_SPORTS_RE.search(article.get("original_url") or "")
    if m:
        article["excluded"] = 1
        article["exclude_reason"] = "스포츠(네이버 스포츠: %s)" % m.group(1)
        return article

    # (3-b) 스포츠 — 제목에 1개만 있어도 제외
    sports = _hit(title, f["sports_exclude"])
    if sports:
        article["excluded"] = 1
        article["exclude_reason"] = "스포츠(%s)" % sports[0]
        return article

    # (4) 범죄 — 보안 오버라이드 우선
    crime = _hit(title, f["crime_exclude"])
    security = _hit(title, f["security_override"])
    if crime and not security:
        article["excluded"] = 1
        article["exclude_reason"] = "범죄(%s)" % crime[0]
        return article

    # (5) 핵심: 제목에 회사·브랜드명이 반드시 있어야 함
    comp_hits = _hit(title, companies)
    if not comp_hits:
        # AI 기본법 + 금융 맥락 — 회사명이 없어도 업계 동향으로 통과 (config topic_section.law_*)
        law = _law_topic(title, cfg) or _rule_topic(title, cfg) or agency_ai(title, cfg)
        if law:
            _ts = cfg["topic_section"]
            article["menu_id"] = _ts["menu_id"]        # classify()가 '업계동향'으로 분류하도록
            article["excluded"] = 0
            article["exclude_reason"] = None
            article["_needs_body_check"] = False
            article["matched_keywords"] = ", ".join(law)
            return article
        if _gov_pass(article, title, cfg):
            return article
        article["excluded"] = 1
        article["exclude_reason"] = "무관(제목에 대상 금융사 없음)"
        return article
    # 우리 대상이 아닌 회사가 오매칭된 경우 제외 ('토스'→"앱토스랩스").
    #   진짜 대상사도 함께 있으면 유지.
    not_ours = _hit(title, NOT_OUR_COMPANY)
    if not_ours:
        cleaned = title
        for n in not_ours:
            cleaned = cleaned.replace(n, "")
        if not _hit(cleaned, companies):
            article["excluded"] = 1
            article["exclude_reason"] = "무관(대상 아닌 업체: %s)" % not_ours[0]
            return article

    # 강한 제외 주제 — 관련성 단어('디지털'·'확대' 등)가 있어도 제외.
    #   "디지털 인재 채용", "혜택 확대", "제휴 할인"이 관련성에서 새던 문제.
    hard = _hit(title, HARD_EXCLUDE)
    if hard:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(%s)" % hard[0]
        return article
    # 보이스피싱 미담(직원이 막은 공로) — 디지털 대응이 아님
    if "보이스피싱" in title and PHISHING_ANECDOTE.search(title):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(보이스피싱 예방 미담)"
        return article

    # (6) 제목에 서비스·AI·관련성 키워드가 있으면 즉시 통과.
    #     없으면 제외하지 않고 '본문 확인 대기'로 넘긴다.
    #     → 본문 추출 후 apply_filters()가 본문 앞부분을 읽어 최종 판정.
    #       (제목만으로는 디지털·AI 기사인지 알 수 없는 경우가 많기 때문)
    # 핀테크사의 M&A·실적·채용은 관련성 단어('출시' 등)가 있어도 제외.
    #   ("대환대출 1조 돌파"에 '출시'가 섞여 통과하던 문제)
    if set(comp_hits) & fintech_companies(cfg):
        fin_noise = _hit(title, FINTECH_EXCLUDE)
        if fin_noise:
            article["excluded"] = 1
            article["exclude_reason"] = "무관(%s)" % fin_noise[0]
            return article

    rel_hits = _hit(title, relevance)
    if rel_hits:
        article["excluded"] = 0
        article["exclude_reason"] = None
        article["_needs_body_check"] = False
        return article

    # 관련성 없음 → 규제·수상·시황·세미나면 제외 (회사명 겹침 없이 구절로 매칭)
    m = HARD_EXCLUDE_RE.search(title)
    if m:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(규제·수상·시황: %s)" % m.group()[:12]
        return article
    # 제목에 디지털·AI 단서가 없음 → 본문을 읽어볼 가치가 있는지 먼저 판단
    #   (핀테크사라도 봉사·기탁 기사는 여기서 걸러진다)
    topic = _hit(title, NON_DIGITAL_TOPICS)
    if topic:
        article["excluded"] = 1
        article["exclude_reason"] = "무관(%s 기사)" % topic[0]
        return article

    article["excluded"] = 0
    article["exclude_reason"] = None
    # 핀테크·인터넷은행은 사업 자체가 디지털 → 본문 확인 없이 통과.
    #   (M&A·실적·채용은 위에서 이미 걸렀다)
    if set(comp_hits) & fintech_companies(cfg):
        article["_needs_body_check"] = False
    else:
        article["_needs_body_check"] = True
    return article


# ----------------------------------------------------------
# 2차 필터 — 본문 확보 후 호출
# ----------------------------------------------------------
def apply_filters(article: dict, cfg: dict) -> dict:
    if article.get("excluded"):        # 1차에서 이미 제외됨
        return article

    f = cfg["filters"]
    title = article.get("title", "")
    body = article.get("body") or ""
    clean = strip_lead_noise(body[:1200])   # 이미지 설명·위젯 문구는 근거에서 뺀다
    head = clean[:800]                 # 본문 앞부분만 — 푸터·관련기사 오염 차단
    text = "%s %s" % (title, head)

    # 제목에 디지털·AI 키워드가 없던 건 → 본문으로 최종 판정
    #  · 리드(앞 400자)에서만 찾는다. 한국 기사는 역피라미드라 주제가 리드에 온다.
    #    뒤쪽에 스치듯 나오는 언급은 그 기사의 주제가 아니므로 근거로 삼지 않는다.
    #  · 핵심 키워드(BODY_CORE)만 인정. 앱 이름·일반어는 제외.
    if article.get("_needs_body_check"):
        if not body:
            article["excluded"] = 1
            article["exclude_reason"] = "무관(제목·본문에서 디지털·AI 근거 없음)"
            return article
        lead = clean[:400]
        # 정책 기사는 디지털 맥락(digital_context)으로 판정
        if article.get("menu_id") == cfg.get("policy_section", {}).get("menu_id"):
            if _hit(lead, cfg["policy_section"]["digital_context"]):
                article["excluded"] = 0
                article["exclude_reason"] = None
            else:
                article["excluded"] = 1
                article["exclude_reason"] = "무관(정책이나 디지털·AI 아님)"
            return article
        core_hits = _hit(lead, body_core_keywords(cfg))
        if not core_hits:
            article["excluded"] = 1
            article["exclude_reason"] = "무관(본문 확인: 디지털·AI 내용 아님)"
            return article
        article["_body_relevance"] = core_hits[0]   # 본문 근거 기록

    if ANALYST_LEAD_RE.search(clean[:600]):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(증권사 종목 리포트)"
        return article
    if f.get("esg_exclude") and ESG_LEAD_RE.search(clean[:600]):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(지속가능성 공시)"
        return article

    # 정부기관 + AI 제목: 제목이나 리드에 '문서를 냈다'는 말이 있어야 한다
    if article.get("_needs_gov_check") and not (GOV_DOC_RE.search(title) or GOV_DOC_RE.search(clean[:600])):
        article["excluded"] = 1
        article["exclude_reason"] = "무관(정부 소식: 법·가이드라인·보고서 아님)"
        return article

    security = _hit(text, f["security_override"])

    sports = _hit(text, f["sports_exclude"])
    if len(sports) >= 2:
        article["excluded"] = 1
        article["exclude_reason"] = "스포츠(%s)" % ",".join(sports[:2])
        return article

    crime = _hit(text, f["crime_exclude"])
    if crime and not security:
        article["excluded"] = 1
        article["exclude_reason"] = "범죄(%s)" % crime[0]
        return article

    promo = _hit(text, f["promo_exclude_hint"])
    substantive = _hit(text, cfg["local_relevance_keywords"]
                       + cfg["classification"]["ai_keywords"])
    if promo and not substantive:
        article["excluded"] = 1
        article["exclude_reason"] = "홍보성(%s)" % promo[0]
        return article

    article["excluded"] = 0
    article["exclude_reason"] = None
    return article
