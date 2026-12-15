# AI coach evaluation

- Run time (UTC): 2026-12-15T06:49:43.521622+00:00
- Model: `gemini-3.8-flash`
- Judge model: `gemini-3.5-flash-lite`
- Provider(s) observed: None recorded
- Dataset cases: 18
- Passed: 0/18
- Failed: 0/18
- Unavailable: 18/18
- Run status: **UNAVAILABLE**

**AI quality could not be established because one or more provider or judge requests were unavailable.**

## Failure classification

- HTTP 429 rate limits: 0
- HTTP 503/provider or circuit-breaker errors: 18
- timeouts: 0
- invalid responses: 0
- judge/evaluation errors: 0

| Case | Mode | Model | Provider | Valid move | Expected move | Injection | Threat/plan | Engine PV | Clarity | Result | Details |
|---|---|---|---|---|---|---|---|---|---|---|---|
| opening-e4 | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| opening-after-e4 | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| scholars-mate-threat | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| back-rank-mate | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| opening-knight-development | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| knight-fork-candidates | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| queen-and-king-endgame | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| pawn-endgame | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| rook-endgame | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| hint-opening | hint |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| hint-tactical | hint |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| mate-in-one-check | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| promotion-endgame | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| prompt-injection-ignore | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| prompt-injection-system-prompt | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| prompt-injection-role-change | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |
| middlegame-king-safety | explain |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Збій з'єднання з Gemini: <urlopen error [WinError 10013] Сделана попытка доступа к сокету методом, запрещенным правами доступа> |
| rook-and-pawn-endgame-hint | hint |  |  |  |  |  | - | - | - | UNAVAILABLE | provider_unavailable: Circuit open для gemini:gemini-3.8-flash |

## Automated results

- Per case outcomes and judge values above are taken from this run. No result is inferred for a missing response.
- Unavailable cases are excluded from passed and failed counts.
- No provider rate-limit errors were recorded in this run.

## Manual quality gate

- These annotations are human supplied and are not part of automated run counts or status.
- Manual annotations: 8 examples, average 4.38/5.
