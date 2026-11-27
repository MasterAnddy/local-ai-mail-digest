from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from config import AppConfig, build_account_from_form, load_config
from export_utils import export_records
from rules_engine import RulesEngine
from storage import Storage
from ui_i18n import _HtmlLangValue, html_lang, register_jinja_filters, translator
from weekly_learning import WeeklyLearningEngine

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
DEFAULT_SCHEME_PORTS = {"http": 80, "https": 443}


def _parse_origin_triple(scheme: str, netloc: str) -> tuple[str, str, int | None] | None:
    cleaned_scheme = (scheme or "").strip().lower()
    cleaned_netloc = (netloc or "").strip()
    if not cleaned_scheme or not cleaned_netloc:
        return None
    try:
        parsed = urlsplit(f"{cleaned_scheme}://{cleaned_netloc}")
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        return None
    effective_port = port if port is not None else DEFAULT_SCHEME_PORTS.get(cleaned_scheme)
    return (cleaned_scheme, hostname.lower(), effective_port)


def is_same_origin_request(
    method: str,
    headers: Mapping[str, str],
    scheme: str = "http",
) -> bool:
    """Return True if the request is safe or comes from the same origin.

    For POST/PUT/PATCH/DELETE:
    - When `Origin` is present, its scheme+host+port must equal `scheme` + `Host`.
    - When `Origin` is absent and `Referer` is present, apply the same check to `Referer`.
    - When both are absent, allow (non-browser clients).
    """
    if (method or "").strip().upper() not in STATE_CHANGING_METHODS:
        return True
    lowered = {str(key).lower(): str(val).strip() for key, val in (headers or {}).items()}
    origin = lowered.get("origin", "")
    referer = lowered.get("referer", "")
    if origin:
        if origin.lower() == "null":
            return False
        parsed = urlsplit(origin)
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            return False
        actual = _parse_origin_triple(parsed.scheme, parsed.netloc)
    elif referer:
        parsed = urlsplit(referer)
        actual = _parse_origin_triple(parsed.scheme, parsed.netloc)
    else:
        return True

    if actual is None:
        return False
    host = lowered.get("host", "")
    expected = _parse_origin_triple(scheme, host)
    return expected is not None and actual == expected


def create_app(config: AppConfig | None = None) -> FastAPI:
    config = config or load_config(allow_empty_accounts=True)
    storage = Storage(config.database_path)
    storage.init_db()
    rules_engine = RulesEngine(config.rules_path, config.generated_rules_path)
    learner = WeeklyLearningEngine(storage, rules_engine)
    templates = Jinja2Templates(directory=str(config.project_dir / "templates"))
    templates.env.globals["t"] = translator(config.ui_lang)
    templates.env.globals["ui_lang"] = config.ui_lang
    templates.env.globals["html_lang"] = _HtmlLangValue(html_lang(config.ui_lang))
    register_jinja_filters(templates.env, ui_lang=config.ui_lang, timezone_name=config.timezone)

    app = FastAPI(title="Local AI Mail Digest")
    app.state.config = config
    app.state.storage = storage
    app.state.rules_engine = rules_engine
    app.state.learner = learner

    @app.middleware("http")
    async def enforce_same_origin(request: Request, call_next):
        if not is_same_origin_request(request.method, request.headers, request.url.scheme):
            return HTMLResponse("禁止跨站请求", status_code=403)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def index(
        request: Request,
        account: str | None = None,
        importance: str | None = None,
        phishing: str | None = None,
        q: str | None = None,
        unread_only: bool = False,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> HTMLResponse:
        rows = storage.list_email_rows(
            account_name=account or None,
            importance_level=importance or None,
            phishing_risk=phishing or None,
            search=q or None,
            unread_only=unread_only,
            from_date=from_date or None,
            to_date=to_date or None,
            limit=500,
            tz=config.timezone,
        )
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "request": request,
                "rows": rows,
                "accounts": storage.list_accounts(include_disabled=True),
                "filters": {
                    "account": account or "",
                    "importance": importance or "",
                    "phishing": phishing or "",
                    "q": q or "",
                    "unread_only": unread_only,
                    "from_date": from_date or "",
                    "to_date": to_date or "",
                },
            },
        )

    @app.get("/email/{email_id}", response_class=HTMLResponse)
    def email_detail(request: Request, email_id: int) -> HTMLResponse:
        row = storage.get_email_detail(email_id)
        if not row:
            return HTMLResponse("邮件不存在", status_code=404)
        return templates.TemplateResponse(request, "detail.html", {"request": request, "email": row})

    @app.post("/email/{email_id}/update")
    def update_email(
        email_id: int,
        importance_level: str = Form(...),
        phishing_risk: str = Form(...),
        note: str = Form(""),
    ) -> Response:
        try:
            storage.apply_manual_correction(email_id, importance_level, phishing_risk, note)
        except ValueError as exc:
            return HTMLResponse(str(exc), status_code=400)
        return RedirectResponse(url=f"/email/{email_id}", status_code=303)

    @app.get("/accounts", response_class=HTMLResponse)
    def accounts_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "accounts.html",
            {
                "request": request,
                "accounts": storage.list_accounts(include_disabled=True),
                "telegram_enabled": config.telegram.enabled,
                "ollama_base_url": config.model.ollama_base_url,
                "ollama_primary_model": config.model.primary_model,
            },
        )

    @app.post("/accounts/save")
    def save_account(
        name: str = Form(...),
        email_address: str = Form(...),
        username: str = Form(...),
        imap_host: str = Form(...),
        imap_port: int = Form(993),
        password: str = Form(""),
        login_mode: str = Form("password"),
        enabled: str = Form("true"),
        folder: str = Form("INBOX"),
        use_ssl: str = Form("true"),
        vip_senders: str = Form(""),
        vip_domains: str = Form(""),
        whitelist_senders: str = Form(""),
        whitelist_domains: str = Form(""),
        blacklist_senders: str = Form(""),
        blacklist_domains: str = Form(""),
    ) -> RedirectResponse:
        account = build_account_from_form(
            {
                "name": name,
                "email_address": email_address,
                "username": username,
                "imap_host": imap_host,
                "imap_port": imap_port,
                "password": password,
                "login_mode": login_mode,
                "enabled": enabled,
                "folder": folder,
                "use_ssl": use_ssl,
                "vip_senders": vip_senders,
                "vip_domains": vip_domains,
                "whitelist_senders": whitelist_senders,
                "whitelist_domains": whitelist_domains,
                "blacklist_senders": blacklist_senders,
                "blacklist_domains": blacklist_domains,
            }
        )
        storage.upsert_account(account)
        return RedirectResponse(url="/accounts", status_code=303)

    @app.post("/accounts/{account_email}/delete")
    def delete_account(account_email: str) -> RedirectResponse:
        storage.delete_accounts_by_email([account_email])
        return RedirectResponse(url="/accounts", status_code=303)

    @app.get("/rules", response_class=HTMLResponse)
    def rules_page(request: Request) -> HTMLResponse:
        base_rules, generated_rules = rules_engine.read_documents()
        return templates.TemplateResponse(
            request,
            "rules.html",
            {
                "request": request,
                "base_rules": base_rules,
                "generated_rules": generated_rules,
                "accounts": storage.list_accounts(include_disabled=True),
            },
        )

    @app.post("/rules/add")
    def add_rule(
        list_name: str = Form(...),
        value: str = Form(...),
        scope: str = Form("global"),
        account_name: str = Form(""),
    ) -> Response:
        try:
            rules_engine.append_list_rule(
                list_name=list_name,
                value=value.strip().lower(),
                scope=scope,
                account_name=account_name.strip() or None,
            )
        except ValueError as exc:
            return HTMLResponse(str(exc), status_code=400)
        return RedirectResponse(url="/rules", status_code=303)

    @app.get("/stats", response_class=HTMLResponse)
    def stats_page(request: Request) -> HTMLResponse:
        stats = storage.weekly_correction_stats(days=7)
        learned_rules = storage.list_learned_rules(limit=30)
        return templates.TemplateResponse(request, "stats.html", {"request": request, "stats": stats, "learned_rules": learned_rules})

    @app.post("/learn")
    def trigger_learning(auto_apply: str = Form("")) -> RedirectResponse:
        learner.generate_suggestions(days=7, auto_apply=auto_apply.lower() in {"1", "true", "yes", "on"})
        return RedirectResponse(url="/stats", status_code=303)

    @app.get("/export.csv")
    def export_csv() -> FileResponse:
        path = export_records(storage, config.export_dir / f"mail_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv", "csv")
        return FileResponse(path=Path(path), filename=Path(path).name, media_type="text/csv")

    @app.get("/export.json")
    def export_json() -> FileResponse:
        path = export_records(storage, config.export_dir / f"mail_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json", "json")
        return FileResponse(path=Path(path), filename=Path(path).name, media_type="application/json")

    return app
