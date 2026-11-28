# AI 가 이해하는 결과 — 체크리스트

## 0. 정하기
- [x] 브리프 언어 · 서술 생성 방식 · MCP 노출 범위 — 권장안(사용자 「ㄱㄱ」 11-28). 평가 LLM · DynaForge 계약은 P6 · P7 때

## P1. 런 브리프(deep)
- [x] 브리프 스키마 `koo.brief` 판 1 — run · key · parts · events · quality · figures · definitions · source
- [x] 시험 먼저 — `tests/test_brief.py` 6개
- [x] 생성기 `koo_deep_report/brief.py` · deep 단일 · 배치에 연결
- [x] 실덱 넷(Test_006 · ElasticBeam · DynaAnalysis · erode7) 생성 · 대조 — 437곳 어긋남 0, md 2.7~5.4 KB

## P2. 품질 장부
- [x] 품질 코드 표 `quality-codes.md`(Q-UNMEASURED · Q-UNIT · Q-TERM · Q-NO-LIMIT · Q-ERODED · Q-SOLVER) — Q-NAN · Q-TRUNC 는 다음
- [x] deep 해석 품질(impact solver_quality → Q-SOLVER) · 침식 통계(분석기 `metadata.erosion` → Q-ERODED)

## P3. 사건 · 시계열
- [ ] 사건 목록(첫 접촉 · 피크 · 침식 · 에너지 이상) · 피크 보존 솎기

## P4. 캠페인 브리프
- [ ] sphere · impact · federate 캠페인 한 장 · 런 키로 내려가기

## P5. 질의 창구
- [ ] `koo_brief` CLI(읽기 전용) · SmartTwinMCP 도구 삼종

## P6. 평가
- [ ] 골든 질문 세트(원장에서 기계로) · 정답률 · 지어낸 답 비율 · 판마다 회귀

## P7. 연동
- [ ] DynaForge 반입 검토 요청 · 포털 문서
