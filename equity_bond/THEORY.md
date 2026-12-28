# 버핏식 채권형 주식: 이론과 규칙

## 출처별 핵심
| 출처 | 내용 | 규칙 반영 |
|---|---|---|
| [버핏, Fortune 1977](https://fortune.com/2011/06/12/buffett-how-inflation-swindles-the-equity-investor-fortune-classics-1977/) | 주식은 ROE(당시 약 12%)를 쿠폰으로 주는 'equity bond'. 쿠폰 일부는 회사가 유보해 재투자 | ROE를 쿠폰으로 사용 |
| [1987년 기준의 2차 인용](https://www.moomoo.com/us/learn/oracle-of-omaha-warren-buffett-roe-20-is-preferable) | 10년 평균 ROE 20% 초과, 어느 해도 15% 미만 없음 | 엄격 규칙(strict) |
| [Equity bond 해설](https://finmasters.com/warren-buffett-equity-bond-method/) | 지속적 경쟁우위 + 세전이익수익률을 국채와 비교. 코카콜라 초기 세전수익률 10.7% | 국채 대비 초과폭, 세전수익률 표시 |
| [서준식, 다시 쓰는 주식 투자 교과서](https://m.yes24.com/goods/detail/66889829) | 주식을 10년 만기 복리채권으로 가정 | 기대수익률 공식 |
| [Buffett's Alpha](https://www.nber.org/papers/w19681) | 버핏 성과는 싸고 안전하고 우량한 주식 + 약 1.7배 레버리지로 대부분 설명 | 저부채·ROE 안정성 |

공식은 책 원문이 아니라 [제3자 구현 기록](https://github.com/lifeisgreathehe-cyber/kcosmetics-dashboard/pull/262)에서 확인했다.
저자도 버핏이 산정 방식을 구체적으로 밝힌 적이 없다고 적는다.

## 공식
- 10년 후 순자산 = 순자산 × (1+ROE)^10
- 기대수익률 = (10년 후 순자산 / 시가총액)^(1/10) − 1 = (1+ROE) × PBR^(−1/10) − 1
- 최대 매수 PBR = ((1+ROE) / (1+목표수익률))^10

## 가정의 약점
- 이익 전액이 같은 ROE로 재투자되고 10년 뒤 PBR 1에 판다고 가정한다.
- 자사주 매입으로 자본이 줄면 ROE와 PBR이 함께 부풀어, 추정용 ROE를 25%로 제한했다.
- ROE 기준, 부채 5년, 변동성 6%p, 허들 10%, 국채+4%p는 구현자가 정한 값이다.
