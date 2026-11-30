"""Dependency-free HTTP API protected by Keycloak access tokens.

Run with ``python -m service.api``. Every ``/v1/*`` endpoint requires a Bearer
access token from the configured Keycloak realm. The ticket pipeline never
writes customer data to disk from the API path.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from support_ai.io_utils import load_articles
from support_ai.models import InputDataError, Ticket
from support_ai.pipeline import PipelineError, SupportPipeline
from support_ai.factory import build_pipeline
from support_ai.validation import validate_tickets

from keycloak_auth.config import ConfigError
from keycloak_auth.errors import AuthError
from keycloak_auth.tokens import Principal, TokenValidator

from .settings import ApiSettings, load_keycloak_config


LOGGER = logging.getLogger("support_api")
_SERVICE_NAME = "support-ticket-api"


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        pipeline: SupportPipeline,
        validator: TokenValidator | None,
        settings: ApiSettings,
    ) -> None:
        super().__init__(address, ApiRequestHandler)
        self.pipeline = pipeline
        self.validator = validator
        self.settings = settings


class ApiRequestHandler(BaseHTTPRequestHandler):
    server: ApiServer
    server_version = "support-api"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 20

    # ------------------------------------------------------------------ verbs
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_HEAD(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._method_not_allowed()

    # --------------------------------------------------------------- routing
    def _dispatch(self, method: str) -> None:
        try:
            path = urlsplit(self.path).path
            if method == "GET" and path in {"/healthz", "/"}:
                self._handle_health()
                return
            if path == "/v1/kb" and method == "GET":
                self._handle_kb()
                return
            if path == "/v1/me" and method == "GET":
                self._handle_me()
                return
            if path == "/v1/process" and method == "POST":
                self._handle_process()
                return
            if path.startswith("/v1/"):
                self._send_error(HTTPStatus.NOT_FOUND, "not_found", "endpoint not found")
                return
            self._send_error(HTTPStatus.NOT_FOUND, "not_found", "resource not found")
        except _ResponseSent:
            return
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
            return
        except AuthError as exc:
            self._send_auth_error(exc)
        except InputDataError as exc:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid_input", str(exc))
        except PipelineError:
            LOGGER.exception("pipeline failure")
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "processing_failed", "could not process request")
        except Exception:
            LOGGER.exception("unhandled API error")
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error", "internal server error")

    def _handle_health(self) -> None:
        auth_mode = "disabled" if self.server.settings.auth_disabled else "keycloak"
        self._send_json(
            HTTPStatus.OK,
            {
                "status": "ok",
                "service": _SERVICE_NAME,
                "auth": auth_mode,
                "endpoints": ["GET /healthz", "GET /v1/me", "GET /v1/kb", "POST /v1/process"],
            },
        )

    def _handle_me(self) -> None:
        principal = self._authenticate()
        self._send_json(HTTPStatus.OK, {"principal": principal.public()})

    def _handle_kb(self) -> None:
        self._authenticate()
        articles = [
            {"article_id": article.article_id, "title": article.title, "body": article.body}
            for article in self.server.pipeline.indexed_articles
        ]
        self._send_json(HTTPStatus.OK, {"count": len(articles), "articles": articles})

    def _handle_process(self) -> None:
        self._authenticate()
        payload = self._read_json_body()
        if not isinstance(payload, Mapping):
            raise InputDataError("body must be a JSON object")
        raw_tickets = payload.get("tickets")
        if not isinstance(raw_tickets, list) or not raw_tickets:
            raise InputDataError("body.tickets must be a non-empty JSON array")
        if len(raw_tickets) > self.server.settings.max_tickets_per_request:
            self._send_error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "too_many_tickets",
                f"at most {self.server.settings.max_tickets_per_request} tickets per request",
            )
            return
        tickets = self._parse_tickets(raw_tickets)
        issues = validate_tickets(tickets, self.server.pipeline.config)
        if issues:
            raise InputDataError(issues[0].message)

        outcome = self.server.pipeline.process(
            tickets,
            input_metadata={"source": "api", "ticket_count": len(tickets)},
        )
        intents: dict[str, int] = {}
        for result in outcome.results:
            intent = result["intent"]
            intents[intent] = intents.get(intent, 0) + 1
        summary = {
            "tickets": len(outcome.results),
            "needs_human_escalation": sum(
                1 for result in outcome.results if result["needs_human_escalation"]
            ),
            "grounded": sum(1 for result in outcome.results if result["grounded"]),
            "intents": {key: intents[key] for key in sorted(intents)},
        }
        self._send_json(
            HTTPStatus.OK,
            {"service": _SERVICE_NAME, "summary": summary, "results": outcome.results},
        )

    # ------------------------------------------------------------------ input
    def _parse_tickets(self, raw_tickets: Sequence[Any]) -> list[Ticket]:
        tickets: list[Ticket] = []
        seen: set[str] = set()
        for raw in raw_tickets:
            ticket = Ticket.from_mapping(raw) if isinstance(raw, Mapping) else None
            if ticket is None:
                raise InputDataError("each ticket must be a JSON object")
            if len(ticket.ticket_id) > 128:
                raise InputDataError("ticket id must be at most 128 characters")
            if len(ticket.language) > 16:
                raise InputDataError("ticket language must be at most 16 characters")
            if ticket.ticket_id in seen:
                raise InputDataError(f"duplicate ticket id: {ticket.ticket_id!r}")
            seen.add(ticket.ticket_id)
            tickets.append(ticket)
        return tickets

    def _read_json_body(self) -> Any:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("application/json"):
            self._send_error(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "unsupported_media_type",
                "Content-Type must be application/json",
            )
            raise _ResponseSent()
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._send_error(HTTPStatus.LENGTH_REQUIRED, "length_required", "Content-Length is required")
            raise _ResponseSent()
        try:
            length = int(length_header)
        except ValueError as exc:
            raise InputDataError("invalid Content-Length") from exc
        if length < 0 or length > self.server.settings.max_body_bytes:
            self._send_error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "payload_too_large",
                f"body must be at most {self.server.settings.max_body_bytes} bytes",
            )
            raise _ResponseSent()
        body = self.rfile.read(length)
        if len(body) != length:
            raise InputDataError("incomplete request body")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InputDataError("body must be valid UTF-8 JSON") from exc

    # ------------------------------------------------------------------- auth
    def _authenticate(self) -> Principal:
        if self.server.validator is None:
            if self.server.settings.auth_disabled:
                return Principal(
                    subject="dev-anonymous",
                    username="dev-anonymous",
                    roles=("dev",),
                    client_id=None,
                    expires_at=0,
                )
            raise AuthError("auth_unavailable", "authentication is not configured", status=503)
        return self.server.validator.authenticate(self.headers.get("Authorization"))

    def _send_auth_error(self, exc: AuthError) -> None:
        LOGGER.info("authentication rejected: %s", exc.code)
        message = "valid Bearer token required" if exc.status == 401 else exc.message
        error = "unauthorized" if exc.status == 401 else "forbidden"
        if exc.status == 503:
            error = "authentication_unavailable"
            message = "authentication is temporarily unavailable"
        self._send_error(exc.status, error, message, www_authenticate=exc.www_authenticate)

    # ----------------------------------------------------------------- output
    def _send_json(
        self,
        status: int,
        payload: Mapping[str, Any],
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _send_error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        www_authenticate: str | None = None,
    ) -> None:
        headers = {"WWW-Authenticate": www_authenticate} if www_authenticate else None
        self.close_connection = True
        if headers is None:
            headers = {"Connection": "close"}
        else:
            headers["Connection"] = "close"
        self._send_json(
            status,
            {"error": code, "message": message, "status": int(status)},
            extra_headers=headers,
        )

    def _method_not_allowed(self) -> None:
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {"error": "method_not_allowed", "message": "method not allowed", "status": 405},
            extra_headers={"Allow": "GET, POST"},
        )

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        LOGGER.info("%s - %s", self.address_string(), format % args)


class _ResponseSent(Exception):
    """Sentinel used when a handler already wrote its response."""


def create_server(
    *,
    host: str,
    port: int,
    pipeline: SupportPipeline,
    validator: TokenValidator | None,
    settings: ApiSettings,
) -> ApiServer:
    return ApiServer((host, port), pipeline=pipeline, validator=validator, settings=settings)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = ApiSettings.from_env()
        validator: TokenValidator | None = None
        if settings.auth_disabled:
            LOGGER.warning("AUTH_DISABLED=true — the API is NOT protected. Use only for local development.")
        else:
            validator = TokenValidator(load_keycloak_config())
        pipeline, note = build_pipeline(settings.generator_kind)
        if note:
            LOGGER.info("%s", note)
        articles = load_articles(settings.kb_path)
        pipeline.prepare(articles)
        server = create_server(
            host=settings.host,
            port=settings.port,
            pipeline=pipeline,
            validator=validator,
            settings=settings,
        )
    except (ConfigError, InputDataError, ValueError, PipelineError) as exc:
        LOGGER.error("startup failed: %s", exc)
        return 2

    def _shutdown(signum: int, frame: Any) -> None:
        LOGGER.info("received signal %s; shutting down", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    host, port = server.server_address[:2]
    LOGGER.info("support API listening on http://%s:%s (auth=%s)", host, port, "disabled" if settings.auth_disabled else "keycloak")
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
