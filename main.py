# =============================================================
# main.py — 파이프라인 조립 (v2.3)
# 순서가 곧 안전장치: HTML 성공 후에만 delivered
# =============================================================
import os
import time
from datetime import datetime, timedelta

import yaml
from dotenv import load_dotenv

import db as dbm
import collector as col
import press_collector as prc
import extractor as ext
import filter as flt
import deduplicator as ddp
import classifier as cls
import summarizer as smr
import backfill
import outlets
import retry_extract
import similar
import reviewer as rvw
import html_generator as htm

load_dotenv()


def _fmt(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 60}분 {sec % 60:02d}초" if sec >= 60 else f"{sec}초"


class StageTimer:
    """단계별 소요 시간 기록. 단계가 끝날 때마다 한 줄 출력하고(중간에 끊겨도 로그가 남는다) 끝에서 표로 요약한다.
    동작에는 영향이 없다 — 느린 실행의 원인을 로그만으로 찾으려고 넣었다(2026-10-29: 평소 9분이 24분 걸렸는데
    총 소요 시간만 남아 어느 단계인지 알 수 없었다)."""
    def __init__(self):
        self._t = time.monotonic()
        self.rows = []                      # [(이름, 초, 부가설명)]

    def lap(self, name: str, note: str = "", sec: float = None):
        now = time.monotonic()
        sec = (now - self._t) if sec is None else sec
        self._t = now
        self.rows.append((name, sec, note))
        print(f"  ⏱ {name}: {_fmt(sec)}" + (f"  ({note})" if note else ""))

    def report(self):
        total = sum(r[1] for r in self.rows) or 1
        print(" 단계별 소요")
        for name, sec, note in self.rows:
            if sec >= 1 or note:
                print(f"   {name:<20}{_fmt(sec):>9}  {sec / total:>4.0%}" + (f"   {note}" if note else ""))


def _timed(gen, acc: dict):
    """제너레이터에서 다음 항목을 기다린 시간을 acc['wait']에 더한다(검토 에이전트를 기다린 시간)."""
    it = iter(gen)
    while True:
        t = time.monotonic()
        try:
            x = next(it)
        except StopIteration:
            acc["wait"] += time.monotonic() - t
            return
        acc["wait"] += time.monotonic() - t
        yield x


def calc_window(conn, cfg):
    """검색 구간 결정.

    incremental: true 이면 '직전 성공 실행 이후 ~ 지금'만 본다.
      아침 정기 실행은 window_hours(24h)를 그대로 쓰고,
      낮에 수동 재실행하면 직전 실행 시각부터만 훑는다.
    범위가 지나치게 좁으면(min_hours 미만) 경계 기사 누락을 막기 위해 넓힌다.
    직전 실행 기록이 없으면 기존 방식(24시간)으로 되돌아간다.
    """
    now = dbm.now_kst()
    tcfg = cfg.get("time", {})
    hours = tcfg.get("window_hours", 24)
    full_start = now - timedelta(hours=hours)

    if not tcfg.get("incremental"):
        return full_start, now, None

    row = conn.execute(
        "SELECT requested_at FROM runs WHERE status='success' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row or not row[0]:
        return full_start, now, None

    try:
        last = datetime.fromisoformat(row[0])
    except ValueError:
        return full_start, now, None

    # 겹침 여유 — 직전 실행 직전에 올라온 기사가 새지 않도록 조금 앞에서 시작
    lap = tcfg.get("overlap_minutes", 20)
    start = last - timedelta(minutes=lap)
    # 너무 좁은 구간은 의미가 없다 (최소 min_hours 확보)
    min_h = tcfg.get("min_hours", 3)
    if (now - start) < timedelta(hours=min_h):
        start = now - timedelta(hours=min_h)
    # 공백이 길었으면 그만큼 따라잡는다.
    #   예전에는 window_hours(24h)로 잘라내서, 주말처럼 이틀 쉬면
    #   그 사이 기사가 통째로 사라졌다(실측: 36시간 공백 → 12시간치 소실).
    #   자동 스케줄이 늘 도는 게 보장되지 않으므로 상한을 따로 둔다.
    catch_h = max(hours, tcfg.get("max_catchup_hours", 72))
    hard_start = now - timedelta(hours=catch_h)
    if start < hard_start:
        start = hard_start
    span = (now - start).total_seconds() / 3600
    if span > hours + 0.5:
        print(f"  ↺ 공백 따라잡기: 직전 실행 이후 {span:.1f}시간 구간을 훑습니다")
    return start, now, None


def main():
    timer = StageTimer()
    with open("config.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    conn = dbm.connect(cfg["db"]["path"])
    dbm.cleanup(conn, cfg["db"]["retention_days"], cfg["db"].get("excluded_retention_days", 14))
    timer.lap("DB 정리")

    # 1) 검색 기간
    t0 = dbm.now_kst()
    start, end, truncated_from = calc_window(conn, cfg)
    run_id = dbm.start_run(conn, start, end,
                           truncated=bool(truncated_from), truncated_from=truncated_from)
    WEEK = "월화수목금토일"
    print("=" * 52)
    print(f" 요청 시각   {t0:%Y-%m-%d} ({WEEK[t0.weekday()]}) {t0:%H:%M:%S}")
    print(f" 검색 구간   {start:%m-%d %H:%M} ~ {end:%m-%d %H:%M}"
          + (f"  ⚠ 72h 초과 잘림: {truncated_from:%m-%d %H:%M} 이전 미수집" if truncated_from else ""))
    print(f" 실행 회차   run {run_id}")
    print("=" * 52)

    try:
        # 2) 수집 — 뉴스 + 보도자료
        keywords = col.build_keywords(cfg)
        collector = col.Collector(cfg)
        news_items = collector.collect_all(keywords, start, end)
        timer.lap("수집(네이버)", f"API {collector.api_calls}콜")
        press_items, press_health = prc.collect_press(start)
        timer.lap("수집(보도자료)")
        print(f"뉴스 {len(news_items)}건 / 보도자료 {len(press_items)}건 / "
              f"API {collector.api_calls}콜 / 키워드 {len(keywords)}개")
        for k, v in press_health.items():
            if not v.startswith("ok"):
                print(f"  ⚠ PR 어댑터 {k}: {v}")

        items = news_items + press_items
        # 회차 내 URL 완전중복 제거 (뉴스·PR 소스 간)
        seen, uniq = set(), []
        for it in items:
            if it["url_hash"] in seen:
                continue
            seen.add(it["url_hash"])
            uniq.append(it)
        items = uniq

        # 3) 1차 스크리닝 — 제목만으로 판정 (본문 추출 전, 비용 절감의 핵심)
        companies = flt.company_keywords(cfg)
        relevance = flt.relevance_keywords(cfg)
        for it in items:
            if (it.get("search_keyword") or "").startswith("[PR]"):
                it["excluded"] = 0          # 보도자료는 1차 스크리닝 면제
                continue
            flt.prescreen(it, cfg, companies, relevance)
        survivors = [it for it in items if not it.get("excluded")]
        print(f"1차 스크리닝: {len(items)}건 → {len(survivors)}건 통과")
        timer.lap("1차 스크리닝")
        if not survivors:
            print("  ⚠ 통과 0건 — 필터가 과하게 걸러냈을 수 있음")

        # 4) 본문 추출 (통과분만, PR 중 본문 동봉 어댑터는 스킵) — 병렬
        need_extract = []
        for it in survivors:
            if it.get("body"):
                it["extract_ok"], it["extract_fail_reason"] = 1, None
            else:
                need_extract.append(it)
        if need_extract:
            ext.extract_many(need_extract, workers=24)
        for it in items:
            it.setdefault("extract_ok", 0)
            it.setdefault("extract_fail_reason", None)
        timer.lap("본문 추출", f"{len(need_extract)}건 시도, 실패 {sum(1 for it in need_extract if not it['extract_ok'])}건")

        # 5) 2차 필터 → 중복 → 분류
        for it in survivors:
            flt.apply_filters(it, cfg)
        ddp.dedup(conn, items, cfg)
        timer.lap("2차 필터·제목 중복")
        # 요약 전에 같은 사건을 미리 걸러 요약(LLM) 호출을 줄인다 — 요약 후에야 버려지던 기사가 하루 30건 안팎이었다
        pre = ddp.dedup_before_summary(items, cfg, conn)
        if pre["past"] or pre["batch"]:
            print(f"요약 전 중복 판정: 과거와 같은 사건 {pre['past']}건 + 묶음 내 중복 {pre['batch']}건 → 요약 생략")
        timer.lap("요약 전 중복 판정", f"요약 생략 {pre['past'] + pre['batch']}건")
        live = [it for it in items if not it.get("excluded")]
        print(f"2차 필터·중복제거: {len(survivors)}건 → {len(live)}건 반영")
        if survivors and not live:
            print("  ⚠ 전부 중복/무관 — 직전 회차와 같은 기사만 잡혔을 수 있음")
        cls_idx = cls.build_index(cfg)
        for it in live:
            cls.classify(it, cfg, cls_idx)
        timer.lap("분류")
        # 검토·요약·중복제거·저장을 청크 단위로 묶어 처리한다.
        #   예전엔 review_many/summarize/dedup_by_summary/insert가 전부
        #   live 전체(수백 건)에 대해 한 번에 실행됐다. 타임아웃으로 중간에
        #   취소되면 맨 끝의 insert에 도달하지 못해 DB에 아무 것도 안 남았다
        #   (if: always()로 커밋 스텝은 살렸지만 커밋할 신규 행 자체가 없었음
        #    — 2026-08-21 실제 운영에서 확인된 문제).
        #   청크가 끝날 때마다 즉시 저장하므로, 다음 청크 처리 중 취소돼도
        #   이전 청크까지는 DB에 남는다.
        CHUNK = cfg.get("pipeline", {}).get("chunk_size", 40)
        total_live = len(live)
        ids = []
        final_live = []
        processed = 0
        excluded_by_review = 0
        cached = 0
        acc = {"wait": 0.0, "summ": 0.0, "n": 0}     # 검토 대기 / 요약 호출 시간·건수 (두 단계가 겹쳐 돌아 따로 잰다)
        SLOW_SUM = 60                                # 요약 한 건이 이 초를 넘으면 별도 표시

        for start in range(0, total_live, CHUNK):
            chunk = []
            # 검토(20b)를 뒤에서 앞서 진행하고, 통과한 기사부터 바로 요약(120b)한다.
            #   두 모델은 분당 토큰 한도가 따로라 검토 시간이 요약 시간에 가려진다.
            for it in _timed(rvw.review_ahead(live[start:start + CHUNK], cfg), acc):
                if it.get("excluded"):
                    excluded_by_review += 1
                    continue
                chunk.append(it)
                processed += 1
                hit = dbm.get_cached_summary(conn, it["url_hash"])
                if hit and hit["summary"]:
                    it["summary"] = hit["summary"]
                    it["summary_ok"] = 1
                    it["summary_fail_reason"] = None
                    cached += 1
                    print(f"  요약 {processed}/{total_live} CACHE: {it['title'][:40]}")
                    continue
                ts = time.monotonic()
                smr.summarize(it, cfg)
                dt = time.monotonic() - ts
                acc["summ"] += dt
                acc["n"] += 1
                mark = "OK" if it["summary_ok"] else "FAIL"
                print(f"  요약 {processed}/{total_live} {mark}: {it['title'][:40]}"
                      + (f"  ⏱ 느림 {_fmt(dt)}" if dt >= SLOW_SUM else ""))

            #   제목으로는 모르던 시상 기사 — 요약 첫 줄(핵심)이 수상이면 내린다. 중복 판정 전에 해야 대표로 안 뽑힌다.
            for it in chunk:
                if flt.award_summary(it.get("summary"), cfg):
                    it["excluded"] = 1
                    it["exclude_reason"] = "무관(시상)"
                    print(f"  시상 기사 제외(요약 기준): {it['title'][:40]}")
                elif flt.csr_summary(it.get("title", ""), it.get("summary"), cfg):
                    it["excluded"] = 1
                    it["exclude_reason"] = "무관(사회공헌)"
                    print(f"  봉사·기부 기사 제외(요약 기준): {it['title'][:40]}")
            chunk = [it for it in chunk if not it.get("excluded")]

            before_sum_dedup = len(chunk)
            ddp.dedup_by_summary(chunk, cfg, conn, prior=final_live)   # 같은 회차의 앞 청크도 대조 대상
            chunk = [it for it in chunk if not it.get("excluded")]
            if before_sum_dedup != len(chunk):
                print(f"  요약 기반 중복 제거: {before_sum_dedup}건 → {len(chunk)}건 (이 청크)")

            for it in chunk:
                row = {k: it.get(k) for k in (
                    "title", "norm_title", "press", "pub_date", "original_url", "naver_url",
                    "url_hash", "norm_title_hash", "body_hash", "body_fingerprint",
                    "fin_group", "subgroup", "company", "sector", "dig_ai", "matched_keywords",
                    "search_keyword", "summary", "extract_ok", "summary_ok",
                    "extract_fail_reason", "summary_fail_reason", "excluded", "exclude_reason")}
                row["run_id"] = run_id
                row["collected_at"] = dbm.now_kst().isoformat()
                ids.append(dbm.insert_article(conn, row))

            final_live.extend(chunk)
            print(f"  ↳ 청크 저장 완료: {min(start+CHUNK, total_live)}/{total_live} "
                  f"— 누적 반영 {len(ids)}건 (DB 커밋됨, 중단돼도 유지)")

        if excluded_by_review:
            print(f"검토 후: 에이전트가 {excluded_by_review}건 제외")
        if cached:
            print(f"  → 캐시 재사용 {cached}건 (Groq 호출 절약)")
        tok = smr.usage_report()
        if tok:
            print(f"  → 토큰 사용 {tok}")
        avg = f", 건당 평균 {_fmt(acc['summ'] / acc['n'])}" if acc["n"] else ""
        timer.lap("검토·요약·저장",
                  f"검토 기다림 {_fmt(acc['wait'])} · 요약 호출 {_fmt(acc['summ'])}({acc['n']}건{avg}) · 나머지 저장·중복")

        # 신규 요약이 끝난 뒤, 남은 쿼터로 이전 회차의 '한도 실패' 요약을 채운다.
        #   건별로 즉시 커밋하므로 아래 HTML 생성 직전의 rollback과 무관하다.
        bf_ok, _ = backfill.run(conn, cfg)
        timer.lap("요약 보충(한도 실패분)", f"{bf_ok}건 채움")
        try:
            backfill.retry_english(conn, cfg)       # 영문 기사 '환각' 폐기분을 새 검사로 1회 재시도
        except Exception as e:
            print(f"  ⚠ 영문 재요약 건너뜀: {e}")
        timer.lap("영문 재요약")
        #   본문 접속 실패로 요약이 비었던 기사도 다시 가져와 채운다 (일시적 실패가 대부분)
        rx_ok, _ = retry_extract.run(conn, cfg)
        timer.lap("본문 재추출", f"{rx_ok}건 성공")
        #   본문 오추출(날씨 위젯·다른 기사 소개문)로 틀린 요약이 저장된 기사를 새 추출기로 다시 처리한다
        try:
            rp_ok, _ = backfill.repair_wrong_body(conn, cfg)
        except Exception as e:
            rp_ok = 0
            print(f"  ⚠ 요약 복구 건너뜀: {e}")
        timer.lap("요약 복구(본문 오추출분)", f"{rp_ok}건 복구")
        #   '(w/없음)'처럼 협력사가 없는데 붙은 표기를 이미 저장된 요약에서도 지운다(새 요약은 검증 단계에서 지운다)
        try:
            cp = backfill.clean_empty_partner(conn)
            if cp:
                print(f"  빈 협력사 표기 '(w/없음)' 정리: {cp}건")
        except Exception as e:
            print(f"  ⚠ 협력사 표기 정리 건너뜀: {e}")

        #   화면에 이미 올라간 시상 기사를 한 번 내린다 (설정 filters.award_cleanup 라벨당 1회).
        #   같은 사건 일괄 정리보다 먼저 — 시상 기사가 대표로 뽑히지 않게.
        try:
            aw = ddp.run_award_cleanup_once(conn, cfg)
            if aw is not None:
                print(f"화면의 시상 기사 정리: {aw}건 내림")
        except Exception as e:
            print(f"  ⚠ 시상 기사 정리 건너뜀(다음 실행에서 다시 시도): {e}")

        #   넓힌 인사·증권사 리포트 규칙에 걸리는 기존 화면 기사를 한 번 내린다 (설정 filters.rule_cleanup 라벨당 1회).
        try:
            rc = ddp.run_rule_cleanup_once(conn, cfg)
            if rc is not None:
                print(f"화면의 규칙 정리(인사·리포트·봉사·전략산업): {rc}건 내림")
        except Exception as e:
            print(f"  ⚠ 인사·리포트 기사 정리 건너뜀(다음 실행에서 다시 시도): {e}")

        #   화면에 이미 올라간 같은 사건 기사를 한 번에 정리한다 (설정 dedup.bulk_cleanup 라벨당 1회).
        try:
            bk = ddp.run_bulk_once(conn, cfg)
            if bk:
                print(f"화면의 같은 사건 기사 일괄 정리: {bk['note']}")
                if bk["aborted"]:
                    print("  ⚠ 안전 상한을 넘어 아무것도 내리지 않았다 — dedup.bulk_cleanup_max_ratio와 묶음을 점검할 것")
            timer.lap("같은 사건 일괄 정리", (bk or {}).get("note", "해당 없음"))
        except Exception as e:
            print(f"  ⚠ 같은 사건 일괄 정리 건너뜀(다음 실행에서 다시 시도): {e}")

        live = final_live  # 이후 통계·HTML 코드는 최종 생존 리스트를 그대로 사용 (기존과 동일)

        # 제외 목록은 이번 회차분을 메모리에서 HTML로 바로 전달하므로
        # "조용히 사라지지 않는다"는 원칙은 그대로 유지됨.
        # 제외분은 경량 로그로 남긴다 (본문·요약 제외 → 용량 부담 없음).
        #   회차 하나가 아니라 기간 전체로 추적 가능해야 과도 필터링을 잡아낸다.
        n_ex = dbm.log_excluded(conn, run_id, items)
        if n_ex:
            print(f"  제외 로그 {n_ex}건 기록")

        dbm.update_run_stats(
            conn, run_id,
            api_calls=collector.api_calls, keywords_used=len(keywords),
            raw_collected=len(items),
            cutoff_keywords=", ".join(collector.cutoff_keywords) or None)

        # 9) HTML 생성 (성공해야만 다음 단계)
        # 제외 사유별 집계 — 어느 단계에서 걸렀는지 한눈에 보이도록
        from collections import Counter
        reason_counts = Counter(
            (it.get("exclude_reason") or "기타").split("(")[0]
            for it in items if it.get("excluded"))

        stats = {
            "generated_at": f"{dbm.now_kst():%Y-%m-%d %H:%M}",
            "raw": len(items), "final": len(ids),
            "excluded": len(items) - len(ids),
            "api_calls": collector.api_calls,
            "screened": len(survivors),          # 1차 스크리닝 통과
            "deduped": len(live),                # 중복 제거 후 남은 수
            # 추출·요약 실패는 '추출을 시도한 모수' 기준이라야 의미가 있다
            "extract_fail": sum(1 for it in survivors if not it["extract_ok"]),
            "summary_fail": sum(1 for it in live if not it["summary_ok"]),
            "exclude_reasons": dict(reason_counts.most_common(6)),
            "cutoff_keywords": ", ".join(collector.cutoff_keywords),
            "truncated_from": truncated_from.isoformat() if truncated_from else None,
            "press_health": press_health,
        }
        # delivered 예정분을 아카이브에 포함시키기 위해 임시 delivered 마킹 없이
        # 이번 회차분 + 기존 delivered를 함께 렌더링
        conn.execute("UPDATE articles SET delivered=1 WHERE id IN (%s)" %
                     ",".join("?" * len(ids)), ids) if ids else None
        rows = dbm.get_archive_articles(conn, cfg["db"]["retention_days"])
        conn.rollback()  # 임시 마킹 취소 — 실제 delivered는 HTML 성공 후 커밋
        # 제외 목록: 메모리에서 직접 구성 (DB 저장 안 함)
        excluded_rows = [
            {"title": it.get("title"), "press": it.get("press"),
             "pub_date": it.get("pub_date"), "exclude_reason": it.get("exclude_reason")}
            for it in items if it.get("excluded")
        ] + list(ddp.LATE_DROPPED)      # 요약이 나중에 채워진 뒤 같은 사건으로 판정돼 내려간 기사
        # 1차 통과분의 최종 행방 — 중복 제거가 타당했는지 검수용
        screened_rows = [
            {"title": it.get("title"), "press": it.get("press"),
             "company": it.get("company"), "pub_date": it.get("pub_date"),
             "naver_url": it.get("naver_url") or it.get("original_url"),
             "excluded": it.get("excluded"),
             "exclude_reason": it.get("exclude_reason"),
             "dup_members": it.get("_dup_members") or [],
             "dup_ref": it.get("_dup_ref"),
             "dup_ref_company": it.get("_dup_ref_company"),
             "dup_ref_date": it.get("_dup_ref_date"),
             "dup_ref_url": it.get("_dup_ref_url")}
            for it in survivors
        ]
        history = dbm.get_run_history(conn, cfg["db"]["retention_days"])
        try:
            # 언론사 이름: 새로 나온 매체만 회차당 몇 건 조회해 outlets.json에 더한다 (LLM 토큰 없음)
            omap = outlets.refresh(conn, rows, limit=cfg["html"].get("outlet_lookups_per_run", 40))
        except Exception as e:
            print(f"  ⚠ 언론사 이름 조회 실패 — 건너뜀: {e}")
            omap = outlets.load()
        timer.lap("언론사 이름 조회")
        try:
            sim_map = similar.build(conn, rows, omap)   # 카드별 '비슷한 기사' (실패해도 렌더링은 계속)
        except Exception as e:
            print(f"  ⚠ 비슷한 기사 목록 생성 실패 — 건너뜀: {e}")
            sim_map = {}
        timer.lap("비슷한 기사 목록")
        out = htm.render(rows, stats, excluded_rows, cfg["html"]["output_file"], history,
                         cfg.get("github"), screened_rows, similar=sim_map, omap=omap)
        print(f"HTML 생성: {out}")
        timer.lap("HTML 생성")

        # 10) delivered 트랜잭션 (HTML rename 성공 후에만)
        dbm.commit_delivered(conn, run_id, ids)
        t1 = dbm.now_kst()
        el = int((t1 - t0).total_seconds())
        ok = sum(1 for it in live if it.get("summary_ok"))
        print("=" * 52)
        timer.report()
        print("-" * 52)
        print(f" 완료 시각   {t1:%Y-%m-%d %H:%M:%S}   (소요 {el//60}분 {el%60}초)")
        print(f" 반영 {len(ids)}건 / 제외 {len(items) - len(ids)}건"
              f"  ·  요약 성공 {ok}/{len(live)}"
              + (f" (캐시 {cached})" if cached else ""))
        print(f" 결과 보기   open {cfg['html']['output_file']}")
        print("=" * 52)

    except Exception:
        dbm.fail_run(conn, run_id)
        raise


if __name__ == "__main__":
    os.makedirs("output", exist_ok=True)
    main()
