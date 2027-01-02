# תוכנית עלייה לאוויר מאובטחת — AI Agents Platform

**תאריך:** 01.01.2027

**מטרה:** להרים את הפלטפורמה לאוויר בדרך הבטוחה, היעילה והאוטומטית ביותר — עם **חבילת התקנה אחת** שתומכת גם בלקוחות שמתחברים בענן שלנו (SaaS / Dedicated), גם בלקוחות שמרימים בענן שלהם (Self-Hosted / BYOC), וגם בשתי רמות ההרצה (**רמה א'**: סוכנים + API/אינטגרציות, ו**רמה ב'**: עריכה והרצת קוד ב-Git Sandboxes) — **בלי עבודה כפולה** ועם מינימום תחזוקת DevOps.

---

## 1. תמונת מצב וממצאי בדיקת הקוד

לפני תכנון הפריסה נבדקו בפועל קבצי התשתית, האבטחה, המסד, התורים וה-Sandboxes בריפוזיטורי. הנה הממצאים הקובעים את הארכיטקטורה:

| רכיב שנבדק | ממצא בפועל בקוד | משמעות לפריסה היום |
| --- | --- | --- |
| מסד נתונים ([persistence.py](../persistence.py), [storage/connection.py](../storage/connection.py)) | הפלטפורמה המלאה עובדת היום על **SQLite במצב WAL** (`busy_timeout=5000`, נתיב קבוע `data/agents_platform.db`). במצב `postgres` ([backend/main.py](../backend/main.py), [backend/queue/run_worker.py](../backend/queue/run_worker.py)) חשופים רק Identity ו-Catalog לקריאה וה-Worker נחסם בכוונה (`RuntimeError`). | יש להריץ מעל **דיסק Block מקומי מהיר ומוצפן של שרת הענן** (NVMe/EBS/PD — לעולם לא NFS/EFS משותף), עם **תהליך API יחיד** (`--workers 1`). |
| `docker-compose.enterprise.yml` הקיים | שבור ומסוכן לשימוש בפרודקשן: מעביר `JWT_SECRET` במקום `JWT_SECRET_KEY`, ממפה Dashboard ל-`3000:80` במקום `8080`, מריץ `start_api.py` עם `reload=True`, חושף פורטים עם `guest:guest`, ומחבר `/var/run/docker.sock` ישירות ל-Worker. | **לא משתמשים בו.** בונים חבילת Production נקייה ומוקשחת תחת `deploy/prod/`. |
| Helm Chart + Kubernetes ([deploy/helm/](../deploy/helm/ai-agents-platform/values.yaml)) | מיועד לפרופיל ה-Enterprise העתידי (PostgreSQL v5 + Kata + Cilium + Air-Gap). היום אינו מריץ Workflows/Workers במצב PostgreSQL וריבוי רפליקות על SQLite גורם להשחתת DB וכפילויות Cron. | שומרים לשלב הסקייל העתידי אחרי השלמת פורט PostgreSQL Execution. |
| ריבוי ארגונים ובידוד ([backend/security/resource_access.py](../backend/security/resource_access.py)) | קיים Multi-Tenancy מלא: ארגונים, מחלקות, תקציבים, מפתחות LLM מוצפנים פר-ארגון ב-AES-256-GCM, ובידוד Fail-Closed בין ארגונים. | מאפשר אירוח Multi-Tenant לרמה א', והרצה מבודדת לחלוטין פר-לקוח לרמה ב'. |
| הרצת קוד ב-Git ([workflows/repo_sandbox.py](../workflows/repo_sandbox.py)) | קיים Sandbox Docker מוקשח (`--network none`, `--cap-drop ALL`, `--read-only`, `no-new-privileges`, Digest-pinned images, ללא נפילה ל-Host). | לרמה ב' מפעילים Docker **רק ב-Worker** (לעולם לא ב-API), ועדיף במופע ייעודי לכל לקוח. |
| הרשמת ארגונים ([backend/api/organizations_auth.py](../backend/api/organizations_auth.py)) | `POST /api/v1/auth/org-register` פתוח לציבור כברירת מחדל כאשר Installation OIDC אינו פעיל. | חובה לשלוט בהרשמה דרך דגל מפורש ו/או OIDC ו/או חסימה ב-Reverse Proxy. |

---

## 2. הארכיטקטורה הנבחרת: "חבילה אחת — שני פרופילים — אפס עבודה כפולה"

כל ההתקנות (אצלנו בענן או בענן של הלקוח) משתמשות **בבדיוק אותה חבילת Docker מוקשחת** (`deploy/prod/`) עם שני פרופילי הפעלה:

### הבחנה בין רמה א' לרמה ב'

- **רמה א' — סוכני AI + אינטגרציות API/MCP (ללא הרצת קוד):**
  הסוכנים פונים למודלים (Direct API) ולכלים חיצוניים (GitHub API, Slack, Telegram, Jira, MCP). **אין `git clone` ואין הרצת קוד על השרת.** אין צורך ב-Docker על השרת לצורך סוכנים.
- **רמה ב' — עריכה והרצת קוד מתוך Git (`Repository Workspaces` ו-`script.run`):**
  ה-Worker מבצע `git clone` למאגר מורשה, מפעיל קונטיינר Sandbox מבודד ונעול ב-SHA-256 Digest, עורך קוד / מריץ בדיקות וסקריפטים, ופותח **Draft Pull Request** ב-GitHub.

### שלושת מודלי החיבור ללקוחות (מתוך אותה חבילה בדיוק)

| מודל הפעלה | איפה רץ השרת? | פרופיל פעיל | למי זה מתאים? | רמת בידוד |
| --- | --- | --- | --- | --- |
| **1. SaaS משותף שלנו** | שרת ענן שלנו (`app.yourdomain.com`) | **רמה א' בלבד** (ללא Docker לסוכנים) | Trial, דמו, וצוותים שעובדים עם סוכנים + API/MCP/Slack/GitHub Read | בידוד אפליקטיבי מלא (Multi-Tenant) ללא סיכון הרצת קוד זר על השרת |
| **2. סביבה ייעודית שלנו (Dedicated Hosted)** | שרת ענן קטן נפרד שלנו לכל לקוח (`client.yourdomain.com`) | **רמה א' + רמה ב'** (`--profile code-sandbox`) | לקוחות עסקיים שרוצים גם עריכת קוד ב-Git ו-PRs בלי לתחזק תשתית בעצמם | **בידוד VM מלא** — שרת, Kernel, DB, מפתח הצפנה ו-Docker נפרדים לכל לקוח |
| **3. התקנה אצל הלקוח (Self-Hosted / BYOC)** | ענן הלקוח (AWS / GCP / Azure / On-Prem) | **רמה א' או א'+ב'** (לפי בחירת הלקוח) | ארגוני Enterprise שדורשים שהנתונים והקוד יישארו בגבולות הרשת שלהם | **מקסימלית** — 100% בשליטת הלקוח |

### תרשים ארכיטקטורה של מופע Production אחד

```mermaid
flowchart TD
    User["דפדפן משתמש / צוות"] -->|"HTTPS TLS 1.3"| CF["Cloudflare (DNS + DDoS + אופציונלי Zero Trust Access)"]
    CF -->|"HTTPS 443 בלבד"| Caddy["Caddy Reverse Proxy (SSL אוטומטי, SSE, ללא Query בלוגים)"]

    subgraph CloudVM["שרת ענן Linux מוקשח (דיסק SSD/NVMe מקומי מוצפן, UFW: 443 בלבד)"]
        Caddy -->|"/"| Dash["Dashboard סטטי (CSP קשיח, Same-Origin)"]
        Caddy -->|"/api/"| API["API Container (non-root, uvicorn --workers 1, ללא Docker)"]
        API <-->|"רשת פנימית בלבד"| RMQ["RabbitMQ (משתמש ייעודי, ללא guest)"]
        RMQ -->|"Queue Jobs"| Worker["Worker Container (non-root, WORKER_CONCURRENCY=4)"]
        API <-->|"Local Volume"| DB[("SQLite WAL + runtime_sessions")]
        Worker <-->|"Local Volume"| DB
        Worker -.->|"פרופיל רמה ב' בלבד"| Sandbox["Ephemeral Docker Repo Sandboxes (Digest-Pinned, --network none, --read-only)"]
        Backup["Backup Job אוטומטי"] -->|"SQLite .backup מוצפן"| DB
    end

    Backup -->|"העלאה מוצפנת"| R2["Cloudflare R2 / S3 (גיבויים מחוץ לשרת)"]
```

---

## 3. בחירת תשתית ענן — "DevOps על טייס אוטומטי"

מכיוון שהיעד הוא **מינימום התעסקות ב-DevOps** ומקסימום אוטומציה ויציבות, הנה השוואת הספקים וההמלצה:

| ספק ענן | עלות משוערת לחודש לשרת (4 vCPU / 8–16 GB RAM) | מורכבות תפעול | שרת בישראל | המלצה |
| --- | --- | --- | --- | --- |
| **Hetzner Cloud** | **~$18–$30** *(כולל גיבויי שרת)* | נמוכה מאוד | לא (גרמניה/פינלנד, ~50ms) | **הבחירה המומלצת להשקה ומופעים ייעודיים** — הכי זול, מהיר, פשוט וצפוי |
| **DigitalOcean** | **~$55–$75** | נמוכה מאוד | לא | חלופה מעולה אם מעדיפים UI ידידותי במיוחד |
| **AWS (EC2 + EBS + S3)** | **~$90–$150** *(Lightsail: ~$44)* | גבוהה | **כן** (`il-central-1`) | מומלץ רק כשנדרש Region ישראל / רגולציה / קרדיטים של סטארטאפ |
| **GCP (Compute Engine)** | **~$80–$135** | בינונית–גבוהה | **כן** (`me-west1`) | חלופה טובה ל-AWS עם Region בישראל |
| **Azure** | **~$90–$150** | גבוהה | **כן** (`israelcentral`) | רלוונטי ללקוחות ארגוניים מבוססי Microsoft |

### סטאק התשתית המומלץ להשקה הראשונה
1. **שרת ענן:** **Hetzner Cloud** (`CPX31` 4 vCPU / 8 GB RAM לרמה א' ~€15/חודש, או `CPX41` 8 vCPU / 16 GB RAM לרמה א'+ב' ~€28/חודש).
2. **הגנת קצה ו-DNS:** **Cloudflare (חינמי)** — DNS, הגנת DDoS, הסתרת IP של השרת, ואופציית **Cloudflare Access** (MFA לפני הכניסה לאתר, חינם עד 50 משתמשים).
3. **גיבויים מחוץ לשרת:** **Cloudflare R2 (חינמי עד 10 GB לחודש, ללא עמלות Egress)** או S3 Bucket מוצפן.
4. **Reverse Proxy + SSL:** **Caddy** בתוך Docker Compose — מנפיק ומחדש תעודות HTTPS אוטומטית בלי שום התעסקות ידנית.
5. **אפס נעילה לספק (Zero Lock-in):** אותה חבילה בדיוק עוברת ב-15 דקות ל-AWS/GCP/Azure בכל רגע שיידרש.

---

## 4. תוכנית העבודה לפי שלבים

### שלב 0 — 4 תיקוני הקשחה הכרחיים בקוד (לפני עלייה לאוויר)

שינויים קטנים ומדויקים על Branch ייעודי (PR-only, כולל Code Review וסנכרון `AGENTS.md`):

1. **כיבוי תיעוד API ציבורי בפרודקשן** ([backend/main.py](../backend/main.py)):
   - כאשר `PLATFORM_DEV_MODE` אינו מופעל, להגדיר `docs_url=None`, `redoc_url=None`, `openapi_url=None`.
2. **מניעת דליפת שגיאות פנימיות ב-HTTP 500** ([backend/security/errors.py](../backend/security/errors.py)):
   - להחליף את `"detail": str(exc)` בתשובת 500 להודעה גנרית (`"Internal server error"`), ולהשאיר את ה-traceback המלא בלוג השרת עם `correlation_id`.
3. **שליטה מפורשת על פתיחת הרשמת ארגונים** ([backend/security/auth.py](../backend/security/auth.py) ו-[backend/api/organizations_auth.py](../backend/api/organizations_auth.py)):
   - להוסיף משתנה `PLATFORM_ALLOW_PUBLIC_ORG_REGISTER` (ברירת מחדל `false` בפרודקשן; `true` במצב Dev או במצב SaaS מפורש). כאשר הוא `false`, הנתיב `POST /api/v1/auth/org-register` מחזיר `403` (לאחר הקמת הארגון הראשוני, או כשעובדים עם OIDC).
4. **תיקון אי-התאמת נתיב Workflow Webhooks** ([backend/security/auth.py](../backend/security/auth.py) מול [backend/api/workflows_execution.py](../backend/api/workflows_execution.py)):
   - לוודא שהפטור מ-JWT תואם לנתיב האמיתי `/api/v1/workflows/webhook/` (יחיד) ולא רק `webhooks/` (רבים).

---

### שלב 1 — בניית חבילת Production Docker מוקשחת (`deploy/prod/`)

תיקייה גנרית אחת בריפוזיטורי שתשמש גם אותנו וגם לקוחות Self-Hosted:

1. **`deploy/prod/Dockerfile.api`**
   - מבוסס `python:3.11-slim` (או בסיס נעול Digest), התקנת תלויות נקייה מ-`uv.lock` / `pyproject.toml`.
   - משתמש לא-פריווילגי `USER 10001:10001`.
   - מריץ ישירות `uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers --no-server-header` (**ללא** `start_api.py` ו**ללא** `reload=True`).
   - **ללא Docker CLI וללא גישה ל-Docker Socket.**
2. **`deploy/prod/Dockerfile.worker`**
   - גרסה בסיסית (רמה א'): `non-root`, מריץ `python -m backend.queue.run_worker`, ללא Docker.
   - גרסת Sandbox (רמה ב'): כוללת Docker CLI + `git` עדכני, רצה רק כשמפעילים `--profile code-sandbox`.
3. **`deploy/prod/Dockerfile.dashboard`**
   - Multi-stage build של `dashboard/` (`npm ci && npm run build`) המגיש קבצים סטטיים בלבד בפורט `8080` כ-`UID 10001`.
4. **`deploy/prod/Dockerfile.sandbox` + `Dockerfile.sandbox-proxy`** (עבור רמה ב')
   - תמונת Sandbox רזה ומאובטחת (`Python 3`, `Node.js`, `bash`, `git`, non-root) שתינעל ב-`@sha256:...` ותוגדר ב-`PLATFORM_SANDBOX_IMAGE`.
   - תמונת Proxy מינימלית (`python3`) נעולה ב-`@sha256:...` עבור `PLATFORM_SANDBOX_PROXY_IMAGE` (למקרה ש-Workflow מגדיר `network allowlist`).
5. **`deploy/prod/Caddyfile`**
   - HTTPS אוטומטי מלא ל-`${DOMAIN}`.
   - Same-Origin: `/` → `dashboard:8080`, `/api/` → `api:8000`.
   - תמיכה מלאה ב-SSE (`/api/v1/events/stream`, `/api/v1/tasks/*/stream`, `/api/v1/workflows/*/stream`) עם `flush_interval -1` (ללא buffering).
   - **הסתרת Query Strings מהלוגים** (מונע דליפת `?token=<jwt>` של SSE ללוגים).
   - חסימת `/docs`, `/redoc`, `/openapi.json` בקצה (`404`).
   - כותרות אבטחה: `Strict-Transport-Security`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy` קשיח.
   - הגבלת גוף בקשה `64 KiB` לנתיבי Webhooks (`/api/v1/channel-ingress/*`, `/api/v1/ticketing-ingress/*`).
6. **`deploy/prod/docker-compose.prod.yml`**
   - רשת פנימית מבודדת (`internal`) — **רק Caddy חושף פורטים `80`/`443`**.
   - `rabbitmq`: משתמש וסיסמה חזקים מ-`.env` (ללא `guest`), ללא חשיפת פורטים החוצה, healthcheck תקין.
   - `api`: עם `PLATFORM_DISABLED_CAPABILITIES=queue-worker`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, ו-healthcheck על `/health/ready`.
   - `worker` (רמה א' כברירת מחדל) / `worker-sandbox` (מופעל רק עם `--profile code-sandbox` עבור רמה ב', עם `WORKER_CONCURRENCY=4`).
   - `backup`: שירות גיבוי אוטומטי מתוזמן ל-SQLite (`.backup` מוצפן + העלאה ל-R2/S3).

---

### שלב 2 — אוטומציה גנרית ("טייס אוטומטי" ב-4 סקריפטים)

כדי שגם בלי ניסיון DevOps וגם בהפעלה אוטומטית/אגנטית הכל יעבוד בצורה בטוחה וחזרית:

| סקריפט | תפקיד | איך עובד |
| --- | --- | --- |
| `deploy/prod/init.sh` | אשף הקמה ראשונית (אינטראקטיבי או עם דגלים לאוטומציה) | מבקש דומיין + מצב הפעלה (`saas` או `dedicated`) + האם להפעיל רמה ב' (`code-sandbox`). מייצר אוטומטית `JWT_SECRET_KEY`, `PLATFORM_SECRETS_KEY`, `PLATFORM_REPO_DEPS_CACHE_KEY` וסיסמת RabbitMQ, מגדיר הרשאות `0600`, ובונה/נועל Digest לתמונות ה-Sandbox אם נבחר רמה ב'. |
| `deploy/prod/upgrade.sh` | שדרוג גרסה בטוח | מבצע גיבוי SQLite מיידי לפני שדרוג, מושך/בונה גרסה חדשה, מפעיל מחדש בצורה מסודרת, בודק `/health/ready`, ומחזיר התראה/Rollback אם העלייה נכשלה. |
| `deploy/prod/backup.sh` ו-`restore.sh` | גיבוי ושחזור עקבי | משתמש ב-`sqlite3 ... ".backup ..."` (לעולם לא `cp` על DB פתוח), מצפין את הארכיון ושולח ל-Cloudflare R2 / S3. סקריפט השחזור עוצר כותבים, מאמת שלמות DB ומנחה בבדיקת פענוח סודות. |
| `deploy/prod/doctor.sh` | בדיקת בריאות ואבטחה אוטומטית | מוודא אוטומטית: רק פורטים `80`/`443` פתוחים, HTTPS פעיל, `/health/ready` מחזיר 200, `/docs` חסום, `PLATFORM_DEV_MODE` כבוי, הרשאות `.env` תקינות (`0600`), RabbitMQ מחובר, ותמונת Sandbox נעולה ב-Digest (אם רמה ב' פעילה). |

---

### שלב 3 — הקמת השרת הראשון בענן (15 דקות בפועל)

1. פתיחת שרת **Ubuntu 24.04 LTS** ב-Hetzner Cloud (או DigitalOcean / AWS).
2. הגדרת **Cloud Firewall** בממשק הספק:
   - Inbound פתוח **רק** לפורטים `443/TCP`, `80/TCP` (ל-ACME redirect של Caddy), ו-`22/TCP` **רק מה-IP שלך** (SSH Key בלבד, ללא סיסמה).
   - חסימת כל שאר הפורטים.
3. הפניית רשומת `A` ב-Cloudflare עבור `app.yourdomain.com` ל-IP של השרת.
4. התקנת Docker Engine על השרת (והפעלת `userns-remap` אם מפעילים רמה ב').
5. הרצת:
   ```bash
   ./deploy/prod/init.sh
   docker compose -f deploy/prod/docker-compose.prod.yml up -d
   ./deploy/prod/doctor.sh
   ```
6. גיבוי עותק של `PLATFORM_SECRETS_KEY` בכספת סיסמאות ארגונית / KMS (**בנפרד מגיבויי ה-DB**).

---

### שלב 4 — הגדרות אבטחה, זהויות, תקציבים ו-GitHub לאחר העלייה

1. **נעילת כניסה וזהויות:**
   - **לסביבה ייעודית / Self-Hosted (מומלץ ביותר):** חיבור **Installation OIDC** ([docs/installation-oidc.md](installation-oidc.md)) מול IdP ארגוני (Entra ID / Okta / Google Workspace / Keycloak) — נועל אוטומטית סיסמאות, נועל `org-register`, ומגביל סשנים ל-15 דקות.
   - **אם מתחילים בלי IdP:** יצירת הארגון והאדמין הראשי מיד בהתקנה, ווידוא ש-`PLATFORM_ALLOW_PUBLIC_ORG_REGISTER=false` (אלא אם זו סביבת SaaS עם הרשמה פתוחה), והפעלת **Cloudflare Access** (MFA) בחזית לפיילוטים פרטיים.
2. **הגדרת ספקי AI ותקציבים (FinOps Safety):**
   - הזנת מפתחות ה-LLM (`direct_anthropic`, `direct_openai`, וכו') **דרך Runtime Settings של הארגון** (מוצפן פר-ארגון ב-AES-256-GCM).
   - הגדרת `PLATFORM_MODEL_PRICING_JSON` עם מחירי המודלים המדויקים לצורך אכיפת תקציב מחלקתי.
   - הגדרת **Hard Spend Cap גם אצל ספק ה-LLM עצמו** (Anthropic/OpenAI Console) כשכבת הגנה שנייה.
3. **אבטחת סוכנים ו-GitHub (רמה ב'):**
   - השארת `PLATFORM_DANGEROUSLY_SKIP_PERMISSIONS=false` תמיד.
   - **לא להעניק כלי `Bash`** לסוכנים מחוץ ל-Repo Sandbox המוקשח.
   - חיבור GitHub באמצעות **GitHub App** עם הרשאות מינימליות ([docs/repo-workspaces.md](repo-workspaces.md)).
   - הפעלת **Branch Protection** על `main` ב-GitHub, ווידוא ש-GitHub Actions לא חושף Secrets לענפי `agent/*`.
4. **ערוצים ו-Webhooks (Slack / Telegram):**
   - ב-Slack: עדיפות ל-**Slack Socket Mode** (אפס צורך בפתיחת Webhook ציבורי).
   - אם פותחים Webhooks ציבוריים: להגדיר `PLATFORM_INGRESS_PUBLIC_URL=https://app.yourdomain.com` ולוודא חתימת HMAC בכל קונקטור.

---

## 5. צ'קליסט קבלה לפני פתיחה למשתמשים (Go-Live Checklist)

- [ ] `./deploy/prod/doctor.sh` עובר ב-100% ללא אזהרות.
- [ ] `GET https://your-domain/health/ready` מחזיר `200 {"status":"ready"}`.
- [ ] `GET https://your-domain/docs` ו-`/openapi.json` מחזירים `404`.
- [ ] במצב Dedicated/Self-Hosted: `POST /api/v1/auth/org-register` מחזיר `403`.
- [ ] סריקת פורטים חיצונית מאשרת שרק `80`/`443` נגישים (שום חשיפה של `8000`, `5672`, `15672`).
- [ ] בדיקת לוגי Caddy מוודאת שאין שום `token=` או כותרת `Authorization` בלוגים.
- [ ] התחברות לדשבורד, חיבור SSE בזמן אמת (Mini-Chat / Workflow Logs), והרצת Workflow בדיקה עם תקציב מוגבל עוברים בהצלחה.
- [ ] (לרמה ב') הרצת `git.clone` + `script.run` / עריכת קוד ב-Sandbox מסתיימת ב-`RELEASED` והקונטיינר הזמני נמחק לחלוטין.
- [ ] תרגיל שחזור מלא (`restore.sh`) על שרת בדיקה ריק מאמת שה-DB תקין ומפתחות ה-LLM מתפענחים בהצלחה עם `PLATFORM_SECRETS_KEY`.

---

## 6. טבלת משתני סביבה קריטיים לפרודקשן

| משתנה | חובה? | תיאור |
| --- | --- | --- |
| `DOMAIN` | כן | הדומיין של ההתקנה (משמש את Caddy ל-HTTPS אוטומטי) |
| `JWT_SECRET_KEY` | כן | מפתח אקראי באורך 48–64 תווים (לפחות 32) |
| `PLATFORM_SECRETS_KEY` | כן | 32 בייטים אקראיים ב-Base64 (מפתח ראשי AES-256-GCM — **לגבות בנפרד מה-DB!**) |
| `PLATFORM_CORS_ORIGINS` | כן | הדומיין המדויק ב-HTTPS בלבד (ללא `*`) |
| `RABBITMQ_URL` | כן | כתובת פנימית עם משתמש וסיסמה חזקים (`amqp://agents_app:...@rabbitmq:5672/agents_vhost`) |
| `PLATFORM_DISABLED_CAPABILITIES` | כן (ב-API) | `queue-worker` — מפריד את עיבוד התורים ל-Worker הייעודי |
| `PLATFORM_ALLOW_PUBLIC_ORG_REGISTER` | כן | `false` ב-Dedicated/Self-Hosted, `true` רק אם מפעילים הרשמת SaaS פתוחה |
| `PLATFORM_WORKSPACE_ROOTS` | כן | נתיב ייעודי מבודד לתיקיות עבודה (לעולם לא `/` או תיקיית הבית) |
| `PLATFORM_DANGEROUSLY_SKIP_PERMISSIONS` | כן | תמיד `false` |
| `PLATFORM_MODEL_PRICING_JSON` | כן | מחירי Input/Output למודלים לצורך אכיפת תקציבים |
| `PLATFORM_SANDBOX_IMAGE` | רק לרמה ב' | תמונת Sandbox נעולה ב-Digest (`name@sha256:...`) |
| `PLATFORM_SANDBOX_PROXY_IMAGE` | אופציונלי לרמה ב' | תמונת Proxy נעולה ב-Digest אם משתמשים ב-Network Allowlist |
| `PLATFORM_REPO_DEPS_CACHE_KEY` | אופציונלי לרמה ב' | 32 בייטים אקראיים ב-Base64 להצפנת מטמון תלויות |
| `PLATFORM_INGRESS_PUBLIC_URL` | רק ל-Webhooks | מקור HTTPS ציבורי לקבלת Webhooks מ-Slack/Telegram/GitHub |

---

## 7. מפת דרכים עתידית (אפס עבודה שתיזרק לפח)

- **שלב 1 (עכשיו):** חבילת `deploy/prod/` (Docker + Caddy + SQLite WAL + RabbitMQ + R2 Backups) — מאפשרת לעלות לאוויר תוך ימים בודדים, למכור גם SaaS (רמה א') וגם Dedicated/Self-Hosted (רמה א'+ב') בביטחון מלא.
- **שלב 2 (סקייל ללקוחות Enterprise גדולים):** לאחר השלמת פורט PostgreSQL Execution & Worker Dispatch ([AI-52/55](architecture/ai-50-delivery-status.md)) והפעלת Kubernetes Kata/Cilium Runner ([AI-53/56](architecture/ai-53-sandbox-isolation.md)), עוברים עבור ארגוני Enterprise גדולים ל-Helm Chart הקיים ב-[deploy/helm/ai-agents-platform/](../deploy/helm/ai-agents-platform/values.yaml) — תוך שימוש חוזר מלא בכל תיקוני האבטחה, תמונות ה-Docker, ה-OIDC וה-Secrets שנבנו בשלב 1.
