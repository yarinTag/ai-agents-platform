# תוכנית מימוש מקיפה — AI Regression Platform

תאריך תכנון: 25.12.2026. התוכנית מיועדת ל־AI Agents Platform, ומשלבת בדיקות תוכנה, בדיקות סוכני AI, הערכת Workflows ואוטומציה מבוקרת של מחזור התיקון.

## 1. מטרות מוצר והיקף

המוצר יאפשר לצוותי פיתוח, QA, אבטחה ולמנהלי מחלקות להגדיר בדיקות חוזרות, להפעיל אותן על גרסאות ועל סביבות מורשות, להשוות לתוצאות בסיס, לזהות רגרסיות, לנתח כשלים ולהפיק החלטת שחרור שניתן לבקר.

| יכולת | יעד |
| --- | --- |
| Functional ו־Integration | Assertions דטרמיניסטיים על התנהגות וממשקים |
| API ו־Database | חוזי API, הרשאות, schema, מיגרציות ועקביות |
| UI ו־Visual | Playwright, מסלולי משתמש ותמונות השוואה |
| Performance | latency, throughput, resources ו־thresholds |
| Security | גישה בין tenants, scope, revocation וחשיפת מידע |
| AI Agent | דיוק, כלי MCP, JSON schema, עלות, latency, המשך שיחה |
| Workflow | DAG, תנאים, תזמון, אישורים, retries וניקוי |
| Impact-Based Regression | מיפוי שינויי repository לבדיקות, עם fallback מלא במקרה של אי־ודאות |
| Agentic remediation | תכנון, יצירת בדיקות, אבחון, תיקון ו־review מבוקרים |
| Continuous Regression | Git events, Cron, CI/CD, quality gates, וניתוח מגמות לאורך גרסאות |

### הבחנה בין בדיקה לבין הערכה

בדיקה דטרמיניסטית נקבעת באמצעות assertion מפורש וראיות מההרצה. הערכת איכות מבוססת מודל משתמשת ב־rubric, judge identity ומדגם נפרד. שתיהן יכולות להשתתף ב־quality gate עם כללים שהוגדרו מראש. שופט מודל אינו מחליף אימות אבטחה, תקינות פרוטוקול, תוצאת תהליך או receipt של השפעה חיצונית.

## 2. נקודת פתיחה בריפוזיטורי

בבדיקה נמצאו רכיבים קיימים המתאימים להרחבה:

| רכיב קיים | שימוש בתוכנית |
| --- | --- |
| WorkflowEngine, DAG, revision, conditions | תכנון ותיאום של Test Cases והרצות סוכנים |
| script.run, Git workspaces, git.clone | הרצת בדיקות על commit נעול בסביבה מבודדת |
| Runner admission ומחזור חיי Runner | בידוד, machine profiles, ביטול וניקוי |
| RabbitMQ, Cron, resource locks | שיגור עמיד, הרצות מתוזמנות וניהול תחרות |
| task/workflow SSE ו־retained trace | לוגים חיים, מקרי בדיקה ו־Replay |
| Online Evaluation | שיפוט פלט של סוכנים, rubric, budget וגרסאות |
| Workflow Impact | PR receipts, review, merge, revert ו־reconciliation |
| PostgreSQL v5 domain ports ו־SQLite | אחסון עקבי בגבולות backend authority |
| Organization/Department RBAC, policy, budget | בידוד, הגבלת פעולות ועלויות ואישור פעולות |
| pytest, Docker, Chromium, RabbitMQ ו־PostgreSQL CI | בסיס לבדיקות של מערכת ה־Regression עצמה |

לא נבנה מנוע Workflow מקביל. מודול Regression יחזיק סמנטיקה ייחודית של בדיקות, גרסאות, תוצאות, baseline, comparisons ו־release decisions, ויסתמך על תשתיות ההרצה הקיימות.

## 3. ארכיטקטורת יעד

```mermaid
flowchart TD
    A[Dashboard / REST / Git event / Cron] --> B[Regression admission]
    B --> C[Freeze suite, case, target, environment and gate revisions]
    C --> D[Deterministic Impact selector]
    D --> E[Existing workflow queue and DAG]
    E --> F[Governed sandbox / Runner]
    F --> G[Test adapters]
    E --> H[Agent benchmark and tool-free judge]
    G --> I[Validated result and artifact receipts]
    H --> I
    I --> J[Persist attempts, results and comparisons]
    J --> K[Quality gate and audit evidence]
    K --> L[Dashboard / SSE]
    K --> M[Authorized CI status]
    J --> N[Optional failure analysis agent]
    N --> O[Reviewed test or fix proposal]
    O --> P[Existing Draft PR approval flow]
```

כל Regression Run מתחיל בסמכות משתמש ויעד שרתית, ומקבל snapshot עקבי של Suite Revision, Test Case Revisions, commit, environment, credentials reference, image digest, policy, budget ו־gate revision. כל retry מקבל attempt חדש תחת אותה תוכנית.

### מבנה מודולים מוצע

שמות הקבצים להלן הם תכנון, ויותאמו למבני התיקיות וה־ports הקיימים בזמן המימוש.

| תיקייה | אחריות |
| --- | --- |
| `poc/regression/definitions.py` | הגדרות Suites, Cases, Environments ו־Validation |
| `poc/regression/admission.py` | הקפאת תוכנית, החלטה, idempotency ו־scope |
| `poc/regression/planner.py` | DAG, selection, תלויות ומשאבים |
| `poc/regression/adapters/` | adapters ל־JUnit, Playwright, API, JSON ו־metrics |
| `poc/regression/results.py` | normalization, attempts, assertions, evidence |
| `poc/regression/comparison.py` | השוואת baseline, thresholds ו־flakiness |
| `poc/regression/quality_gates.py` | שערים דטרמיניסטיים והערכת release |
| `poc/regression/impact.py` | ניתוח diff, dependency graph ו־test mapping |
| `poc/regression/ai_benchmark.py` | datasets, model targets, scoring והערכות |
| `poc/regression/agentic_triage.py` | failure analysis ו־proposals |
| `poc/storage/regression_*.py` | repositories, atomic claims, receipts ו־read projections |
| `poc/backend/api/regression_*.py` | REST, permissions ו־SSE |
| `poc/backend/scheduler/regression_dispatch.py` | Cron ושיגור מתוזמן דרך התור הקיים |
| `poc/dashboard/src/pages/Regression*` | מרכז Regression, תוצאות והשוואות |
| `poc/tests/test_regression_*.py` | חוזים ובדיקות מערכת אמיתיות |

כל מודול חדש יירשם ב־AGENTS.md המקומי והראשי. כל שינוי יעודכן באותו commit בתיעוד הרלוונטי וב־CLAUDE.md כאשר חל. המימוש ישמור על מגבלת 500 שורות פיזיות ועל הפרדת תחומי אחריות.

## 4. מודל נתונים מוצע

כל ישות שייכת ל־organization ולמחלקה מוגדרת, עם מזהים וגרסאות שנוצרים בצד השרת. ברירת המחדל היא גישה לפי scope ושימוש בחוזים הקיימים של SQLite/PostgreSQL בהתאם להחלטת backend.

| ישות | שדות עיקריים ותפקיד |
| --- | --- |
| regression_suites | id, org_id, department_id, name, owner_id, active_revision, status |
| regression_suite_revisions | suite_id, revision, definition_json, definition_sha256, created_by, created_at |
| regression_cases / case_revisions | case_id, type, runner_adapter, fixture_ref, assertions, timeout, expected result, revision, digest |
| regression_environments / revisions | environment_id, allowed_target_refs, profile_id, image_digest, networking_profile, secret_refs, revision |
| regression_runs | run_id, suite/revision, initiator_id, target_commit, environment_revision, selection, plan_sha256, status, workflow_execution_id |
| regression_case_runs | run_id, case_id/revision, state, expected_result_digest, final_verdict, blocked_reason |
| regression_attempts | case_run_id, attempt_no, task_run_id, runner_receipt_ref, started/ended_at, exit_code, verdict, cleanup_ref |
| regression_assertions | attempt_id, assertion_id, expected/observed projection, status, reason, evidence_ref |
| regression_artifacts | scoped owner, artifact kind, content_sha256, encrypted storage ref, redaction, retention, quarantine |
| regression_baselines | suite/case/environment revisions, approved_result_refs, target_commit, approved_by, baseline_revision |
| regression_comparisons | candidate_run, baseline_id, metric, threshold, delta, rule_verdict, comparison_digest |
| regression_gate_revisions/decisions | rule definition, required scope, run/plan identity, effective verdict, decision_sha256 |
| regression_impact_mappings | source/ref/path/dependency → case identity, mapping revision and reason |
| regression_datasets / revisions / items | golden inputs, constraints, expected outcomes, hashes, approved data source |
| regression_ai_evaluations | exact case run, model/runtime/rubric/dataset revision, attempts, metrics, existing budget/evaluation refs |
| regression_triage | failure fingerprint, linked evidence, proposal, reviewer, action receipt |
| regression_trigger_receipts | signed provider-event identity, dedup, admission status and exact run link |

הסכימה הסופית תיקבע ב־ADR. גרסאות ותוצאות סופיות יהיו בלתי ניתנות לעריכה, בהתאם למודל ה־Workflow הקיים. מחיקה, retention ו־quarantine יתבצעו לפי מדיניות הפלטפורמה, עם audit metadata והגבלות גישה.

## 5. מחזור חיים, חוזי ריצה ותוצאות

### מצב הרצה

```text
QUEUED → PREPARING → RUNNING → FINALIZING → COMPLETED
                          │
                          ├─ CANCELLING → CANCELLED
                          ├─ INFRA_ERROR
                          └─ RECOVERY_REQUIRED → FINALIZING
```

לצד מצב הריצה יופק verdict עצמאי: PASS, FAIL, BLOCKED, INCONCLUSIVE או ERROR. Test Case יכול להיות PASSED, FAILED, SKIPPED, BLOCKED, CANCELLED או ERROR. `COMPLETED` מציין שריצה הסתיימה ונקלטה, ו־PASS הוא החלטת איכות.

### חוזי ביצוע ותוצאה

- כל Test Case נבחר לפי גרסה שמורה, adapter מוכר ו־target מפורש. argv, paths ו־tool scopes מאומתים בצד השרת.
- `pytest`/JUnit, Playwright, API assertions ו־metrics readers מנרמלים פלט לסכמה של assertions, duration, exit status ו־artifact references.
- יציאת תהליך, JSON או JUnit פגומים, תוצאה חסרה ו־cleanup לא מוכח מקבלים verdict מוגדר. Agent text לבדו לא יכול לייצר PASS.
- retries מוגבלים ומפורשים, ונקשרים לאותו commit ול־image/environment pinned. נשמרות תוצאות הניסיון הראשון וכל הניסיונות.
- משימה שנקטעה אחרי השפעה חיצונית או בקשת מודל לא ידועה נכנסת ל־RECOVERY_REQUIRED, עם fences ו־budget hold קיימים. רק reconciliation מוכח מאפשר לסגור או לבצע ניסיון נוסף.
- התחלה וסיום נשמרים אטומית ביחס ל־run/case/attempt; שיגור כפול של התור, webhook או Cron יחזור לאותה זהות admission.

## 6. REST API ו־Dashboard

API מוצע תחת `/api/v1/regression`, עם FastAPI models קשיחים, pagination ו־scope current בכל קריאה ואפקט.

| Endpoint | יכולת |
| --- | --- |
| GET/POST /suites | רשימה ויצירת Suite |
| GET /suites/{id}/revisions | היסטוריית גרסאות |
| POST /suites/{id}/revisions | שמירת הגדרה חדשה עם expected_revision |
| GET/POST /environments | סביבות בדיקה, profiles וגרסאות |
| POST /suites/{id}/runs | admission מוגדר, idempotency key וקלט מאומת |
| GET /runs/{id} | סטטוס, verdict, scope, progress ו־summary |
| GET /runs/{id}/cases | רשימת מקרי בדיקה עם attempts |
| GET /runs/{id}/stream | SSE עם event cursor/replay בסקופ הריצה |
| POST /runs/{id}/cancel | ביטול ופיקוח על cleanup |
| POST /runs/{id}/rerun | ריצה חדשה עם קלט pinned ומדיניות עדכנית |
| GET /runs/{id}/artifacts/{artifact_id} | פלט/תמונה/דוח redacted לפי הרשאה |
| POST /suites/{id}/baselines | יצירת baseline מאושר מראיות קיימות |
| GET /runs/{id}/comparisons | שינויי metrics, asserts ואיכות |
| GET /runs/{id}/quality-gate | החלטה ופרטי rules שנקבעו |
| POST /runs/{id}/triage | בקשת ניתוח אופציונלית ומוגבלת תקציב |
| GET /datasets/{id}/revisions | סטי נתונים וגרסאות |

### מסכי מוצר

1. **Regression Overview** — Pass rate, regressions, trends, flakes, pending recovery, resource usage.
2. **Suites** — עורך Test Cases, tags, fixtures, schedules, targets, environments, thresholds ו־revision history.
3. **Run Details** — waterfall/DAG, status אמיתי, attempts, logs חיים, assertions, artifacts, diff ו־recovery blockers.
4. **Comparison** — baseline מול candidate, מסלולים שנכשלו, metrics, model scores ו־visual differences.
5. **AI Benchmarks** — Golden datasets, versions, rubric, cohorts, sample sizes, token costs.
6. **Failure Triage** — קבוצות כשל לפי fingerprint, הצעת root cause, test/fix proposals ו־review.
7. **Quality Gates** — כללים, תוצאות, waivers עם מנגנון אישור מתאים ו־audit trail.
8. **Administration** — environments, runner profiles, approved connector targets ו־retention.

להשתמש ברכיבי Robotic, הרשאות UI, i18n אנגלית/עברית, RTL, קומפוננטות SSE/Markdown/trace קיימות. שינוי שיחה/סביבה/מחלקה יבטל readers ישנים.

## 7. תוכנית המימוש לפי שלבים

### R0 — תכנון חוזים והכנת תשתית (2–3 ימי עבודה)

- ADR עבור גבולות Regression מול WorkflowEngine, Runner, Evaluation ומערכת CI.
- מיפוי current APIs, queue lifecycle, SQLite/PostgreSQL backend ports ו־artifact stores.
- הגדרת enums, schema version, invariants, lifecycle, failure classification, tenancy, retention ו־cost model.
- הגדרת reference fixtures: API, repo עם pytest, Playwright, workflow דטרמיניסטי ומדגם AI קטן.
- הגדרת roadmap ו־CI shard, API contract ודרישות QA.

**קבלה:** חוזים מוסכמים ותוכנית schema, test adapters, boundaries ותשתית; אין ריצה בתשלום או שינוי מסד פעיל.

### R1 — Registry, revisions ואחסון (4–5 ימים)

- מימוש Suite/Case/Environment entities, validation, revision/CAS, tags ו־dependencies.
- API ליצירה, שמירה, היסטוריה והרשאות manager/operator/member.
- migrations מבוקרות ל־SQLite ו־PostgreSQL, אינדקסים ו־unique constraints; בדיקת התאמה לפרופיל הגירה הקיים.
- Run admission idempotent, plan digest וקישור ל־workflow_execution.
- audit על שינויים, הגדרת schema data migration של גרסאות עתידיות.

**קבלה:** יצירת Suite, עריכה, שימור גרסה, מניעת עדכון מתחרה, דחיית cross-tenant ואימות migration על בסיסי נתונים מבודדים.

### R2 — Regression Execution Engine (5–7 ימים)

- תרגום plan קפוא ל־Workflow DAG באמצעות engine הקיים.
- תחרות לפי מחלקה וסביבה, limit של parallelism, תור RabbitMQ ארוך חיים, Cron ו־resource locks.
- dispatch אל script.run/Runner עם image/source pinned, timeout, no host fallback לפי סוג היעד.
- result ingestion אטומי, attempts, live status, normalization, cancellation, retry ו־recovery.
- adapters ראשונים ל־pytest/JUnit, Bash/Python/API JSON.
- להוכיח מסלול end-to-end על repository בדיקה אמיתי בתוך Docker.

**קבלה:** Suite עם pass/fail/skip, תוצאות נכונות, retry תקין, CANCEL/cleanup, broker redelivery ללא כפילות והפעלה ללא ספק AI.

### R3 — סוגי בדיקות וממצאים (5–7 ימים)

- **API:** HTTP assertions על status, headers, schema, selected response fields, latency והרשאות. target allowlist ו־test identities.
- **UI:** Playwright Chromium, locator assertions, screenshots, trace, network restrictions ומבחני RTL.
- **Visual:** concurrent-safe capture, normalized viewport/fonts, pixel threshold ו־approved masks, baseline revision.
- **Database:** fixture database נפרד, schema migrations, integrity checks, RLS assertions ו־rollbacks. חיבור קריאה בלבד או כתיבה בסביבה חד־פעמית לפי הרשאה.
- **Performance:** bounded workload, warm-up, מדגם latency p50/p95/p99, throughput, errors ו־resource metrics. baseline על אותה תצורה.
- **Security:** scoped tests של cross-tenant, token revoke, יציאה מרשת, secret audit, prohibited tool call ו־artifact leakage.

**קבלה:** לפחות תרחיש pass ו־fail אמיתי לכל adapter, פלט machine-readable, שמירת artifacts עם scope, וניקוי מוכח.

### R4 — Baselines, Comparisons ו־Quality Gates (4–6 ימים)

- אישור baseline מראיות מוצלחות, ופינון גרסת baseline עם target/env/runner/rules.
- השוואת assertion changes, performance distribution, visual diffs ו־AI cohort metrics.
- threshold rules: חובה שכל critical cases יעברו, zero security violations, minimum pass rate, failure/flake limits, performance delta, cost ceilings, AI score/minimum sample.
- Quality gate verdict: PASS, FAIL, BLOCKED, INCONCLUSIVE. תוצאה חלקית, חסרת מדגם או לא משווה אינה מאשרת שחרור.
- waivers לזמן מוגבל עם סיבה, בעל סמכות, scope ותאריך תפוגה; אין שינוי לתוצאה הגולמית.
- flake detection על אותה גרסת case/source/env, first-attempt pass rate ו־retry pass rate. Quarantine מאושר עם expiry, השפעה על gate ותיעוד.

**קבלה:** שינוי בקוד או בזמן תגובה יוצר regression צפוי; השוואה לא תשתמש בגרסאות או סביבות לא תואמות; שערים מחושבים בצורה חוזרת על אותן ראיות.

### R5 — Impact-Based Regression (4–6 ימים)

- קליטת commit/base/head PR ממקור מהימן, ניתוח paths, renames, deletes, dependency lockfiles, config ו־schema files.
- בניית mapping ידני ומאומת בין source modules ו־test cases; בהמשך graph של imports/components ואיסוף coverage.
- selection reasons לכל case ו־confidence מבוסס נתונים.
- confidence נמוך, dependency/runtime/schema/security-wide change או mapping drift מובילים ל־full suite או mandatory broad set.
- שמירת selection snapshot והשוואה ל־nightly full regression כדי למדוד false negatives.
- מדידת זמן שנחסך, coverage ומקרים שהוחמצו לפני ש־selection הופך ל־gate.

**קבלה:** change מקומי בוחר subset נכון, שינוי חוצה־מערכת בוחר full set, כשל במיפוי אינו מדלג על בדיקה חיונית, וכל החלטה ניתנת להסבר.

### R6 — AI Agent ו־Workflow Regression (5–8 ימים)

- Golden Dataset versioning לפי scope עם fixtures, expected assertions, prohibited actions, tool allowlists ו־rubric.
- מטריצת provider/model/runtime/prompt/workflow revisions. קלט עקבי ו־sample count מאושר.
- בדיקות agent: JSON schema, instruction following, factual constraints, tool selection/ordering, blocked tools, mcp redaction, session resume, budget.
- בדיקות workflow: conditional DAG, SKIPPED, delegated tasks, maker-checker, human approval, retry, resource locks, Cron, replay and cleanup.
- שימוש ב־Online Evaluation הקיים עם judge tool-free, rubric digest, separate score budget ו־current scope.
- הערכת non-determinism באמצעות repeated samples, variance, pass@k לפי צורך, quality distributions ו־minimum sample size; השוואה רק בקוהורט מתאים.
- מדידת cost, token usage, latency, deterministic invariants, quality; אי־ודאות בספק או תקציב נשארת מסווגת.

**קבלה:** שני revisions נבדקים על golden dataset זהה, drift ידוע מזוהה, כשל דטרמיניסטי נותר כשל, עלות כל request מופיעה ב־ledger, שימוש בספק אמיתי מותנה באישור תקציב.

### R7 — Agentic Failure Analysis ותיקון (5–7 ימים)

| Agent | אחריות | מגבלת סמכות |
| --- | --- | --- |
| Test Planner | מיפוי דרישות למקרי בדיקה | יוצר הצעה, manager מאשר |
| Test Generator | יצירת test patch ו־fixture | ריפוזיטורי וענף מורשים |
| Test Executor | הפעלת suite מגרסה קפואה | adapter/runner מאושר |
| Failure Analyzer | clustering, root cause והצעות | קריאה מוגבלת לראיות |
| Fix Agent | patch ממוקד ותוספת בדיקת regression | Draft PR לפי workflow governance |
| Review Agent | ביקורת patch וראיות | reviewer נפרד, scope/budget |

- כשל משויך ל־fingerprint דטרמיניסטי (type, assertion, stack projection, case revision).
- agent מקבל פלט מצומצם ומנוקה, clone read-only לפי הצורך ומגבלת budget. פלטו נשמר כהשערה עם evidence references.
- Fix Agent מציע patch, מריץ את הבדיקה שנכשלה ואת impact/full set המתחייב, ומייצר Draft PR בהתאם לחוזי Git.
- Review Agent בודק את patch והראיות. שינוי baseline/test assertions/quality gates דורש approval עצמאי, כדי למנוע תיקון עקיף דרך החלשת הבדיקה.
- מספר cycles מוגבל, זיהוי no-progress, ביטול בעת חריגה או repeated failure. אין loop פתוח ללא גבול תקציב.

**קבלה:** כשל מבוקר מוביל לניתוח המקושר לראיות, patch בריפוזיטורי בדיקה, בדיקה חוזרת והצעת Draft PR. שינוי לא מורשה או לא מוכח נשאר חסום.

### R8 — Dashboard ו־חוויית מוצר (4–6 ימים, חלק במקביל)

- מימוש המסכים המפורטים בסעיף 6, שימוש חוזר בקומפוננטות קיימות.
- תצוגת run progress, matrix של cases ו־retries, grouped failures, clickable evidence, comparison charts.
- עריכת suites, rule thresholds, schedule ו־environment selectors תחת הרשאות.
- state handling של loading, empty, revoked, stale results, disconnected SSE ו־pagination.
- Chromium acceptance בשתי שפות, desktop/mobile layout ו־accessibility לנגישות keyboard.

**קבלה:** משתמש מורשה יוצר suite, מפעיל ריצה, רואה לוגים חיים, עורך גרסה ומשווה baseline. משתמש ללא scope לא מקבל פלט, תמונות או identifiers אסורים.

### R9 — CI/CD ו־Continuous Regression (4–6 ימים)

- GitHub App / GitLab ingress לפי יכולות היעד, event receipts, signature validation, dedup ו־revision pin.
- PR trigger: fast suite, impact selection, required rule groups; scheduled nightly: full suite ו־drift review.
- פרסום check status לגיטימי ל־head SHA המדויק דרך installation credential מוגבל. Fail/Blocked/Incomplete מוצגים בהתאם לראיות.
- branch protection/required check מופעלים בסביבת בדיקה ורק לאחר אישור בעל הריפוזיטורי.
- status updates מגיעים מ־server-owned receipts. Trigger rerun לפי הרשאה ובדיקת מדיניות עדכנית.
- notifications פנימיים או Slack/Telegram קיימים באמצעות ערוצי אינטגרציה מאושרים.

**קבלה:** PR אמיתי בריפוזיטורי בדיקה מפעיל ריצה, כשל חוסם status, תיקון יוצר pass ב־head חדש, וחיבור מחדש או webhook כפול אינם משכפלים.

### R10 — אבטחה, תפעול, ביצועים וקבלה סופית (5–8 ימים)

- tenant isolation, artifact authorization, secret redaction, credential rotation, audit, quotas, retention.
- fail/restart testing: broker redelivery, process loss, Runner partition, incomplete outputs, unknown effect, recovery, cancel races.
- backup/restore, replay fences, environment restore והוכחת מקור סמכות יחיד.
- benchmark תחת קיבולת מקבילית, API/SSE latency, queue wait, cold/warm start, result ingestion, storage, cost.
- תרגילי תפעול ו־runbooks: stuck run, flaky suite, exceeded budget, unavailable environment, failed migration, invalid artifact.
- סבב בדיקות מלא של הפלטפורמה בשירותים מבודדים, CI gates, code review, תיעוד AGENTS/CLAUDE ומפת קבלה.

**קבלה:** end-to-end pilot עם לפחות שתי מחלקות, סוויטות API/UI/AI/Workflow, כשל/recovery יזום, baseline comparison, בניית דשבורד, ו־CI ירוק. הפעלה בארגון אמיתי דורשת ראיות תשתית ואישור deployment.

## 8. Quality Gate לדוגמה

הספים הבאים מוצעים לפיילוט וניתנים להגדרה לפי Suite, לאחר מדידת baseline אמיתי.

```yaml
gate:
  required_case_tags: [critical, security]
  minimum_pass_rate: 0.98
  maximum_security_failures: 0
  maximum_unresolved_attempts: 0
  performance:
    metric: p95_latency_ms
    maximum_relative_regression: 0.10
  ai:
    minimum_score: 85
    minimum_sample_size: 20
    maximum_score_drop: 5
    maximum_cost_increase: 0.15
  require_confirmed_cleanup: true
```

התנאים משמשים את gate revision הקפוא. Gate מחזיר INCONCLUSIVE אם baseline, sample או ראיה הכרחית חסרים. Security assertions ו־unresolved external effects נשארים תנאים מפורשים.

## 9. מטריצת בדיקות של מערכת Regression עצמה

| נושא | בדיקות נדרשות |
| --- | --- |
| Revision/integrity | concurrent CAS, stale revision, modified plan digest, wrong environment |
| Idempotency | duplicate webhook, RabbitMQ redelivery, restart before/after dispatch, retry attempt uniqueness |
| Governance | cross-org, cross-department, revoked access, old credential, quarantine, expired grant |
| Adapter | malformed JUnit/JSON, timeout, process exit, oversized output, encoding, path symlink |
| State machine | cancel during queued/active, worker loss, incomplete cleanup, recovery proof |
| Comparisons | mismatched cohorts, missing artifacts, noisy performance data, visual thresholds |
| AI | judge output invalid, budget refuse, uncertain usage, disallowed tool, drift, small sample |
| CI | wrong PR head, forged event, stale status, duplicate trigger, unrelated repository |
| UX | live updates, disconnect/reconnect, pagination, accessibility, permissions, RTL |
| Restore | backup/restore after active attempt, authority epoch mismatch, retained unknown effect |

בדיקות integration ירוצו מול SQLite/FastAPI אמיתיים ובמסלולי CI המבודדים המאושרים, PostgreSQL עם RLS, RabbitMQ, Docker/Runner ו־Chromium. ספק מודל בתשלום וקבלת תשתית חיה הם בדיקות נפרדות במסגרת אישור מתאים.

## 10. אבני דרך, תלויות ואומדן

| אבן דרך | שלבים | תוצר |
| --- | --- | --- |
| MVP | R0–R2 | מנוע Regression אמיתי עם Suite versioning, הרצה, תוצאות, API ואימות בסיסי |
| Engineering Regression | R3–R5 | API/UI/DB/Performance/Security, baselines, gates ו־impact selection |
| Agentic Regression | R6–R7 | Golden datasets, מדידות AI, failure analysis ו־Draft PR מבוקר |
| Product & Integration | R8–R9 | מוצר ויזואלי משולב ו־CI/CD |
| Pilot Acceptance | R10 | אבטחה, restore, עומס, CI ותפעול |

**אומדן ריאלי:** ה־MVP הוא כ־2–3 שבועות, גרסת Engineering Regression שימושית כ־5–7 שבועות, והיקף מלא כולל Agentic Regression, Dashboard, CI ופיילוט כ־8–12 שבועות של פיתוח ואימות. האומדן תלוי בזמינות Docker/POSIX, Runner, PostgreSQL, repositories/credentials, סביבות בדיקה ותקציבי ספקים. עבודה מקבילית מקצרת את הזמן הקלנדרי.

### סדר תלות בגול הנוכחי

- R0/R1 והכנות R2 יכולים להתקדם סביב נתיבי PostgreSQL/Runner הקיימים.
- R2–R5 צריכים Runner/סביבת Docker מבודדת בפועל ו־queue recovery אמין.
- R6 דורש Direct/Hosted model acceptance ותקציבי בדיקה בהתאם לגול הנוכחי.
- R7/R9 דורשים GitHub/GitLab מחברים ייעודיים, Draft PR ו־review receipts מוכחים.
- R10 דורש deployment, restore, הוכחות isolation ותקציב פיילוט.

אין לבצע cutover או הפעלת Runner בסביבת ייצור רק לצורך הפיצ'ר. ניתן לספק MVP על SQLite וה־sandbox המבודד הנתמך, לצד ports נפרדים, ולהשלים התאמת backend לפי מסלול הסמכות של הפרויקט. בחירת יעדי deployment תיעשה כחלק מה־ADR.

## 11. Definition of Done לכל חתך

1. קוד ניתן לבדיקה ומודולרי, ללא פערים במנגנון governance, tenant scope ותקציב.
2. גרסאות, state transitions וראיות נשמרות באופן עקבי ומוגבל.
3. בדיקות חיוביות ושליליות ממוקדות, regression על מסלולים קיימים, zero mocks בבדיקות אינטגרציה.
4. ממשק, API, migrations, docs ו־i18n תואמים.
5. CI מתועד על ה־commit המדויק, תוצאה אמיתית לעומת קבלה מתוכננת.
6. כשל חלקי, ביטול ושיגור חוזר מטופלים או נשארים מסווגים ומגודרים.
7. חתך מוצע ב־PR קטן ככל האפשר עם evidence והחלטות פתוחות.

## 12. מסמכי ייחוס פנימיים

- [תוכנית ההמשך של Platform Upgrade](platform-upgrade-remaining-plan-he.md)
- [מפת קבלה של Platform Upgrade](platform-upgrade-acceptance.md)
- [Workflow Online Evaluation](workflow-online-evaluation.md)
- [Workflow PR Impact](workflow-impact.md)
- [Repository workspaces](repo-workspaces.md)
- [Workflow engine](../poc/workflows/AGENTS.md)
- [Storage](../poc/storage/AGENTS.md)
- [API contracts](../poc/backend/api/AGENTS.md)
- [Runner lifecycle](architecture/ai-56-runner-lifecycle.md)
- [Pilot delivery status](architecture/ai-50-delivery-status.md)
- [Operations](operations-runbook.md)

מסמך זה הוא תוכנית מימוש. כל רכיב עתידי, סף מוצע וזמן משוער דורשים מימוש, אימות וקבלת ראיות משלהם.
