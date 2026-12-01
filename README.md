# Crediblis Backend

FastAPI backend for the Crediblis digital healthcare services platform.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and PostgreSQL.

```bash
uv sync                                   # install dependencies (incl. dev tools)
uv run pre-commit install                 # run lint/format/type checks on every commit
cp .env.example .env                      # then fill in real values
uv run alembic upgrade head               # create tables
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
  Protect routes with `Depends(require_roles(UserRole.X, ...))`.
- Patients self-register through `/auth/register`. The Director creates admins.
  The Director account itself is created with the CLI script.
