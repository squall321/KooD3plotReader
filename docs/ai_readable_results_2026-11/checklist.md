# AI 가 이해하는 결과 — 체크리스트

## 0. 정하기
- [x] 브리프 언어 · 서술 생성 방식 · MCP 노출 범위 — 권장안(사용자 「ㄱㄱ」 11-28). 평가 LLM · DynaForge 계약은 P6 · P7 때

## P1. 런 브리프(deep)
- [x] 브리프 스키마 `koo.brief` 판 1 — run · key · parts · events · quality · figures · definitions · source
- [x] 시험 먼저 — `tests/test_brief.py` 6개
- [x] 생성기 `koo_deep_report/brief.py` · deep 단일 · 배치에 연결
- [x] 실덱 넷(Test_006 · ElasticBeam · DynaAnalysis · erode7) 생성 · 대조 — 437곳 어긋남 0, md 2.7~5.4 KB

## P2. 품질 장부
- [x] 품질 코드 표 `quality-codes.md`(Q-UNMEASURED · Q-UNIT · Q-TERM · Q-NO-LIMIT · Q-ERODED · Q-SOLVER) — Q-NAN 은 다음
- [x] Q-TRUNC — 피크 값은 있는데 요소 번호가 없을 때 사유(잘린 시계열 = 옛 analysis_result.json, 그 밖 Q-UNMEASURED) · 261b7df
- [x] deep 해석 품질(impact solver_quality → Q-SOLVER) · 침식 통계(분석기 `metadata.erosion` → Q-ERODED)
- [x] Q-SOLVER 넓히기 — binout glstat 대체(audit_cycles 1f98e45), 판정 불가도 사유와 함께(4e084bc), 정지 시작 런 거짓 FAIL 고침(6abe86c), 브리프 JSON 엄격(NaN → None)
- [ ] Q-NAN — 크기로 「비정상」 을 가르는 건 임계값 발명이라 보류(사용자 결정 거리). NaN · inf 는 이미 None 으로

## P3. 사건 · 시계열
- [x] 사건 첫 묶음 — 첫 접촉 맞물림(first_engage) · 접촉력 최대 · 침식 시작, 묶음 접촉(TIED · SPOTWELD) 제외, 정의는 사건 있을 때만 · 261b7df
- [x] 접촉 계측 interfaces[].keyword(8f2c7e6) · 길에 본 결함 binout 범례 이름 밀림(dc0ee05)
- [x] 실덱 대조 — Test_Impact_A 두 런(힘 없음 · 있음), 키워드 27개 · 사건을 독립 계산과 대조 어긋남 0(`.work/defect_sweep/brief/imp_contact.py`)
- [x] 피크 보존 솎기 — 응력 상위 세 파트 σ_vm 최대 26점 이하(series, 8b8d0f6), 꾸러미 check_brief 가 점마다 원장 대조
- [x] 에너지 이상 사건 · 반발 — solver_quality glstat_events · cycles_events(4b89db2, _audit 밖이라 impact 골든 그대로), 브리프 사건 energy_drift_warn · energy_drift_fail(총에너지 표류가 2 · 5 % 를 처음 넘은 시각) · ke_minimum(운동 에너지 최저 — 최대 변형 · 반발 시작, impact_visible 일 때만)(d12bfec). Test_Impact_A 075531 독립 계산과 같음(warn 9.99896e-06 · fail 1.49984e-05 · KE 최저 3.99958e-05 비 0.036)

## P4. 캠페인 브리프
- [x] 설계 — report.json 에서만 파생(sha256), 온톨로지처럼 `brief_campaign.beside(kind, json_path, html_path)` 로 HTML 곁 <줄기>.brief.json · .md, 크기는 런 수와 무관(분포 · 상위 N · 품질 코드별 런 수 + 런 키 일부) — a9 에 알림(12-03)
- [x] impact 어댑터(98b0c6d) · impact CLI 호출 한 줄(1911b24) — 시험 여덟, Test_Impact_A 독립 대조 31곳 0 · md 6.3 KB
- [x] 길에 본 결함 — impact 항복 초과 소견이 가속도 최대 위치의 응력만 보던 것(9b2b29a), report.json 에 판정 yield_exceedances(8429815)
- [x] impact 견본 a9 검토 반영(d7ce0e7) — 공통 꼬리표 절 머리 한 번, 노이즈 런 절반 넘으면 전체 줄에 적음
- [x] sphere 어댑터(c2524a6) — 분담: 어댑터는 여기, sphere __main__ 한 줄 · 실자료 검토는 a9. Test_006(1,144런 옛 형식) 독립 대조 11곳 0
- [x] a9 검토 반영(0583c29) — 옛 ε_p 는 무결성 수선 전 빌드의 잘못된 값(a9 세 출처 대조) → 빼고 Q-LEGACY, 소견 다섯까지, 낙하 변위 정의
- [x] sphere __main__ 의 beside 한 줄 — a9 7631df6(push 완료, Test_006 재생성으로 확인)
- [x] Q-LEGACY 탐지 넓힘(26c31de) — 별칭은 --from-json 이 옛 자료에도 단다(a9 발견), tool_builds 도 있어야 ε_p 를 믿는다
- [x] impact 항복 판정 값 일치(b2ef009 · 95428b4) — --yield-stress 덮어쓰기면 report.json 판정이 재료 카드 값으로 셈되던 것, yield_stress_used
- [x] Q-NO-PLASTIC(사용자 「ㄱㄱ」 12-03) — 파서 has_plasticity 삼값(e97c189), deep 파트 요약 · result.json 사유 · 브리프(a305913), impact 적재기 · report.json(9046ad4),
      캠페인 브리프 impact · sphere(a0837ec). 실데이터 erode7(24 탄성 전부 뺌) · airbag(소성 25 남고 탄성 35 뺌) · Test_Impact_A(625쌍 전부 뺌)
- [ ] sphere report.json parts[pid].plastic · strain_min — a9 사용자 승인 대기(브리프는 키가 있을 때만 쓴다)
- [x] push 80e6464..20fbd5d(사용자 승인 12-04, a9 문서 셋 포함)
- [x] v59 꾸러미 /data/koopark/Post_v59 — v58 기준 · 로컬 예행 어긋남 0(12-04). 예행에서 찾아 고침: impact 「Global peaks」 ε=0.0000 0 위장(d73d650),
      비교기의 손수 덱 파싱 거짓 양성(*MAT_ADD_EROSION) → 덱 읽기는 제품 파서, 판정 규칙만 독립(a9 제안)
- [x] v59 push 20fbd5d..7732fc5(사용자 승인 12-04, a9 노트 포함) · pykoocae-53 에 굽기 요청
- [x] v59 배포 확인 — 헤드 SIF(7732fc5, fd650984…) `v59_head` 어긋남 0 · 로컬 예행과 같음(12-04). pykoocae 판정 · Drive · 메일 끝
- [x] MCP 소비 확인(포털 · pykoocae 지적) — koo_brief 응답에 탄성 파트 ε_p null + Q-NO-PLASTIC(part_ids) → smarttwinmcp-c8 에 알림
- [ ] 다음 묶음(v60 감) — 브리프 ε_p 값 칸에 reason(cbd248a, 로컬) · P3 사건 · P4 federate — v60 꾸러미 항목
- [x] 캠페인 브리프 이름 <줄기>.campaign_brief.*(82cc3b7) — sphere report.html 곁 런 브리프 이름과 충돌, brief_query 는 런 브리프만
- [x] MCP 도구 셋 — smarttwinmcp-c8 이 KooSlurm b9afc047 로 올림(result_brief · result_query · result_compare, 잡 소유 확인 · realpath 가둠)
- [x] v58 꾸러미 /data/koopark/Post_v58 — v57 기준 · 로컬 예행 어긋남 0 → 사용자 승인 → push f44f44b..80e6464(a9 셋 포함) → pykoocae-53 에 굽기 요청(12-03)
- [x] v58 배포 확인 — 헤드 SIF(80e6464, 7ee70d82…) `v58_head` 어긋남 0 · 로컬 예행과 같음(12-03). pykoocae 판정 · Drive · 메일 끝. 꾸러미 고침 — cmp 4절이 SIF INFO 줄 대신 결과 줄을 읽게(pykoocae 지적)
- [x] impact HTML(payload · js) 안전율이 --yield-stress 덮어쓰기를 모르던 것 — yields_for_judgment 하나로(b32a9b4, 로컬 · 다음 묶음). 골든은 js 39자 차이만 확인 뒤 다시 기록
- [x] federate 어댑터(ba4936f) · CLI 곁 파일(58250d3) — 리비전별 참피크(미판정 셀이면 표시) · 셀 Δ(HTML 요약 규칙) · 악화한 셀 · 파트(기준 순위) · 거동 전이 · 소견 변화,
      품질 Q-GATED + 엔진 경고 전부(Q-UNIT · Q-LEGACY · Q-COMPARE, ERROR 는 md 맨 위). 출처는 HTML sha256(+ --json). 시험 열, 실데이터 Test_006 · Test_Impact_A
- [x] 길에 본 federate 결함 — 중복 입력을 경로 문자열만 봐 하드 링크를 놓침(99d7371, Test_006 6deg_radioss 가 LS-DYNA 판의 하드 링크),
      옛 빌드 sphere ε_p 를 그대로 비교(03d47fc, metric e 참피크 123.3), worst_g · worst_s 0 위장(158eea7),
      다른 파일에 담긴 같은 해석(b81b3a0 identical_values — a9 지적: 6deg_radioss 는 런 산출까지 하드 링크)
- [ ] sphere parts[pid].plastic · strain_min 이 생기면 federate sphere 어댑터도 그 파트 ε_p 를 비울지 — a9 키가 실린 뒤(브리프는 이미 쓴다)
- [x] v60 꾸러미 /data/koopark/Post_v60 — v59 헤드(7732fc5) 기준 · 로컬 예행(eeab199) 어긋남 0 · 62곳(12-12). 브리프 ε_p reason · glstat 사건(독립 계산) ·
      federate 결함 넷 · federate 브리프 · sphere CLI 절. 예행에서 고친 것 — KE 최저 t = 0(eeab199), 비교기 쪽 실수 둘(erode7 glstat 없음 · 판 각인)
- [x] v60 push 7732fc5..7b5e6ff(사용자 승인 12-12, a9 문서 둘 c438c86 · 0a6c0e1 포함) · pykoocae-53 에 굽기 요청
- [x] v60 배포 확인 — 헤드 SIF(7b5e6ff, 34661c79…) `v60_head` 어긋남 0 · 71곳 · 로컬 예행과 같음(12-12). pykoocae 판정 71곳 0 · 헤드 교체 04:04 · Drive · 메일 끝
- [x] MCP 소비 — smarttwinmcp-c8 이 result_query · result_compare 를 읽기 전용으로 직접 노출(KooSlurm d8786709). 그쪽이 본 reason 없는 ε_p 칸은
      v59 가 쓴 브리프였다 — v60 산출(Post_v60/v60_head/deep_e7)에서 헤드 SIF koo_brief 가 reason 을 그대로 내는 것을 확인해 알림

## P5. 질의 창구
- [x] 읽기 전용 질의 `python3 -m koo_deep_report.brief_query` — show · parts · part · series · events · compare · worst(12ba392), 시험 여섯 · 실폴더 넷
- [x] SmartTwinMCP 도구 셋 제안서 `mcp-tools-proposal.md`(420422e) → smarttwinmcp-c8 에 알림(12-03, 정본은 KooSlurm dashboard/smarttwin_mcp — 그 세션이 관리)
- [x] SIF 명령 이름 `koo_brief` — scripts/build_module.sh 래퍼(koo_ontology 꼴) · def %help · %test(0471b3b, 로컬 — v58 감). 래퍼 블록만 떼어 만든 래퍼로 --help · parts · 없는 파트 rc 2 확인
- [x] v57 헤드 SIF(f44f44b) 안에서 `python3 -m koo_deep_report.brief_query` — parts · part · series · events · worst rc 0, 없는 파트 rc 2 → smarttwinmcp-c8 에 알림(12-03)
- [x] smarttwinmcp-c8 답 — 그쪽이 올림(KooSlurm b9afc047 — result_brief · result_query · result_compare)

## P6. 평가(사용자 결정 12-12 — 질문 세트 · 채점기 먼저, LLM 은 갈아 끼우는 자리로 두고 고르는 것은 다음)
- [x] 설계 — 질문 종류 · 정답을 원장에서 뽑는 규칙 · 답 꼴(JSON) · 채점 규칙(수치 허용 오차 · 없는 값 · 지어낸 답)(08c5fb6)
- [x] 질문 생성기 — 런 result.json(4b52e4c) · 캠페인 impact · sphere report.json · federate 비교 JSON(ea2dc3a), 결정적 · 시험 먼저
- [x] 채점기 — 판정 다섯(correct · wrong · hallucinated · abstained · unit_mismatch), 정답률 · 수치 정확도 · 지어낸 답 · 모른다 비율
- [x] 브리프 덮음 — 브리프(+ 질의 도구)만 읽는 결정적 답안기 · md 덮음 검사(4b2e487)
- [x] 실폴더 — v60 헤드 산출: JSON 덮음 deep 셋 · impact 둘 · sphere · federate 셋 모두 100 %, md 덮음 airbag 19/20(60파트 중 md 표 밖 파트 하나) 밖 100 %.
      실폴더에서 고친 것 — federate 이름표 공백(답안기), 판정 못 한 해석 품질의 정답(질문 문장과 md 와 엇갈림)
- [x] v61 꾸러미 /data/koopark/Post_v61 — v60 헤드 기준 · 로컬 예행(78950dd) 어긋남 0 · 45곳(12-12). 기존 산출 v60 그대로, P6 평가 덮음 기대값
- [x] v61 push 7b5e6ff..78950dd(사용자 승인 12-12 — 승인 뒤 더한 실행기 9de9ff9 · 문서 78950dd 포함, 예행이 덮음) · pykoocae-53 굽기 요청
- [x] v61 배포 확인 — 헤드 SIF(78950dd, 71eed82f…) `v61_head` 어긋남 0 · 57곳 · 로컬 예행과 같음(12-12). pykoocae 판정 0 · 헤드 교체 23:20 · Drive · 메일 끝
- [x] LLM 고르기 — 사용자 결정(12-12): 사내 모델, OpenAI 호환 API
- [x] 실행기 `brief_eval ask`(9de9ff9) — 브리프 + 질문(정답 없이) → /chat/completions → 답 JSON → score. 가짜 서버로 시험
- [x] NaN · 무한대 답 — 맞음으로 채점하지 않고(a45989e), 산출은 엄격한 JSON(325ebdb). push 12-22, SIF 는 다음 굽기
- [x] v62 꾸러미 /data/koopark/Post_v62 — v61 헤드 기준선 · 로컬 예행(3d0bbe5) 어긋남 0 · 132곳(12-22). 바뀌는 것 둘(비유한 답 채점 · 어휘 0.6)만 새 절로
- [x] v62 배포 확인 — 헤드 SIF(ff15d2f, a29dca30…) `v62_head` 어긋남 0 · 156곳 · 로컬 예행과 같음(12-23). pyKooCAE 판정 0 · 헤드 교체 · Drive · 메일 끝
- [ ] 사내 모델 주소 · 모델 이름 · 토큰 환경 변수 이름 — 사용자에게 받기. 받으면 md 만 준 문답부터 실덱 아홉으로, 도구 호출을 지원하면 질의 도구 쥐여 준 문답도

## P7. 연동(사용자 결정 12-12 — 계약 밖 사이드카)
- [x] 브리프 읽는 규칙 문서 `brief-consumption.md`(파일 · 판 · 키 · 없는 값 · 품질 코드 · 단위 · 찾는 법 · 질의) → 포털(hwaxportal-71)에 알림(12-12)
- [ ] DynaForge 반입은 그쪽이 원하는 날 다시 정한다(지금은 계약에 넣지 않는다)
