"""HTTP API + static front-end.

Routes stay thin: they authenticate, authorise and validate, then hand off to the
RecoveryCoordinator, which owns all workflow logic.
"""
# NOTE: no `from __future__ import annotations` here: FastAPI must resolve the
# Annotated dependency aliases defined inside create_app() at runtime.
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agents.base import AgentContext
from app.agents.coordinator import RecoveryCoordinator, WorkflowError
from app.agents.intake import ItemReport
from app.agents.llm import ClaudeClient
from app.config import BASE_DIR, Settings, settings as default_settings
from app.db import Repository, connect, init_db
from app.domain import CATEGORIES, LOCATIONS, ItemKind, ItemStatus
from app.features.image import InvalidImageError
from app.schemas import (
    AnswersIn,
    ConfirmReturnIn,
    LoginIn,
    RegisterIn,
    owner_item,
    public_event,
    public_item,
    public_match,
    public_user,
)
from app.security import (
    DUMMY_PASSWORD_HASH,
    RateLimiter,
    create_token,
    hash_password,
    read_token,
    verify_password,
)

log = logging.getLogger(__name__)
COOKIE_NAME = "lf_session"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
STATIC_DIR = BASE_DIR / "static"

CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


def create_app(config: Settings | None = None) -> FastAPI:
    cfg = config or default_settings
    init_db(cfg.database_path)
    cfg.upload_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="Lost & Found Detective", version="1.0.0",
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.state.settings = cfg
    app.state.llm = ClaudeClient(cfg)
    app.state.auth_limiter = RateLimiter(cfg.auth_rate_limit, cfg.auth_rate_window_s)
    app.state.action_limiter = RateLimiter(20, 60)

    # -- middleware ---------------------------------------------------------------
    @app.middleware("http")
    async def security_middleware(request: Request, call_next: Any) -> Response:
        # CSRF defence-in-depth on top of SameSite=Strict cookies: browsers cannot send
        # this custom header cross-origin without a CORS pre-flight, which we never allow.
        if (request.method not in SAFE_METHODS and request.url.path.startswith("/api/")
                and request.headers.get("x-requested-with") != "fetch"):
            return JSONResponse({"detail": "Missing X-Requested-With header"}, status_code=403)
        response: Response = await call_next(request)
        if request.url.path != "/api/docs":  # Swagger UI loads its assets from a CDN
            response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=()"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # -- dependencies ---------------------------------------------------------------
    def get_repo() -> Iterator[Repository]:
        with connect(cfg.database_path) as repo:
            yield repo

    Repo = Annotated[Repository, Depends(get_repo)]

    def current_user(request: Request, repo: Repo) -> dict[str, Any]:
        token = request.cookies.get(COOKIE_NAME)
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
        user_id = read_token(token, cfg.secret_key) if token else None
        user = repo.get_user(user_id) if user_id else None
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in")
        return user

    User = Annotated[dict[str, Any], Depends(current_user)]

    def coordinator(repo: Repo) -> RecoveryCoordinator:
        return RecoveryCoordinator(AgentContext(repo=repo, settings=cfg, llm=app.state.llm))

    Coordinator = Annotated[RecoveryCoordinator, Depends(coordinator)]

    def rate_limit(limiter: RateLimiter, request: Request, scope: str) -> None:
        client = request.client.host if request.client else "unknown"
        if not limiter.allow(f"{client}:{scope}"):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts — please wait a minute")

    def load_match(repo: Repository, match_id: int, user: dict[str, Any]) -> tuple[dict, dict, dict, str]:
        """Fetch a match and decide the viewer's role. 404 (not 403) hides existence from outsiders."""
        match = repo.get_match(match_id)
        if match:
            lost, found = repo.get_item(match["lost_id"]), repo.get_item(match["found_id"])
            if lost and found:
                if lost["owner_id"] == user["id"]:
                    return match, lost, found, "owner"
                if found["owner_id"] == user["id"]:
                    return match, lost, found, "finder"
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Match not found")

    def set_session(response: Response, user_id: int) -> None:
        response.set_cookie(COOKIE_NAME, create_token(user_id, cfg.secret_key, cfg.token_ttl_seconds),
                            max_age=cfg.token_ttl_seconds, httponly=True, samesite="strict",
                            secure=cfg.cookie_secure, path="/")

    # -- auth ---------------------------------------------------------------------------
    @app.post("/api/auth/register", status_code=201)
    def register(body: RegisterIn, request: Request, response: Response, repo: Repo) -> dict:
        rate_limit(app.state.auth_limiter, request, "auth")
        if repo.get_user_by_email(body.email):
            raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
        role = "admin" if body.email in cfg.admin_emails else "member"
        user_id = repo.create_user(body.email, body.name, hash_password(body.password), role)
        set_session(response, user_id)
        return public_user(repo.get_user(user_id))  # type: ignore[arg-type]

    @app.post("/api/auth/login")
    def login(body: LoginIn, request: Request, response: Response, repo: Repo) -> dict:
        rate_limit(app.state.auth_limiter, request, "auth")
        user = repo.get_user_by_email(body.email.strip().lower())
        # Always run the hash so response time doesn't reveal which emails exist.
        valid = verify_password(body.password, user["password_hash"] if user else DUMMY_PASSWORD_HASH)
        if not user or not valid:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
        set_session(response, user["id"])
        return public_user(user)

    @app.post("/api/auth/logout", status_code=204)
    def logout(response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, path="/")

    @app.get("/api/me")
    def me(user: User) -> dict:
        return public_user(user)

    # -- reference data ------------------------------------------------------------------
    @app.get("/api/meta")
    def meta() -> dict:
        return {"categories": CATEGORIES, "locations": LOCATIONS, "ai_enabled": app.state.llm.available}

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    # -- items -----------------------------------------------------------------------------
    @app.post("/api/items", status_code=201)
    def create_item(  # sync: image analysis is CPU-bound, so it runs in the worker pool, not the event loop
        user: User,
        coord: Coordinator,
        request: Request,
        kind: Annotated[ItemKind, Form()],
        title: Annotated[str, Form(min_length=3, max_length=80)],
        description: Annotated[str, Form(min_length=10, max_length=1000)],
        location: Annotated[str, Form(max_length=60)],
        occurred_at: Annotated[datetime, Form()],
        location_detail: Annotated[str, Form(max_length=120)] = "",
        category: Annotated[str, Form(max_length=30)] = "",
        secret_details: Annotated[str, Form(max_length=500)] = "",
        image: Annotated[UploadFile | None, File()] = None,
    ) -> dict:
        rate_limit(app.state.action_limiter, request, "report")
        if location not in LOCATIONS:
            raise HTTPException(422, "Unknown location")
        if category and category not in CATEGORIES:
            raise HTTPException(422, "Unknown category")
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        if occurred_at > datetime.now(UTC) + timedelta(hours=1):
            raise HTTPException(422, "Date/time cannot be in the future")
        if kind == ItemKind.FOUND and len(secret_details.strip()) < 8:
            raise HTTPException(422, "Add at least one private identifying detail so we can verify the owner")

        raw = None
        if image is not None and image.filename:
            raw = image.file.read(cfg.max_upload_bytes + 1)
            if len(raw) > cfg.max_upload_bytes:
                raise HTTPException(413, f"Image must be under {cfg.max_upload_bytes // (1024 * 1024)} MB")

        report = ItemReport(kind=kind, owner_id=user["id"], title=title.strip(), description=description.strip(),
                            location=location, location_detail=location_detail.strip(), occurred_at=occurred_at,
                            category=category or None, secret_details=secret_details.strip())
        try:
            item = coord.submit_report(report, raw)
        except InvalidImageError as exc:
            raise HTTPException(422, str(exc)) from exc
        return item_with_matches(coord.ctx.repo, item)

    def item_with_matches(repo: Repository, item: dict[str, Any]) -> dict:
        matches = []
        for m in repo.matches_for_item(item["id"]):
            other_id = m["found_id"] if item["kind"] == ItemKind.LOST else m["lost_id"]
            other = repo.get_item(other_id)
            if other:
                role = "owner" if item["kind"] == ItemKind.LOST else "finder"
                matches.append(public_match(m, other, role))
        return {**owner_item(item), "matches": matches}

    @app.get("/api/items/mine")
    def my_items(user: User, repo: Repo) -> list[dict]:
        return [item_with_matches(repo, i) for i in repo.list_items(owner_id=user["id"])]

    @app.get("/api/items/found")
    def browse_found(user: User, repo: Repo, category: str | None = None) -> list[dict]:
        items = repo.list_items(kind=ItemKind.FOUND.value,
                                statuses=[ItemStatus.OPEN.value, ItemStatus.MATCHED.value])
        if category:
            items = [i for i in items if i["category"] == category]
        return [public_item(i) for i in items]

    @app.get("/api/items/{item_id}")
    def item_detail(item_id: int, user: User, repo: Repo) -> dict:
        item = repo.get_item(item_id)
        if not item:
            raise HTTPException(404, "Item not found")
        if item["owner_id"] == user["id"]:
            detail = item_with_matches(repo, item)
            detail["timeline"] = [public_event(e) for e in repo.events_for(
                item_ids=[item_id], match_ids=[m["id"] for m in detail["matches"]])]
            return detail
        if item["kind"] == ItemKind.FOUND:
            return public_item(item)
        raise HTTPException(404, "Item not found")  # lost reports are private to their owner

    @app.post("/api/items/{item_id}/close")
    def close_item(item_id: int, user: User, repo: Repo) -> dict:
        item = repo.get_item(item_id)
        if not item or item["owner_id"] != user["id"]:
            raise HTTPException(404, "Item not found")
        if item["status"] not in (ItemStatus.OPEN, ItemStatus.MATCHED):
            raise HTTPException(409, f"Item is already {item['status']}")
        repo.set_item_status(item_id, ItemStatus.CLOSED.value)
        repo.log_event("Coordinator", "close", "Reporter withdrew the report.", item_id=item_id)
        return {"status": "closed"}

    # -- matches & recovery workflow ---------------------------------------------------------
    @app.get("/api/matches/{match_id}")
    def match_detail(match_id: int, user: User, repo: Repo) -> dict:
        match, lost, found, role = load_match(repo, match_id, user)
        counterpart = found if role == "owner" else lost
        verification = repo.get_verification(match_id)
        handover = repo.get_handover(match_id)
        return {
            **public_match(match, counterpart, role),
            "my_item": owner_item(lost if role == "owner" else found),
            "questions": [q["question"] for q in verification["questions"]] if verification else [],
            "attempts_left": (cfg.max_verification_attempts - verification["attempts"]) if verification
            else cfg.max_verification_attempts,
            "pickup_point": handover["pickup_point"] if handover else None,
            "timeline": [public_event(e) for e in repo.events_for(match_ids=[match_id])],
        }

    @app.post("/api/matches/{match_id}/claim")
    def claim(match_id: int, user: User, repo: Repo, coord: Coordinator) -> dict:
        match, _, _, role = load_match(repo, match_id, user)
        if role != "owner":
            raise HTTPException(403, "Only the person who reported the loss can claim")
        try:
            return {"questions": coord.start_claim(match)}
        except WorkflowError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/matches/{match_id}/answers")
    def answer(match_id: int, body: AnswersIn, request: Request, user: User, repo: Repo,
               coord: Coordinator) -> dict:
        rate_limit(app.state.action_limiter, request, "verify")
        match, _, _, role = load_match(repo, match_id, user)
        if role != "owner":
            raise HTTPException(403, "Only the person who reported the loss can answer")
        try:
            result, code = coord.submit_answers(match, body.answers)
        except WorkflowError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"passed": result.passed, "score": round(result.score, 2),
                "attempts_left": result.attempts_left, "pickup_code": code}

    @app.post("/api/matches/{match_id}/dismiss")
    def dismiss(match_id: int, user: User, repo: Repo, coord: Coordinator) -> dict:
        match, _, _, role = load_match(repo, match_id, user)
        if role != "owner":
            raise HTTPException(403, "Only the person who reported the loss can dismiss")
        try:
            coord.dismiss(match)
        except WorkflowError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "dismissed"}

    @app.post("/api/matches/{match_id}/confirm-return")
    def confirm_return(match_id: int, body: ConfirmReturnIn, request: Request, user: User, repo: Repo,
                       coord: Coordinator) -> dict:
        rate_limit(app.state.auth_limiter, request, "pickup-code")  # 6-digit codes must not be brute-forced
        match, _, _, role = load_match(repo, match_id, user)
        if role != "finder":
            raise HTTPException(403, "Only the finder confirms the hand-over")
        try:
            coord.confirm_return(match, body.code)
        except WorkflowError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "returned"}

    # -- notifications -----------------------------------------------------------------------
    @app.get("/api/notifications")
    def notifications(user: User, repo: Repo) -> list[dict]:
        return [{k: n[k] for k in ("id", "kind", "message", "match_id", "is_read", "created_at")}
                for n in repo.list_notifications(user["id"])]

    @app.post("/api/notifications/read", status_code=204)
    def mark_read(user: User, repo: Repo) -> None:
        repo.mark_notifications_read(user["id"])

    # -- admin -------------------------------------------------------------------------------
    @app.get("/api/admin/overview")
    def admin_overview(user: User, repo: Repo) -> dict:
        if user["role"] != "admin":
            raise HTTPException(403, "Admins only")
        return {"stats": repo.stats(), "events": [public_event(e) for e in repo.recent_events(100)]}

    # -- static ------------------------------------------------------------------------------
    app.mount("/uploads", StaticFiles(directory=cfg.upload_dir), name="uploads")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
