# Crediblis Backend

FastAPI backend for the Crediblis digital healthcare services platform.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and PostgreSQL.

```bash
uv sync                                   # install dependencies (incl. dev tools)
uv run pre-commit install                 # run lint/format/type checks on every commit
cp .env.example .env                      # then fill in real values
uv run alembic upgrade head               # create tables
uv run python -m app.scripts.seed_locations   # load Nigerian states & LGAs (safe to re-run)
uv run python -m app.scripts.create_director --email ... --phone ... --first-name ... --last-name ...
uv run uvicorn app.main:app --reload      # http://localhost:8000/docs
```

## Quality checks

The pre-commit hook runs ruff, mypy and basic file checks automatically on `git commit`.
CI runs those checks plus migration checks and the full test suite on every PR to `main`.
To run everything by hand:

```bash
uv run ruff format . && uv run ruff check . && uv run mypy app && uv run pytest
```

Tests use in-memory SQLite, so they don't need a running Postgres.

## Conventions

### Response format
Every response, success or error, uses this shape:

```json
{ "status": "success" | "error", "message": "Human-readable message", "data": <any | null> }
```

- Routes return `success_response(data, message, status_code)` from `app.core.responses`.
  Declare `response_model=ApiResponse[YourSchema]` so OpenAPI documents the real shape.
- Errors are **raised**, never returned: `NotFoundError`, `ConflictError`, `ForbiddenError`,
  `UnauthorizedError` or `BadRequestError` from `app.core.exceptions`. The global handlers
  render them in the envelope.
- Validation errors return `422`, with `data` set to `[{"field": "...", "message": "..."}]`.
- Unexpected errors return `500` with a generic message. Details are logged and never sent to the client.

### Layout
```
app/
  core/          config, database, security, responses, exceptions, shared deps
  modules/<x>/   models.py · schemas.py · service.py · router.py
  api.py         registers every module router under /api/v1
  models.py      imports every ORM model (Alembic reads Base.metadata from here)
migrations/      Alembic migrations
tests/
```

- **router**: HTTP only. It parses input, calls the service and wraps the result in `success_response`.
- **service**: business rules and database access. It raises `AppException` subclasses and never builds responses.
- **schemas**: Pydantic models. Always convert ORM objects into a `*Read` schema before returning them,
  so internal fields such as `password_hash` never leak.
- New models must be imported in `app/models.py`. Every schema change needs a migration:
  `uv run alembic revision --autogenerate -m "..."`

### Auth and roles
- JWT bearer tokens: a short-lived access token and a refresh token. `POST /auth/logout` revokes every
  token the user holds, using `token_version`.
- Roles: `director` (superior admin), `admin`, `professional`, `patient`.
  Protect routes with `DirectorUser` / `AdminUser` / `StaffUser` (director or admin) from
  `app.core.deps`, or
  `Depends(require_roles(UserRole.X, ...))` for other combinations.
- Patients self-register through `/auth/register`. The Director creates admins.
  The Director account itself is created with the CLI script.

### Access control
- **State access:** an admin works only in states the Director has approved, either by
  approving the admin's request or by granting states directly (several at once through
  `POST /access/admins/{id}/states`). An admin can cover any number of states. Once a state is
  approved, the admin can do all their duties in it. The Director has access to every state.
- **Clinical records:** only the Director and admins with `can_view_clinical_records` can read them.
- Enforce both with the helpers in `app.modules.access.service`. Never write your own checks:
  - `await ensure_state_access(db, user, state_id)` raises 403 if the user can't act in that state.
  - `await accessible_state_ids(db, user)` returns the allowed state ids for filtering lists
    (`None` means all states).
  - `ensure_clinical_access(user)` raises 403 unless the user may read clinical records.
- **Audit:** call `audit.record(...)` (`app.modules.audit.service`) for every sensitive action,
  before the commit, so the log entry and the change are saved together.
- **Lists:** paginate with `PageParams` / `Page` / `paginate` from `app.core.pagination`.

### Public content
- **URLs:** public pages are read by slug (`/services/{slug}`, `/health-hub/articles/{slug}`).
  Staff screens live under `/manage/...` and use ids, so a slug can never clash with a staff
  route. Make slugs with `slugify` + `unique_slug` from `app.core.text`.
- **Rich text:** HTML from editors (service descriptions, article bodies) is cleaned with
  `sanitize_html` in the input schema, so stored HTML is always safe to render.
- **Uploads:** `POST /media/images` (JPEG, PNG or WebP, up to `MAX_IMAGE_SIZE_MB`). The type is
  read from the file's bytes, never from its name. Files go through the `Storage` interface in
  `app.core.storage`: `STORAGE_BACKEND=local` writes to `MEDIA_ROOT` and the app serves it at
  `/media` (development only); `STORAGE_BACKEND=s3` uploads to `S3_BUCKET`. Other tables
  reference uploads by id (`image_id`, `cover_image_id`). Tests use a fake S3 (moto) and never
  read `.env`.
- **Health Hub:** articles start as drafts. Only the author or the Director can edit, publish,
  unpublish or delete one, and only drafts can be deleted. An article's slug is fixed once it
  has been published, so shared links never break.

### Professionals
- Professionals register through `POST /professionals/register` (account and profile in one
  step), sign in, and upload documents. A practising licence is required before verification.
- Review: `pending` -> `verified` -> `approved`. Applications can also be `rejected` (the
  professional fixes and resubmits) and approved professionals can be `suspended` and
  reinstated. Only staff with access to the professional's state can review them; the Director
  can review everywhere. Every decision is audited.
- Profession, licence number and location are locked once verified.
- Documents live in **private storage** (`app.core.storage.get_private_storage`). They are never
  publicly readable; staff request a link that expires after `SIGNED_URL_EXPIRE_SECONDS`, and
  every link handed out is audited.
- Before referring a patient, use `professionals.service.get_operational` (approved and active).

### Bookings and referrals
- Patients (signed in) book with `POST /bookings`: a catalogue service and/or a complaint, plus
  the details of the person who needs care. Each booking gets a reference such as `CR-7K3Q9X`.
- Booking status: `pending` (waiting for a professional) -> `referred` (waiting for the
  professional to answer) -> `awaiting_payment` (accepted) -> `paid` (staff confirm the
  external payment with `POST /manage/bookings/{id}/confirm-payment`) -> `completed` (case
  note submitted). `cancelled` is possible at any of
  these stages, by the patient or by staff.
- Staff with access to the booking's **state** see it under `/manage/bookings`, set the fee
  (`fee_kobo`, ₦1 = 100 kobo) and refer it to an approved professional in **any** state.
- A booking has at most one active referral (enforced by a partial unique index). If the
  professional declines, or staff withdraw the referral, the booking returns to `pending`. A
  professional who declined can't be referred the same booking again. Referral history is kept.
- Professionals answer under `/professionals/me/referrals`. They see the patient's phone number
  and address only after accepting. Patients see their professional once one has accepted.
- Every step is audited.

### Case notes and follow-ups
- After payment, the accepting professional submits one case note per booking at
  `POST /professionals/me/referrals/{referral_id}/case-note`. This completes the booking. A
  `follow_up_in_days` recommendation schedules a follow-up automatically.
- **Clinical content** is readable only by its author and by staff who have clinical-records
  permission (`PUT /access/admins/{id}/clinical-access`, Director) **and** access to the
  booking's state. Patients and other staff never see it. The list endpoint returns summaries
  without clinical fields. Opening a note in full is audited, and audit entries never contain
  clinical text.
- Review: `submitted` -> `reviewed` (locked), or `returned` with a comment. The professional
  then corrects it with `PATCH` and it goes back to `submitted`.
- Follow-ups (`/manage/follow-ups`) are post-consultation check-ins handled by staff in the
  booking's state: schedule, reschedule, complete with an outcome, or cancel. Filter with
  `overdue=true` or `due_before`. Keep clinical findings in the case note, not the outcome.

### Professional payouts
- When a case note completes a booking, the professional earns `PROFESSIONAL_SHARE_PERCENT` of
  the booking fee (default 100, rounded down to the kobo). Staff can change an unpaid earning's
  amount, with a reason.
- Professionals add the bank account they want to be paid into
  (`PUT /professionals/me/payout-account`, 10-digit NUBAN). Every change is audited, with
  only the last four digits on record. They see their earnings, a summary and their payouts.
- Admins pay professionals **outside the platform** and record each payment with
  `POST /manage/payouts`, listing the earnings it covers. Those earnings are locked while the
  payout is recorded, so they can't be paid twice. Bank details used are copied onto the payout.
  `GET /manage/payouts/balances` lists who is owed money, largest balance first.
- A payout recorded by mistake can be voided; its earnings become unpaid again.
- Scoping follows the **professional's** state (not the booking's), since cross-state referrals
  are allowed. The Director sees all.

### Notifications
- **In-app first.** Events such as a new booking, a referral, payment confirmed, a case note
  returned or a payout recorded create notifications in the same transaction as the change.
  The frontend polls `GET /notifications/unread-count` every 30-60s for the bell badge, and
  uses `GET /notifications`, `POST /notifications/{id}/read` and `POST /notifications/read-all`.
- Staff notifications go to the admins approved for the booking's state (clinical access is
  also required for case notes). If no admin covers the state, the Director gets them. Nobody
  is notified about their own actions.
- **Content rule:** titles and bodies carry booking references at most: never patient names,
  complaints or anything clinical. They're copied into emails.
- **Email fallback.** Each type has a policy (`app/modules/notifications/types.py`):
  - `delayed` (most): emailed if still unread after `NOTIFICATION_EMAIL_DELAY_MINUTES` and the
    user hasn't been active since (`users.last_seen_at`, updated by any signed-in request at
    most once a minute; an open tab polling the badge counts as active);
  - `immediate` (application approved or rejected, suspended, reinstated);
  - `never`.
  Several notifications become one email. Failed sends are retried up to 5 times.
- Email goes through `app.core.email`: `EMAIL_BACKEND=console` logs messages; `smtp` works with
  any SMTP provider. The sending domain needs SPF, DKIM and DMARC records, or mail lands in spam.
- **Background jobs** run on a built-in scheduler (`app/jobs/scheduler.py`): the email job
  every `NOTIFICATION_EMAIL_INTERVAL_SECONDS` (60), and the follow-up reminder daily at
  `FOLLOW_UP_REMINDER_TIME` (07:00 in `APP_TIMEZONE`). Run it one of these ways:
  ```bash
  uv run python -m app.jobs scheduler             # recommended: its own long-running process
  SCHEDULER_ENABLED=true                          # or inside the API (single-process hosting)
  uv run python -m app.jobs notification-emails   # or one run at a time, from external cron
  ```
  Run one scheduler. A second one sends no duplicates (the jobs lock what they claim), it
  just adds queries. With several API workers, use the separate process, not
  `SCHEDULER_ENABLED`.

### Dashboards
- `GET /dashboards/director?date_from=&date_to=` (Director): the generated reports. For a
  period of local dates (default the last 30 days, at most 366): bookings by status, by state
  and per day; consultations; fees confirmed, earnings accrued, payouts and the outstanding
  balance; professionals by status and awaiting review; patients; case notes awaiting review;
  follow-ups pending or overdue; enquiries; and states no admin covers.
- `GET /dashboards/admin` (admin, or the Director for all states): the work waiting in your
  states, as counts plus how long the oldest item has waited. Covers bookings to refer,
  referrals awaiting an answer, bookings awaiting payment or consultation, applications, case
  notes (clinical access only), follow-ups due or overdue, money owed to professionals, open
  enquiries and unread notifications.
- `GET /dashboards/professional` and `GET /dashboards/patient`: their own items at a glance.
- Days follow `APP_TIMEZONE`; timestamps are stored in UTC.

### Payments (Paystack) — implemented, not switched on
- **Current setup:** patients pay outside the platform and staff confirm it with
  `POST /manage/bookings/{id}/confirm-payment`. The Paystack module (`app.modules.payments`)
  is complete and tested but its router is **not mounted**, so nothing calls it. The `payments`
  table exists (migration 0006) so switching on needs no schema change.
- **To switch on online payment:** include `app.modules.payments.router` in `app/api.py`, then:
- Set `PAYSTACK_SECRET_KEY` (use the `sk_test_` key outside production). Without it, payment
  endpoints answer 503. In the Paystack dashboard, set the webhook URL to
  `<API_BASE_URL>/api/v1/payments/paystack/webhook`.
- The patient calls `POST /bookings/{id}/pay` and is sent to the returned `authorization_url`
  (or opens Paystack Popup with `access_code`). Clicking Pay twice reuses the open checkout.
- The result arrives via the signed `charge.success` webhook and/or the frontend calling
  `POST /payments/{reference}/verify` after the redirect. Both paths are idempotent and lock the
  payment row, so duplicates and races are harmless. Never mark a booking paid from the
  redirect alone.
- Money that arrives when it shouldn't (wrong amount, booking cancelled or already paid) is
  recorded and flagged `needs_review`; the booking isn't marked paid. Staff find these with
  `GET /manage/payments?needs_review=true`, refund on Paystack, then `.../resolve`.
- `POST /manage/payments/{id}/verify` re-checks a pending payment if a webhook was missed.
