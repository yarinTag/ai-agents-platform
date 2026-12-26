# תוכנית המשך להשלמת AI Agents Platform

**תמונת מצב ל־24.12.2026** | מבוסס על תוכנית היישום P0–P3, הניתוח ההשוואתי המקורי ומסמכי הקבלה של ענף העבודה.

## 1. תמונת מצב והגדרת סיום

עיקר יכולות המוצר שבתוכנית כבר ממומשות בקוד, עם ראיות מבדיקות מבודדות של SQLite, FastAPI, RabbitMQ, Docker, PostgreSQL, Chromium ו־Kata/Cilium. נותרו השלמת קוד ההמשך, בדיקות חוזרות על הגרסה העדכנית, אימות מול ספקים אמיתיים, התאוששות מתקלות בפריסה, מעבר מוסכם של סמכות הנתונים ל־PostgreSQL וחיבור Runner מלא בסביבת יעד.

| תחום | המצב הנוכחי | תנאי הסיום העיקרי |
| --- | --- | --- |
| P0 סטרימינג ולוגים | מימוש ובדיקות מבודדות | ספקי מודל אמיתיים, Replay ובדיקות עומס רב־מופע |
| P1 MCP, Cron ובקרת ריצות | מימוש ובדיקות מבודדות | התאוששות והפעלה אמיתית של המחברים והתקציב |
| P2 DAG, Git וסקריפטים | מימוש ובדיקות מבודדות | ריפוזיטוריז אמיתיים, תלויות, ריצות אינטראקטיביות |
| P2 Runner | מחזור חיים מלא במעבדת Kubernetes | חיבור לסביבת יעד, סמכות ופעולות תחת כשל |
| P3 Impact ו־Evaluation | מימוש ובדיקות מבודדות | מדידת PR אמיתי ושופט מודל בתשלום מאושר |
| תשתית ארגונית | מיגרציה, RLS, גיבוי וחוזי סמכות במעבדה | backend פעיל אחד, cutover, restore ו־pilot |

מצב הגול במערכת הוא `usageLimited`. אין סגירה מאומתת של הגול.

בעת איסוף תמונת המצב ענף `codex/governed-agent-workflows` ב־[PR #96](https://github.com/yarinTag/ai-agents-platform/pull/96) היה ב־`53f2a56`, פתוח ואינו Draft. תיקון Windows והוראות RabbitMQ כבר נדחפו. לאחר מכן הושלמו תיקוני אופטימיזציית ההרשאות והורצו 90 בדיקות רגרסיה שעברו, עם דילוג אחד ב־Windows על יכולת הדורשת POSIX. הבדיקה החוזרת ב־CI וביצועי Docker מלאים עדיין דורשים אימות.

קבלת היעד תימדד באמצעות סטטוס ברור לכל דרישה (מימוש, אימות מבודד, אימות חי, הפעלה מאושרת). כך ניתן לסגור כל סעיף על סמך תוצר ראיות. אין לבצע מעבר מסד, קריאת מודל בתשלום או פרסום אמיתי לפני אישור סביבת היעד והתקציב המתאים.

---

## 2. סדר הביצוע המפורט

### שלב 1 — השלמת חתך הקוד הנוכחי וחזרה ל־baseline ירוק (P0/P2)

**מה נשאר בפועל**

- להשלים את `RepositoryAuthorizationView` כך שבדיקה אחת של סקריפט תשתף טרנזקציית SQLite לקריאה בלבד. לשמור על סמכות היוזם, המחלקה, התקציב, מדיניות frozen/current ובדיקת הריצה והגרסה.
- לתקן את מקרה הבדיקה של ביטול תקציב, לבדוק את כל מקרי ביטול הרשאה, ביטול ריצה, שינוי גרסה והיעלמות מטא־דאטה. לוודא שהטרנזקציה נסגרת לפני פעולות חיצוניות ושבדיקה תקופתית חדשה קוראת סמכות עדכנית.
- להריץ את קבוצת הרגרסיה של scripts, dependency cache, governance ו־active stop.
- למדוד את השיפור בהרשאות מול בדיקות עצמאיות על אותו SQLite, ולבדוק את השפעתו האמיתית בריצת Docker עם מטמון קיים.
- לעדכן את קובצי AGENTS/CLAUDE ותיעוד הקבלה באותו commit, לרבות מה שנמדד בפועל.
- לבדוק את תוצאת CI, Kata ו־Cilium של ה־PR, לתקן כל רגרסיה ולהריץ את הבדיקות שוב על ה־commit הסופי.

**תנאי קבלה:** אפס כשלים בבדיקות ההרשאה והסקריפטים, ניתוק הרשאה נאכף בבדיקה הבאה, מדידת ביצועים חוזרת וה־PR מסונכרן עם המקור.

### שלב 2 — סביבת פיתוח והפעלה מקומית מלאה

**בוצע:** Erlang 29.2 ו־RabbitMQ 4.4.2 הותקנו כשירות Windows אוטומטי. AMQP מקומי, פרסום הודעה עמידה וקבלתה, חמישה צרכנים פעילים, API readiness ודשבורד HTTP 200 אומתו. תיקון `fcntl` של Slack/Telegram אומת באמצעות טעינת FastAPI ונעילה מתחרה בין תהליכי Windows.

**מה נשאר**

- התאמת Erlang Cookie לכלי הניהול, אימות diagnostics ו־queue status ושמירה על הרשאות הקבצים.
- הפעלת Intel VT-x ב־BIOS של המחשב. זוהה שה־CPU תומך בווירטואליזציה, אך VirtualizationFirmwareEnabled מסומן False וה־Ubuntu הקיים הוא WSL 1.
- הקמת סביבת WSL 2 נפרדת או מארח Linux מאושר עם Docker Engine תקין. לאמת VM/kernel, DNS, רשת ו־Docker daemon ולהריץ את ה־backend POSIX לסקריפטים המבודדים.
- להתאים image נעול ב־digest ל־`PLATFORM_SANDBOX_IMAGE` ולבדוק בפועל read-only mount, UID שאינו root, no-network, הגבלת משאבים וניקוי container.
- לבדוק כניסה, ניווט בסיסי, חיוניות API, RabbitMQ worker, ריצת Workflow דטרמיניסטית ו־SSE מצד הדשבורד. לבדוק שאתחול השירותים מחדש משמר תור ונתונים.

**תנאי קבלה:** API ודשבורד עולים באותה תצורה מתועדת, תור עמיד זמין, script.run אמיתי עובד בבידוד ומסתיים בניקוי, והוראות ההרצה משתחזרות לאחר restart. הפעלה מקומית של Docker אינה שקולה לקבלת Runner ארגוני.

### שלב 3 — קבלת Runtime וסטרימינג מול מודלים אמיתיים (P0/P1)

**מה נשאר**

1. ליצור סביבות ספק ייעודיות עם סודות בצד השרת, מחלקת בדיקה, מודלים מזוהים, תעריפים מפורשים ותקרת תקציב מאושרת.
2. להריץ Direct Anthropic עם פעולת Read/Edit אמיתית. לוודא דלתאות טקסט וחשיבה נראית, התחלה וסיום של כלי לפי מזהה call, diff, תוצאה מובנית, שימוש בטוקנים ו־session resume.
3. להריץ OpenAI Chat Completions streaming עם tool call, המשך שיחה, ביטול וסיום שימוש. לבדוק מפורשות נתוני usage חלקיים וסותרים.
4. להריץ Claude Hosted SDK באמצעות broker פרטי ומוגבל. לאמת הרשאות, streaming לפני ההשלמה, checkpoint מוצפן, resume, סילוק סודות ושימוש תקציבי.
5. לפתוח Workflow Logs ו־Mini-Chat במקביל, לרענן ולנתק חיבור באמצע ריצה, להתחבר מחדש עם cursor ולוודא רצף ללא כפילות. לבדוק מעבר שיחה ומחלקה בזמן סטרימינג.
6. לבחון redaction על פלט גדול, paging, גבולות גודל וטקסט לא תקין. לבדוק הרשאה עדכנית לכל עמוד ולכל חיבור חוזר.
7. למדוד latency ממודל לדפדפן, קצב אירועים, גודל trace, עומס SQLite ו־SSE תחת כמה לקוחות ומופעים. להגדיר תקרת ביצועים על בסיס המדידות.

**תנאי קבלה:** תרחישי Direct Anthropic, OpenAI ו־Hosted רצים על החיבורים הייעודיים, הלוגים ושחזורם נראים בזמן אמת, כל חיוב תואם את ledger השירות, וראיות כשל ושינוי הרשאה נשמרות.

### שלב 4 — התאוששות מריצות שנקטעו, תורים ותזמון (P1/P2)

**מה קיים:** קבלת בעלות אטומית, פקיעת הרשאה לפני dispatch, resource locks, cleanup receipts, תקציב עמיד, ביטול ריצות וסיום משימות. קיים גם מוניטור אופציונלי שקולט ראיות חתומות ומסיים בעלות ישנה כאשר Cleanup אומת.

**מה נשאר**

- להקים מקור ראיות עצמאי בסביבת היעד למוניטור, עם mTLS, nonce, חתימות ומיפוי מדויק של execution/task/attempt/workspace. לבדוק סבב מפתחות, ראיה ישנה, ראיה מזויפת והיעדר תשובה.
- להפעיל תרחישי הפסקה לפני קבלת ההרשאה, אחרי קבלת ההרשאה ולפני dispatch, באמצע מודל, בזמן שינוי קוד, אחרי השפעה חיצונית ולפני רישום תוצאה, בזמן WAITING_APPROVAL/WAITING_INPUT ובזמן cleanup.
- לאמת הבחנה בין פעולה שטרם יצאה, פעולה שהסתיימה, פעולה עם תוצאה לא ידועה ופעולה עם ראיית סיום. retry רק כאשר החוזה מאפשר זאת. השפעה לא ידועה נשארת חסומה עד reconciliation.
- לבדוק RabbitMQ redelivery, worker restart, הודעה כפולה, Cron עם revision/initiator, lock של resource פעיל ו־debounce תוך ניתוק Broker.
- לאמת שלבי child/delegation/reviewer שנקטעו, שמירת budget reservations וקבלת תוצאה סופית רק אחרי worker exit ו־cleanup.
- להשלים תצוגות operator לזיהוי בעלות תקועה, ההחלטה הנוכחית, ראיות חסרות ופעולת reconciliation מורשית.

**תנאי קבלה:** מטריצת crash/restart מוכחת מול שירותים אמיתיים, אין שתי ריצות בעלות אותו resource, אין שכפול PR או פעולה בתשלום, ואפשר לשחזר ריצה או לפרוש את בעליה בהתאם לראיות.

### שלב 5 — Git, MCP, DAG ותלויות בסביבה אמיתית (P1/P2)

**מה נשאר**

- **MCP:** להפעיל פרופילי stdio, Streamable HTTPS/HTTPS-SSE המאושרים להתקנה. לבדוק כלי קריאה מורשה מול חסימת tool, connector, resource ומחלקה לא מורשים, timeout, החלפת הרשאה ותיעוד. לחזור על הקבלה ב־Direct וב־Hosted.
- **GitHub App:** להגדיר App ייעודי, התקנה מוגבלת לריפוזיטוריז בדיקה, מפתח בצד השרת וטוקנים קצרי־מועד. לאמת clone, branch picker, תוקף/פקיעת token, ביטול grant, Draft PR ו־In-App Diff.
- **GitLab:** להפעיל פרויקט בדיקה, TLS/CA ותוקף token. לאמת pin ל־commit של tree/blob, עימוד, יושרת קבצים, דחיית נתיבים לא בטוחים ותאימות ל־git.clone. לעדכן מטריצת supported capabilities לפי השלמת החלופות.
- **Multi-Repo:** להריץ GitHub+GitLab או שני ריפוזיטוריז ייעודיים במקביל, לבדוק shallow/sparse/submodules עם המיפוי המדויק של gitlinks והיעדר הרשאה למקור אחד.
- **DAG/script.run:** להריץ סקריפטי Bash/Python דטרמיניסטיים עם פלט JSON, conditional edges, SKIPPED, retry בטוח, allow_failure, approval ו־maker-checker. לאמת תוצאה בכל ענף, שמירת revision וניקוי.
- **Interactive Sessions:** להגדיר Slack App ו־GitHub App ביעד הבדיקה, לאמת חתימות callback, reply ל־thread/PR הנכון, resume של אותה משימה פרטית, `/done`, ביטול הרשאה ותגובה כפולה.
- **Dependency Cache:** למדוד cold/uncached/warm על Python, npm קטן, dashboard, native build ועל ריפוזיטוריז של הלקוח. למדוד checkout, archive transfer, extraction, policy, container start ו־workflow total בנפרד. היעד המקורי הוא 70–90% קיצור בריצות חוזרות. נמדדו 97.16% ב־native build, 25.04% בדשבורד, 11.22% ב־npm קטן ו־32.49% ב־Python. יש לייעל לפי המשאבים שהמדידה מזהה, ולבדוק invalidate בעת שינוי lockfile, image, commit או scope.

**תנאי קבלה:** ריצת workflow מקצה לקצה עם מקורות מורשים אמיתיים, שני מקורות לפחות, סקריפט ודפדפן, קבלה חיובית ושלילית של MCP ו־channel sessions, benchmark מדוד ומתועד עבור היעדים הרלוונטיים.

### שלב 6 — PostgreSQL פעיל וסמכות נתונים יחידה (AI-52/55/57/58/65)

**מה קיים:** v5 migration/archive של 77 טבלאות, RLS, סמכות אישית ומדיניות current על אותו cursor, הקפאת מקור והחלטות STAGED/ABORTED, תצוגת היסטוריה ותקציב, גיבוי ושחזור מבודדים.

**מה נשאר**

1. להשלים ולמפות את ports של שרתי היישום עבור agents, users, orgs/departments, workflows/runs/steps/tasks, outboxes, events, approvals, schedules, sessions, memory, connectors, policies, artifacts, budget ו־effect journal. להוכיח תאימות חוזי API וקוראים קיימים.
2. להשלים current/frozen capability enforcement ו־artifact source authorization בזמן dispatch ובצריכת מקור, לרבות revoke, quarantine ו־reviewed-base recovery. לשלב את ה־governed authority writers וה־broker תחת אותה סמכות.
3. להרחיב תקציבים, reservations, locks, CAS, idempotency ו־effects לעומסים מקביליים על PostgreSQL. להוכיח current tenant scope ו־RLS עם roles מוגבלים.
4. להשלים בחירת backend חיצונית, עקבית ועמידה בזמן startup, עם fencing בנקודת השפעה, recovery epoch ו־authority decision לכל התקנה.
5. להריץ dry-run migration על snapshot מבודד, להשוות סכימה וטבלאות, ספירות/hash ויחסים, להחזיק רשומות ארכיון בלי replay אוטומטי. לבצע preflight של הגיבוי והמפתחות.
6. לתרגל stage, abort, thaw, restore ו־reconciliation עם בסיסי נתונים מבודדים. להוכיח עצירת writers של המקור וסירוב לאתחול אם הסמכות אינה ניתנת לאימות.
7. להכין Runbook למעבר בפועל, כולל חלון תחזוקה, אימות rollback, חתימות אחראי תשתית/נתונים ואישור נפרד למעבר של הנתונים הפעילים.

**תנאי קבלה:** backend PostgreSQL עובר את חוזי המוצר, תרחישי tenant isolation ודירוג עומס. כל רגע קיימת סמכות כתיבה פעילה אחת, ותרגול restore/cutover מתועד לפני הפעלה מוסכמת.

### שלב 7 — Runner ארגוני מלא וחיבור ל־WorkflowEngine (AI-53/56/57/59/60/61)

**מה קיים:** במעבדה כבר הוכח המסלול Preparing → Ready → Running → Stopping → Released עם PostgreSQL, Kata/QEMU/KVM, Cilium dual-stack, שלושת גדלי המכונה, רכיבים חתומים, קלט מוצפן, ביטול תעודות וניקוי.

**מה נשאר**

- לבחור התקנה ייעודית ולנעול versions/digests של Kubernetes, Kata, Cilium, broker, registry ותצורת תעודות. להקים admission policy, quotas, namespace guard, RuntimeClass, issuer ו־mTLS.
- לחבר ingestion וקלט workload ל־immutable execution plan, כולל commit/repository, approved artifact base, private staging, hash, signature ו־readback. לאפשר צריכה על ידי ה־Pod המדויק.
- להשלים recipient/broker/monitor עצמאיים ביעד. לקשור credential ל־tenant, attempt, scope, epoch ומשך תוקף. revoke חייב להיכנס לתוקף לפני Stop מאושר.
- לחבר opt-in של Runner admission ל־WorkflowEngine ול־queue/startup, כולל plan/profile resolution, durable effects ואיוש של Standard/Large/X-Large. להוסיף פעולות ניהול מוגדרות להפעלה, ביטול, התאוששות וטיפול בריצות תקועות.
- לבדוק תנאי כשל אמיתיים (partition, node loss, cancellation בזמן provision/start, late receipt, החלפת UID, image pull/CSI failure, quota exhaustion, monitor unavailable). לאמת שאין host fallback והגנות נשמרות עד סיום VM מוכח.
- להשלים מדדי התקנה, health/control-plane status, trace cleanup ו־artifact, ותרגיל קצה לקצה של workflow דטרמיניסטי ולאחר מכן מודל מאושר.

**תנאי קבלה:** קלאסטר היעד עצמו מפעיל ריצות מבודדות דרך המסלול הרגיל, עם ראית Runner חתומה, צריכת קלט, מגבלות משאבים, deny-all, ביטול מלא, שחרור ושחזור תחת כשל.

### שלב 8 — Impact, Online Evaluation ולולאת שיפור (P3)

**מה נשאר**

- לפתוח Draft PR בריפוזיטורי בדיקה, לאמת receipt ו־timeline, להוסיף review/comment דרך מסלול מאומת, לבצע merge במנגנון מאושר ולמדוד time-to-merge ו־review count.
- לבצע revert מבוקר ולוודא שהמדד מתקשר ל־SHA/PR הנכון, כולל webhook כפול, אירוע חסר/reconciliation, הרשאה שנשללה ו־PR חיצוני שאינו שייך לריצה.
- לבחור rubric מאושר עם מדדי correctness, output quality, cost, latency ו־safety לפי סוג workflow. להקפיא גרסאות קלט ושופט.
- להריץ שתי גרסאות workflow על אותו מדגם, עם שופט אמיתי tool-free, אישור תקציב ו־ledger. להציג score 0–100, dispersion, cost ו־revision ב־UI.
- למדוד איכות מול benchmark אנושי קבוע ומקרי כישלון. להגדיר כלל קבלה לחשיפת sampling אוטומטי, השוואת גרסאות והצעת שינוי. שינוי workflow עצמו חוזר למנגנון revision/approval.
- לוודא idempotency של evaluation מחדש, quota sampling, הגנת מידע והצגת ראיות מסוננת לפי scope.

**תנאי קבלה:** PR בדיקה אמיתי מתעד lifecycle ושחזור, Online Eval על שתי גרסאות באמצעות judge בפועל, אפשרות השוואה ב־UI ותוצאה שניתן לבקר מבחינת מקור, תקציב ואיכות.

### שלב 9 — תרגול תפעולי, ביצועים, איכות ושחרור סופי

**מה נשאר**

- **בדיקות קצה לקצה:** תרחיש שימוש מלא יצירה → Cron/trigger → תור → clone → script → מודל → review/approval → PR → Impact/Eval → cleanup → reconnect/replay.
- **עומס ופיילוט:** קיבולת, שיהוי, תור, model-provider rate limits, database locks, SSE, גודל trace, storage ועלות. לבדוק את יעדי הפיילוט המאושרים המפורטים בטבלה הבאה.
- **Security ו־recovery:** בדיקת חציית tenants ומחלקות, סודות בלוגים, revoke, signed callbacks/receipts, unexpected effects, restore, הפרדת credentials/backup keys ו־retention.
- **אריזה והפעלה:** גרסאות נעולות, קונפיגורציית environments, secrets custody, readiness probes, upgrade/rollback, health metrics, alerts, runbooks ואחריות תפעולית. לתחום פיילוט יחיד לפני HA או Air-Gap נוספים.
- **Code review:** לעבור על ה־PR השלם, לסגור רגרסיות ונושאי review, לבחון קבצים שעוברים את מגבלת 500 השורות ולהפריד מודולים לפי אחריות במקום פיצול מלאכותי.
- **מסמכים:** לסנכרן AGENTS/CLAUDE, חוזי API, ארכיטקטורה, תצורה ואימות. להוסיף קישורי CI וראיות לנקודות הקבלה.
- **סגירת הגול:** לדרוס סטטוסים רק עם ראיות מתאימות. להציג לבעל המוצר Known Limitations, החלטות שנותרו וסיכום מול כל הדרישות המקוריות. PR סופי וחתימות הקבלה נדרשים לפני הצהרת סיום.

**יעדי הפיילוט שכבר אושרו**

| מדד | יעד |
| --- | --- |
| קיבולת | 4 attempts במקביל בדומיינים שונים, writer אחד לדומיין, soak של 100 ריצות |
| הכנה | p95 עד 120 שניות עד Ready עם images מוכנים וקלט עד 100 MiB |
| הרצה | p95 עד 10 דקות ב־benchmark של 20 משימות, hard deadline של 15 דקות |
| ביטול | חסימת broker actions חדשים עד 5 שניות, ראית termination עד 60 שניות |
| ניקוי | p95 עד 120 שניות אחרי termination, משאב תקוע מוצג עד 60 שניות |
| זמינות | יעד פיילוט 99.5% חודשי בתנאי תשתית מוסכמים |
| שחזור | RPO עד 15 דקות, RTO עד 4 שעות בתרגיל שחזור מלא מבודד |
| שימור | תוכן ריצות 30 ימים, audit 180 ימים, גיבויים מוצפנים 30 ימים |

---

## 3. פערי השוואה רחבים להחלטת היקף

אחד ממסמכי המקור כולל פערי parity נוספים מעבר לרשימת המימוש המפורטת P0–P3. לפני שסוגרים את הגול, יש להחליט אם כל אחד מהם נדרש לפיילוט הנוכחי או לסבב מוצר משלים.

| תחום | מה לבדוק או להשלים אם נדרש |
| --- | --- |
| Visual DAG Builder | לבדוק מה מכוסה ב־Builder הקיים, ולהשלים עריכת drag-and-drop של צמתים וקשתות, undo/redo, ולידציה ושמירת revision לפי צורך |
| Meta-orchestration | goal-oriented supervisor המפעיל workflows מקבילים, wait all/any, ניהול תקציב/ביטול/תוצאה ומסך Trail/Swimlane |
| Git providers | OAuth לפי צורך, Bitbucket ו־Azure DevOps עם sources, publication, least privilege וראיות נפרדות |
| Integrations | Jira, Linear, ClickUp וטריגרים נוספים עם ingress חתום, הרשאות והגנה מ־duplicate delivery |
| Semantic repository index | אינדקס לפי repository/commit ו־tenant, חיפוש מסונן הרשאות ו־invalidate בעת שינוי או revoke |
| Retrospectives | ניתוח כשל חוזר, המלצות מבוססות evaluation ו־impact והצעת revision לשיפור דרך approval |

אלו סעיפים שדורשים אומדן וקריטריוני קבלה מסודרים אם ייכללו בהיקף. השוואת התכונות נועדה לזהות פערים; אין להסיק שהיכולות חסרות לחלוטין רק משום שלא מצאה אותן בדיקת התיעוד הראשונית.

## 4. נקודות החלטה לפני המשך

- **ניתן להמשיך בקוד וב־CI:** שלב 1, הכנות לשלבים 3–9, PostgreSQL ports ומטריצות recovery.
- **תלות מקומית:** הפעלת וירטואליזציה ב־BIOS לפני WSL 2 / Docker במחשב.
- **תלות בתשתית:** סביבת Linux/Kubernetes ייעודית, profile נעול, מנגנון credentials ו־monitor.
- **תלות בגישה/תקציב:** פרויקטי מודל ייעודיים, GitHub App/GitLab/Slack וריפוזיטוריז בדיקה, תקרת שימוש מאושרת.
- **תלות באישור הפעלה:** cutover של נתונים פעילים, Runner ו־pilot מצריכים החלטת בעל המוצר ואחראי התשתית לאחר תרגול מבודד.

## 5. מקורות ותיעוד קבלה

- [מפת הקבלה P0–P3](platform-upgrade-acceptance.md)
- [מצב מסירת Runner ותשתית AI-50](architecture/ai-50-delivery-status.md)
- [יעדי הפיילוט AI-51](architecture/ai-51-pilot-decision.md)
- [סמכות PostgreSQL](architecture/ai-52-current-postgres-authority.md)
- [מיגרציית 77 טבלאות](architecture/ai-52-workflow-history-migration.md)
- [מחזור חיי Runner](architecture/ai-56-runner-lifecycle.md)
- [Git ותלויות](repo-workspaces.md)
- [Runbook תפעולי](operations-runbook.md)
- [Recovery ו־Disaster Recovery](disaster-recovery.md)
- [Impact](workflow-impact.md) ו־[Online Evaluation](workflow-online-evaluation.md)
- [CI האחרון](https://github.com/yarinTag/ai-agents-platform/actions/runs/51666227406), [Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/51666227407), [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/51666227455)
