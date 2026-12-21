#!/bin/bash
# 회귀 검사 — 반복해서 날아갔던 수정들이 살아 있는지 확인
# push 전에 자동 실행된다. 실패하면 push를 막는다.
cd "$(dirname "$0")"
fail=0

need() {   # need <파일> <찾을문자열> <설명>
  if grep -q "$2" "$1" 2>/dev/null; then
    printf "  ✓ %s\n" "$3"
  else
    printf "  ✗ %s  — %s 에 '%s' 없음\n" "$3" "$1" "$2"
    fail=1
  fi
}

deny() {   # deny <파일> <있으면안되는문자열> <설명>
  if grep -q "$2" "$1" 2>/dev/null; then
    printf "  ✗ %s  — %s 에 '%s' 있음\n" "$3" "$1" "$2"
    fail=1
  else
    printf "  ✓ %s\n" "$3"
  fi
}

echo "회귀 검사"
echo "────────────────────────────────────────────"
# 5번 날아갔던 수정
need db.py         "isolation_level"      "VACUUM 트랜잭션 수정 (5회 재발 이력)"
# 배치 금지
need config.yaml   "batch: false"         "요약 배치 금지"
# 오탐 사고 재발 방지
deny config.yaml   "KB금융, KB\]"          "KB 단독 키워드 없음 (KBO 오매칭 방지)"
for w in 경기 시즌 리그 우승; do
  if sed -n '/sports_exclude/,/^  [a-z_]*:/p' config.yaml | grep -q "[ ,\[]$w[ ,\]]"; then
    printf "  ✗ 스포츠 키워드에 '%s' 있음 (일반어 오탐)\n" "$w"; fail=1
  fi
done
[ $fail -eq 0 ] && printf "  ✓ 스포츠 키워드에 일반어 없음\n"
# 요약 안전장치
need summarizer.py "_grounded"            "요약 근거 검증 (예시 복창 차단)"
need summarizer.py "min_body_chars"       "짧은 본문 호출 생략"
need summarizer.py "_summarize_claude"    "Groq 소진 시 Claude 대체 요약"
need summarizer.py "_grounded_en"         "영문 기사 번역요약 근거 검사(예시복창·회사 일치)"
need summarizer.py "EN_NOTE"             "영문 본문이면 번역 지시를 프롬프트에 추가"
need backfill.py   "retry_english"       "영문 기사 환각 폐기분 1회 재요약"
need summarizer.py "_DAILY_OUT"           "소진된 Groq 모델 재호출 생략"
need main.py       "backfill.run"         "한도 실패 요약 자동 보충 연결"
need backfill.py   "LIMIT_REASONS"        "보충은 한도 실패만 대상(환각 등 재시도 금지)"
need summarizer.py "_NOUN_KEEP"           "어미 보정이 명사 끝글자를 자르지 않게(증가→증 방지)"
need .github/workflows/run.yml "ANTHROPIC_API_KEY" "Claude 대체 요약 키 주입"
need .github/workflows/run.yml "CLAUDE_CODE_OAUTH_TOKEN" "Claude 구독 토큰 주입(CLI 대체 요약)"
need summarizer.py "_claude_call_cli"     "Claude CLI 경로(구독 한도 사용)"
# 중복 제거
need deduplicator.py "_strip_josa"        "한국어 조사 제거"
need deduplicator.py "_matches"            "전이적 클러스터링 (대표만 비교하면 사건이 쪼개짐)"
# 필터
need filter.py     "NON_DIGITAL_TOPICS"   "본문확인 대상 축소 (실행시간)"
need filter.py     "BODY_CORE"            "본문 판정 핵심 키워드"
need filter.py     "FORECAST_HOUSES"      "외국계IB 시황 전망 필터"
need filter.py     "FINTECH_EXCLUDE"      "핀테크사 M&A·실적 제외"
need filter.py     "HARD_EXCLUDE"         "채용·프로모션 제외 (관련성보다 먼저)"
need filter.py     "펀드"                 "금융상품(펀드·RP·특판) 제외"
need config.yaml   "reviewer:"            "검토 에이전트 설정"
need main.py       "review_ahead"         "검토 에이전트(요약과 동시 진행) 파이프라인 연결"
need filter.py     "프라이빗 뱅킹"          "오프라인 점포·센터 제외"
need filter.py     "PHISHING_ANECDOTE"    "보이스피싱 미담 제외"
need filter.py     "NOT_OUR_COMPANY"      "오매칭 회사 제외 (토스→앱토스랩스)"
need filter.py     "CRYPTO_COLUMN_RE"     "크립토 시황 코너 제외"
need filter.py     "HARD_EXCLUDE_RE"      "수상·시황·세미나 제외"
need config.yaml   "인공지능'·'생성형AI' 제거"  "검색어 슬림화 유지"
need config.yaml   "topic_section"        "업계 동향 검색(회사명 무관)"
need filter.py     "_topic_screen"        "업계 동향 전용 판정"
need .github/workflows/run.yml "list_view.py"  "목록 보기 자동 갱신(list_view.py 실행)"
need .github/workflows/run.yml "article_list.html"  "HTML도 커밋 대상"
need html_generator.py "_render_seen_grouped" "기열람 목록 날짜별 그룹화(기본펼침)"
need deduplicator.py "dedup_by_summary"    "요약 기반 2차 중복(제목 달라도 같은 사건)"
need config.yaml   "AX,"                  "AX(AI전환) 키워드"
need filter.py     "양자내성암호"          "디지털 인프라 용어"
need reviewer.py   "애매하면 YES"          "검토 에이전트 과도제외 방지"
need deduplicator.py "content_overlap"     "회사명·일반어 제외 겹침"
need deduplicator.py "TITLE_GENERIC"       "제목 일반어 목록"
need db.py         "find_delivered_summaries" "회차간 요약 대조"
need db.py         "excluded_log"         "제외 기사 추적 로그"
need config.yaml   "company_aliases"      "회사명 축약형 별칭"
need main.py       "max_catchup_hours"    "공백 따라잡기(뉴스 유실 방지)"
need collector.py  "class Pacer"          "네이버 호출 속도 조절(429·기사 누락 방지)"
need collector.py  "stop_after_old_items"  "기간 밖 기사가 나온 페이지에서 중단(최신순이라 뒤는 더 오래됨 — 호출 55~64% 감소·누락 0)"
need collector.py  "_TRACKING_PARAMS"     "URL 해시가 기사번호 쿼리 보존(idxno)"
need deduplicator.py "_ROUNDUP_RE"         "묶음기사 대표 후순위"
need deduplicator.py "_company_stems"      "회사명 접미사 생략형 대응(KB국민 등)"
need db.py         "url_or_title_delivered" "기열람 원게재 링크 조회"
need html_generator.py "ref_link"          "기열람 원게재 기사 클릭 가능"
need main.py       "dedup_by_summary"      "요약 2차 중복 파이프라인 연결"
need config.yaml   "incremental"          "증분 수집 설정"
need main.py       "overlap_minutes"      "증분 겹침 여유"
need config.yaml   "cross_run_threshold"   "회차 간 중복 완화 임계"
need summarizer.py "fix_ending"          "개조식 어미 기계 보정"
need filter.py     "is_broker_report"     "증권사 종목리포트 제외(어순 무관)"
need filter.py     "KSQI"                 "수상·품질지수 제외"
need deduplicator.py "JOSA_KEEP_TRAILING_I" "조사 '이' 미제거(네이버페이 토큰 보존)"
need extractor.py  "trafilatura"          "본문추출 폴백(비제휴 매체)"
need config.yaml   "policy_section"       "정책·규제 섹션 정의"
need collector.py  "policy_section"       "정책 검색어 생성"
need classifier.py "policy"               "정책 기사 전용 분류"
# 단독 사용 시 일반 은행업무를 통과시킨 이력 (계좌 여세요 이벤트 → '계좌개설')
deny filter.py     '"계좌개설",'           "BODY_CORE에 '계좌개설' 단독 없음"
deny filter.py     '"결제", "QR"'          "BODY_CORE에 '결제' 단독 없음"

need deduplicator.py "회사 충돌 검사를 맨 앞에" "매칭함수 순서(회사충돌 최우선)"
need deduplicator.py "if acomp and pcomp and not" "회차간 판정 회사충돌 가드"
need deduplicator.py "def _relaxed_overlap"  "요약 중복 완화 규칙(같은 날·같은 회사: 공통 숫자·제목 겹침)"
need config.yaml   "summary_dup_relaxed:"  "요약 중복 완화 임계"
need main.py       "prior=final_live"       "같은 회차 앞 청크도 요약 중복 대조"
deny deduplicator.py "if len(cands) < 2:"   "후보 1건이어도 과거 대조(조기 반환 금지)"
need deduplicator.py "def dedup_filled_summary" "요약이 나중에 채워진 기사 사후 중복 판정"
need backfill.py   "_late_dedup(conn, cfg, r"   "요약 보충(backfill) 뒤 사후 중복 판정 연결"
need retry_extract.py "backfill._late_dedup"    "본문 재추출 뒤 사후 중복 판정 연결"
need main.py       "ddp.LATE_DROPPED"           "사후에 내린 기사를 제외 목록에 표시"
need db.py         "a.dup_of IS NULL AND a.collected_at" "화면 쿼리에서 사후 중복(dup_of) 제외"
need similar.py    "기열람(요약 동일%사건%"     "'비슷한 기사'가 요약 기반 기열람 사유도 읽음"
need config.yaml   "backfill_dedup:"            "사후 중복 판정 설정"
need deduplicator.py "def dedup_displayed_bulk" "화면의 같은 사건 기사 일괄 정리"
need deduplicator.py "def run_bulk_once"        "일괄 정리는 라벨당 1회만(maintenance 표지)"
need main.py       "run_bulk_once"              "일괄 정리 파이프라인 연결"
need db.py         "CREATE TABLE IF NOT EXISTS maintenance" "일괄 정리 완료 표지 테이블"
need config.yaml   "bulk_cleanup_max_ratio:"    "일괄 정리 안전 상한"
need export_csv.py "dup_of IS NULL"             "시트 내보내기도 숨긴 기사 제외"
need config.yaml   "summary_dup_threshold: 0.40" "요약중복 임계 실측조정(0.5→0.40)"
need extractor.py  "attempt in range(3)" "접속실패 최대 3회 시도·10초(Actions 간헐 지연 흡수)"
need retry_extract.py "접속 실패"         "본문 접속 실패 기사 다음 실행에서 재추출(유료·구조 문제는 제외)"
need main.py       "retry_extract.run"    "본문 재추출 파이프라인 연결"
# 날씨 위젯·'다른 기사' 소개문이 본문이 되어 제목과 다른 요약이 나간 이력 (더리포트·뉴스웨이, 2026-11)
deny extractor.py  '"article", "#article-view-content-div"' "bare <article>을 셀렉터 맨 앞에 두지 않음(곁가지가 본문이 됨)"
need extractor.py  "BARE_ARTICLE"         "<article> 후보는 구체적 셀렉터 뒤에서 별도 처리"
need extractor.py  "def _relates"         "본문 후보가 제목과 무관하면 건너뜀(오추출 방어선)"
need extractor.py  "article.get(\"title\")" "원문 추출에 제목 전달"
need backfill.py   "def repair_wrong_body" "본문 오추출로 틀린 요약 복구 단계"
need main.py       "repair_wrong_body"    "요약 복구 파이프라인 연결"
need summarizer.py "_EMPTY_PARTNER"       "빈 협력사 표기 (w/없음) 제거(프롬프트는 그대로 — 예시가 밀도를 좌우)"
need summarizer.py "strip_empty_partner(l.lstrip" "요약 검증 단계에서 빈 협력사 표기 제거"
need main.py       "clean_empty_partner"  "저장된 요약의 빈 협력사 표기 정리 연결"

need deduplicator.py "rep.get(\"_comp\") and a.get(\"_comp\")" "클러스터 합류시 대표와 회사공유 필수"
need deduplicator.py "body_ok"              "빈 본문 동일판정 차단"
need html_generator.py "len(m) > 3"         "중복목록 기사 링크"

need filter.py     "def is_roundup"        "묶음기사 제외(브리핑·단신·外)"

need .github/workflows/run.yml "pull --rebase" "push 충돌 재시도(실행 실패 방지)"
need config.yaml   "'플랫폼'·'비대면' 제거" "저생산 검색어 정리 유지"

need html_generator.py "rep-out"             "중복 대표 반영여부 배지"

need .github/workflows/run.yml "47 21"  "아침 정기실행(KST 06:47, 지연흡수)"
need .github/workflows/run.yml "13 23"  "백업 실행(KST 08:13)"
need .github/workflows/run.yml "ref: main"   "checkout은 항상 최신 main (대기 실행의 구버전 충돌 방지)"
need .github/workflows/run.yml "rebase --abort" "rebase 충돌 시 원상 복구(충돌 표시 배포 방지)"

need html_generator.py "seen-more"           "기열람 대표1건+더보기 접힘"
need html_generator.py "rep-dup"             "본문무관 반복사건 묶음"
need html_generator.py "copy-sum"            "카드별 공유용 요약 복사 버튼"
need html_generator.py "_share_text"          "공유 문구 [날짜] 회사 + 요약 + 원문링크"
need html_generator.py "shareModal"           "요약 버튼 → 공유 팝업(확인·수정 후 복사)"
need html_generator.py "sim-btn"              "원문 보기 옆 '비슷한 기사' 단추"
need similar.py    "excluded_log"         "비슷한 기사 = 제외 로그의 중복 사유로 대표 카드 연결"
need main.py       "similar.build"        "비슷한 기사 목록 생성 연결(실패해도 렌더링 계속)"
need outlets.py    "og:site_name"         "언론사 이름 = 사이트가 밝힌 이름(추측 금지)"
need main.py       "outlets.refresh"      "새 매체 이름 조회 연결(실패해도 렌더링 계속)"

# 해외(영문) 트랙 — 국내와 분리·영향 차단
need .github/workflows/foreign.yml "foreign-news-pipeline" "해외 워크플로는 별도 concurrency 그룹(국내 실행 취소 방지)"
need .github/workflows/foreign.yml "ref: main"            "해외 워크플로도 최신 main 체크아웃"
need .github/workflows/foreign.yml "rebase --abort"       "해외 워크플로 rebase 충돌 원상 복구"
need foreign.py    "claude_ready"                         "구독 Claude 없으면 수집 생략(요약 불가한 헛수고 방지)"
need foreign.py    "max_per_company_per_day"              "회사당 하루 상한"
need foreign.py    "시황·종목 분석성 제목"                "주가·시황 기사 제외(사유 기록)"
need foreign.py    "본문 접근 불가"                       "유료벽 기사는 본문이 읽힐 때만(못 읽으면 사유와 함께 기록)"
need foreign.py    "같은 사건(요약 유사)"                 "요약 겹침 2차 중복"
need summarizer.py "_has_term"                            "영문 별칭은 단어 경계로 매칭(HSBC 등)"
need foreign.py    "valid_title_ko"                       "제목 번역 검증(원제목에 없던 영문 고유명사·거절문 차단)"
need foreign.py    "age_problem"                          "해외 게재일 필터(RSS 기간 옵션은 무시됨 — 1년 전 기사 유입 사고)"
need config.yaml   "deal_title"                           "은행이 투자자·주선자인 자금조달 기사 제외"
need foreign.py    "DROPPED_PER_REASON"                   "제외 목록은 사유별로 자르고 건수 집계는 전부(상한이 기록을 막지 않게)"
need html_generator.py "makeRunner"                       "[실행]·[해외 실행] 버튼은 각자 상태·폴링(동시 클릭 병렬)"
need html_generator.py "workflow_foreign"                 "해외 실행 버튼은 foreign.yml 호출"
need foreign_page.py "요청분"                                  "해외 페이지는 국내처럼 회차(요청 시각)별 블록"
need html_generator.py "FAVICON_LINKS"                       "탭 아이콘(하나금융그룹 CI 심볼) — 국내·해외 공통"
need html_generator.py "MASCOT_HTML"                         "머리글 오른쪽 위 캐릭터가 Oliver_YKD 깃발을 든 그림"
need main.py       "StageTimer"                           "단계별 소요 시간 로그(느린 실행 원인 추적)"
need deduplicator.py "dedup_before_summary"                "요약 전 중복 판정(같은 사건은 요약 호출 전에 거름 — 헛수고 요약 하루 30건)"
need main.py       "dedup_before_summary"                 "요약 전 중복 판정 파이프라인 연결"
need config.yaml   "presummary_past_threshold: 0.65"      "요약 전 과거 유사 판정 기준선(실측 0.65)"
need .github/workflows/run.yml     "pages-deploy"         "Pages 배포 작업 직렬화(국내·해외 동시 종료 시 배포 충돌 방지)"
need .github/workflows/foreign.yml "pages-deploy"         "Pages 배포 작업 직렬화(해외)"
need html_generator.py "f-link"                           "국내 페이지는 해외 페이지로 링크만(파일 분리)"
deny html_generator.py "import foreign"                   "국내 렌더링이 해외 모듈에 의존하지 않음"
need .github/workflows/run.yml "outlets.json" "언론사 이름 파일 커밋 대상"
need archive.py    "backfill_press"       "영구 보관 CSV의 빈 매체 칸을 언론사 이름으로 채움"

need config.yaml   "min_line_chars: 14"   "본문 줄 기준 완화"
need summarizer.py "LAST_GROUND_RATIO"    "환각 판정 비율 진단"
need filter.py     "def strip_lead_noise"  "본문 리드의 이미지 설명·위젯 문구를 AI 근거에서 제외"
need filter.py     "lead = clean"          "본문 확인은 잡음 제거 후의 리드로"
need filter.py     "NAVER_SPORTS_RE"       "스포츠: 네이버 스포츠 섹션 주소는 제목과 무관하게 제외(토스=배구 용어 오매칭)"
need filter.py     "(?!general/)"          "스포츠 주소 규칙에서 general(일반) 섹션 제외(금융사 기사 보호)"
need classifier.py "strip_lead_noise(body" "AI 라벨도 잡음 제거 후 본문으로"
deny filter.py     "lead = body[:400]"     "리드를 원문 그대로 자르지 않음(이미지 설명 'AI'로 통과)"
need classifier.py "ALIAS_TO_FULL"        "축약형 회사명 분류 매핑"
deny html_generator.py "<h4>반영 %d건"     "검수목록에 반영 섹션 없음"

need html_generator.py "미반영 · %s"        "미반영 대표도 사유와 함께 노출"
need reports.py    "def fetch_msit"        "보고서: 과기정통부 어댑터(제목·날짜가 인라인 스크립트에 있음)"
need reports.py    "def fetch_hana"        "보고서: 하나금융연구소 어댑터(글번호로 주소 단일화)"
need reports.py    "def fetch_kiri"        "보고서: 보험연구원 어댑터('저자' 있는 글만)"
deny reports.py    "X-Requested-With"      "보고서: 목록 API가 요구하는 AJAX 머리글을 흉내 내지 않음(금융연구원)"
need reports.py    "def merge_same_title"  "보고서: 다른 기관의 같은 제목(공동 보도자료)은 한 장으로"
need reports.py    "_CORE_KO_RX"           "보고서: AI·디지털 핵심어 선별(제목만)"
deny reports.py    "_WEAK_KO_RX"           "보고서: 데이터·보안·결제 같은 주변어로 통과시키지 않음(보고서가 너무 많아졌다)"
need reports_translate.py "claude_ready"       "보고서 번역: 구독 Claude가 없으면 번역만 건너뜀(수집은 계속)"
deny reports_translate.py "GROQ_API_KEY"      "보고서 번역: Groq 한도를 쓰지 않음(구독 Claude만)"
deny reports_translate.py "ANTHROPIC_API_KEY" "보고서 번역: API 키 과금 경로를 쓰지 않음(구독 Claude만)"
need reports_translate.py "def valid_desc_ko"  "보고서 번역: 번역문 검증(지어낸 고유명사·수치 차단)"
need reports.py    "_NEWS_TAIL_RX"         "보고서: 보도 수집원은 제목에 보고서 단어가 있어야(': Report' 기사 제외)"
need reports.py    "_EXCLUDE_TOPIC_RX"     "보고서: 양자내성암호 등 제외 주제"
need reports.py    "_KIND_OFF"             "보고서: exclude_kinds로 뺀 구분(정책발표)도 제외 기록에 사유와 함께 남김"
need reports.py    "기준 재적용"            "보고서: 선별 기준을 바꾸면 저장된 항목도 다시 판정해 제외 기록으로 옮김"
need reports.py    "def _run_source"       "보고서: 수집원 하나의 실패·버그가 전체를 멈추지 않게"
need reports.py    "(403, 404, 410)"       "보고서: 차단·삭제 응답은 재시도하지 않고 바로 포기(우회 금지)"
deny reports.py    "Sec-Fetch"             "보고서: 브라우저인 척 헤더로 차단을 우회하지 않음"
deny reports.py    "import foreign"        "보고서 트랙이 해외 트랙 모듈에 의존하지 않음"
need reports.py    '"reason": reason'      "보고서: 걸러낸 후보도 사유와 함께 보존"
need reports_page.py "반영하지 않은 후보"    "보고서 페이지: 제외 항목 사유와 함께 노출"
need reports_page.py "수집원 상태"           "보고서 페이지: 막힌 수집원 가시화"
need .github/workflows/reports.yml "reports-pipeline" "보고서 워크플로는 별도 concurrency 그룹(다른 실행 취소 방지)"
need .github/workflows/reports.yml "pages-deploy"     "Pages 배포 작업 직렬화(보고서)"
need .github/workflows/reports.yml "ref: main"        "보고서 워크플로도 최신 main 체크아웃"
need config.yaml   "^reports:"             "보고서 트랙 수집원 설정"
need html_generator.py "reports.html"      "국내 페이지에서 보고서 페이지로 링크만(파일 분리)"
# 링크 요약(link_summary.py · link_page.py · link.yml)
need link_summary.py "def _is_public"              "링크 요약: 내부·비공개 주소는 열지 않음(SSRF 차단)"
need link_summary.py "allow_redirects=False"       "링크 요약: 리다이렉트도 한 걸음마다 다시 검사"
deny link_summary.py "Sec-Fetch"                   "링크 요약: 브라우저인 척 헤더로 차단을 우회하지 않음"
need link_summary.py "def default_summarize"       "링크 요약: 기존 summarizer를 그대로 사용(새 프롬프트 금지)"
need link_summary.py "def process"                 "링크 요약: 읽지 못한 주소도 사유가 든 카드로 보존"
need .github/workflows/link.yml "group: link-pipeline"        "링크 요약 워크플로는 별도 concurrency 그룹(다른 실행 취소 방지)"
need .github/workflows/link.yml "group: pages-deploy"         "Pages 배포 작업 직렬화(링크 요약)"
need .github/workflows/link.yml "ref: main"                   "링크 요약 워크플로도 최신 main 체크아웃"
need .github/workflows/link.yml 'LINK_URLS: \${{ inputs.urls }}' "링크 요약: 입력값은 환경변수로 받음"
n_inj=$(grep -v '^ *#' .github/workflows/link.yml 2>/dev/null | grep -c 'inputs\.urls')
if [ "$n_inj" = "1" ]; then printf "  ✓ 링크 요약: 입력값을 스크립트에 직접 끼워 넣지 않음(명령어 주입 방지)\n"
else printf "  ✗ 링크 요약: inputs.urls가 환경변수 한 곳 말고도 쓰임(%s곳) — 명령어 주입 위험\n" "$n_inj"; fail=1; fi
deny link_page.py    "GROQ_API_KEY"                "링크 요약 페이지에 API 키를 넣지 않음(공개 페이지)"
need link_page.py    "fnews_gh_token"              "링크 요약 페이지는 국내 페이지와 같은 토큰 저장 키"
deny link_page.py    "게재일 미상"                 "링크 요약 카드에 '게재일 미상'을 쓰지 않음(모르면 날짜 줄을 내지 않는다)"
deny link_page.py    "· 요약 "                     "링크 요약 카드에 요약한 날짜를 표시하지 않음(사용자 요청 2026-12-14)"
need link_summary.py "_DATE_LABEL_RX"              "링크 요약: 메타에 없는 게재일은 본문 '입력 :' 표기에서 읽음"
need html_generator.py 'href="link.html"'          "국내 페이지에서 링크 요약 페이지로 링크만(파일 분리)"
need filter.py       "_law_topic("                 "AI 기본법+금융 맥락 기사는 회사명 없이도 통과(제목 단계 제외로 안 보이던 건)"
need filter.py       "_unwanted_topic("            "해킹·디지털자산 기사 제외(사용자 결정 2026-12-21)가 prescreen에 연결"
need config.yaml     "hacking_exclude:"            "해킹 제외 단어 목록"
need config.yaml     "digital_asset_exclude:"      "디지털자산 제외 단어 목록(정규식)"
need config.yaml     "digital_asset_keep_if:"      "디지털자산 단어가 있어도 AI 기사면 남기는 예외"
need filter.py       "def normalize_title("        "한자 약칭(우리銀·KB證)을 한글로 바꿔 판정(리포트 규칙도 함께 적용)"
need classifier.py   "normalize_title("            "분류도 한자 약칭을 회사로 인식"
need config.yaml     "hanja_aliases:"              "한자 약칭 중 기본 규칙으로 안 되는 것(NH證→NH투자증권)"
need filter.py       "STOCK_REPORT_TAIL_RE"        "제목 끝 '-증권사' 꼬리의 애널리스트 노트 제외"
need config.yaml     "keyword_rules:"              "마이데이터·망분리·전자금융·금감원·인터넷은행 키워드 규칙"
need config.yaml     "^  - JB금융$"                "JB금융 그룹 약칭을 판정 목록에 둠(검색어에는 안 쓰임)"
deny config.yaml     "terms: \[금융위"              "keyword_rules에 '금융위' 금지('금융위기'와 겹침)"
need config.yaml     "law_terms:"                  "AI 기본법 통과 규칙의 법 이름 목록"
deny config.yaml     "    - AI 규제"                 "law_terms에 'AI 규제' 일반어 금지(코스피 시황이 딸려 옴)"
deny config.yaml     "    - AI법"                    "law_terms에 'AI법' 일반어 금지('국방AI법안'이 딸려 옴)"

echo "────────────────────────────────────────────"
# 문법 검사
for f in *.py; do
  python3 -m py_compile "$f" 2>/dev/null || { echo "  ✗ 문법 오류: $f"; fail=1; }
done
[ $fail -eq 0 ] && echo "  ✓ 전체 문법 정상"

echo
if [ $fail -eq 0 ]; then
  echo "통과 — push 해도 됩니다"
else
  echo "실패 — 위 항목을 고친 뒤 다시 실행하세요"
fi
exit $fail
