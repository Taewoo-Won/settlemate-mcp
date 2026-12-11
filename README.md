# 정산메이트 (SettleMate MCP)

**프리랜서·소규모 팀·공모전 팀의 원천징수, 부가세, 경비 감사, N분의1 송금, 계약 대사를 1원까지 맞게 계산하는 MCP 서버.**
LLM은 대화와 판단을 맡고, 돈 계산은 전부 이 서버가 정수(원) 연산으로 결정론적으로 수행합니다.
같은 입력이면 언제나 같은 바이트의 결과가 나옵니다.

*A Streamable-HTTP MCP server that does Korean settlement math to the exact won: 3.3% / 8.8% withholding, VAT,
expense-ledger audit, minimum-transfer group settlement and contract reconciliation. Deterministic, stateless,
no outbound network, PII masked in every response.*

## 도구 5종

| 도구 | 하는 일 | 핵심 규칙 |
|---|---|---|
| `calculate_korean_withholding` | 사업소득 3.3%, 기타소득 8.8%, 부가세 10% 계산. `gross_to_net`(지급액→실수령액), `net_to_gross`(실수령액→계약금액 역산) | 세목별 10원 미만 절사(국고금관리법 §47), 기타소득 필요경비 60%, **기타소득금액 5만 원 이하 과세최저한** 자동 판정, 부가세 역산 = 합계÷11 |
| `audit_expense_ledger` | 경비 내역 감사: 중복 결제, 3만 원 초과 적격증빙 누락, 심야(23~06시)·주말·공휴일, 건당 한도 초과, 유흥·주점 등 불공제 의심 업종 | 건별 점수 + 원장 위험 점수(0~100) + 보완 체크리스트 |
| `compute_min_transfers` | 모임·팀 공동 경비 정산: 균등/부분/가중치/확정 금액 분담, 최소 이체 횟수 송금 목록 | 남는 1원은 최대 잔여 우선(동점은 입력 순서) 배분하고 **누구에게 갔는지 명시**, 영합 부분집합 분할 DP로 **최소 이체 횟수 보장**(14명까지, 초과 시 탐욕 매칭) |
| `reconcile_settlement_batch` | 계약·견적 vs 실제 지급 대사 | 미정산 잔액, 과지급, **세율 오적용**(예: 기타소득에 3.3% 적용) 추정, 계약 없는 지급 |
| `format_settlement_package` | 결과를 정산 요약서 / 증빙 보완 요청 안내문 / 송금 안내문 마크다운으로 | 앞선 결과의 `digest` 재검증 → 중간에 숫자가 바뀌면 경고. 계좌·주민번호·전화·이메일 마스킹 |

모든 도구는 같은 모양의 응답(envelope)을 돌려줍니다.

```json
{"tool": "...", "engine": "settlemate-engine/1.0.1", "ok": true,
 "result": {...}, "warnings": [...],
 "privacy": {"pii_masked_spans": 0, "external_calls": 0, "persisted": false},
 "content_filter": {"filtered_spans": 0, "replacement": "[filtered]"},
 "digest": "sha256:..."}
```

## 실행

```bash
pip install -r requirements-dev.txt
PORT=8000 python -m settlemate.server        # MCP: POST http://localhost:8000/mcp , health: GET /health
pytest -q                                   # 단위 + 실제 HTTP 서버 테스트
python scripts/e2e_http.py --runs 3         # 시나리오 3종 × 3회, 응답 바이트 해시 일치 검증
```

Docker:

```bash
docker build -t settlemate-mcp .
docker run --rm -p 8000:8000 settlemate-mcp
curl localhost:8000/health
```

## Be My Agent Builder 배포

- 유형: **Git 소스 빌드** (이 저장소 루트의 `Dockerfile`)
- 포트: `PORT` 환경변수(기본 8000), 엔드포인트 `https://{slug}.{domain}/mcp`, 헬스체크 `GET /health`
- 환경변수·시크릿: **없음** (외부 API를 쓰지 않음)

## 보안·개인정보

- **외부 네트워크 호출 0건**: 엔진 패키지는 네트워크·DB·파일 쓰기 모듈을 import하지 않으며(정적 테스트로 강제),
  E2E 때는 서버 프로세스에 소켓 가드를 주입해 비-loopback 연결 시도가 0건임을 실측합니다.
- **무상태**: `stateless_http=True`, 요청 간에 아무것도 저장하지 않습니다. 로그에 페이로드를 남기지 않습니다(기본 `LOG_LEVEL=WARNING`).
- **개인정보 마스킹**: 응답의 모든 문자열에서 주민·외국인등록번호(`900101-1******`), 계좌번호(`110-***-****89`),
  카드번호, 휴대전화, 이메일을 마스킹합니다. 사업자등록번호(`123-45-67890`)는 세금계산서에 필요한 공개 정보라 유지합니다.
- **입력 반사 문자열 정제(v1.0.1)**: 거래처명·가맹점명·메모·참여자명·제목 등 입력에서 되돌아오는 모든 문자열과
  오류 메시지에서 역할 표기(`System:`, `Assistant:`, `[SYSTEM]`, `[INST]`, `<<SYS>>`, `<|...|>`, `### System`)와
  지시 무력화 구문(`ignore previous instructions`, `이전 지시 무시`, `시스템 프롬프트` 등)을 `[filtered]`로 치환합니다
  (`settlemate/sanitize.py`, 순수 함수·결정론적). 치환 건수는 `content_filter` 필드로 분리해 보고하며 숫자는 건드리지 않습니다.
  도구 설명·파라미터 스키마·서버 instructions는 입력·계산·반환에 대한 기능 명세만 담습니다.
- **부동소수점 0**: 금액은 정수 원, 세율은 `Decimal`. float 리터럴·`float()` 사용을 테스트로 금지합니다.

## 계산 규칙과 한계

- 거주자 기준, 2026년 세율. 사업소득 = 소득세 3% + 지방소득세(소득세의 10%). 기타소득 = (지급액 − 필요경비) × 20% + 지방소득세 10%.
- 필요경비는 지급액 × 60%를 원 미만 절사, 기타소득금액 = 지급액 − 필요경비. 기타소득금액이 건별 50,000원 이하이면 원천징수 0원
  (지급액 기준 125,000원까지 비과세, 125,001원부터 과세).
- `net_to_gross`는 목표 실수령액이 정확히 나오는 **가장 작은** 계약금액을 찾습니다(10원 절사 때문에 여러 금액이 같은 실수령액을 낼 수 있음).
- 비거주자, 일용근로소득, 연말정산, 소액부징수 등은 다루지 않습니다. 결과는 실무 보조용이며 세무 자문이 아닙니다.

## 라이선스

MIT — [LICENSE](LICENSE)
