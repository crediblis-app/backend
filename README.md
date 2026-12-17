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
  professional to answer) -> `awaiting_payment` (accepted). `cancelled` is possible at any of
  these stages, by the patient or by staff.
- Staff with access to the booking's **state** see it under `/manage/bookings`, set the fee
  (`fee_kobo`, ₦1 = 100 kobo) and refer it to an approved professional in **any** state.
- A booking has at most one active referral (enforced by a partial unique index). If the
  professional declines, or staff withdraw the referral, the booking returns to `pending`. A
  professional who declined can't be referred the same booking again. Referral history is kept.
- Professionals answer under `/professionals/me/referrals`. They see the patient's phone number
  and address only after accepting. Patients see their professional once one has accepted.
- Every step is audited.
