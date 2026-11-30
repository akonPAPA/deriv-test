"""Customer portal and support inbox using the same pipeline as main.py."""
import asyncio
import json
import logging
import secrets
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import Field, field_validator
from .auth import Auth
from .cache import Database
from .classifier import advice_requested
from .pipeline import Pipeline, load_data
from .policy import check_grounding, unsafe_claims
from .schemas import StrictModel, Ticket
from .settings import Settings
from .text import canonical, digest

log = logging.getLogger(__name__)

class Submission(StrictModel):
    message: str = Field(min_length=1, max_length=10000)
    language: str = Field(default='en', min_length=1, max_length=20)

    @field_validator('message', 'language')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('must not be blank')
        return value.strip()

class Publication(StrictModel):
    reply_text: str = Field(min_length=1, max_length=10000)
    expected_version: int = Field(ge=1)
    acknowledge_grounding_warning: bool = False

def create_app(settings=None, pipeline=None):
    settings = settings or Settings()
    db = Database(settings.database)
    auth = Auth(settings, db)
    _, articles = load_data(settings.root)
    pipeline = pipeline or Pipeline(articles, db, mode=settings.mode, model=settings.model)
    tasks, semaphore = set(), asyncio.Semaphore(2)

    @asynccontextmanager
    async def lifespan(app):
        with db.connect() as conn:
            conn.execute("UPDATE tickets SET status='generation_failed' WHERE status IN ('submitted','generating')")
            conn.execute("UPDATE runs SET status='failed',error='Interrupted; explicit retry required.' WHERE status IN ('queued','generating')")
        yield
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title='Support Drafts', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth, app.state.db, app.state.pipeline = auth, db, pipeline
    templates = Jinja2Templates(directory=str(settings.root / 'templates'))
    app.mount('/static', StaticFiles(directory=settings.root / 'static'), name='static')

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'"
        return response

    @app.exception_handler(HTTPException)
    async def handled(request, exc):
        if request.url.path.startswith('/api/') or request.url.path == '/auth/logout':
            return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
        if exc.status_code == 401:
            return RedirectResponse('/?signin=required', status_code=303)
        return templates.TemplateResponse(request=request, name='error.html', context={'message': exc.detail}, status_code=exc.status_code)

    def row(ticket_id, user, support=False):
        with db.connect() as conn:
            found = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        if not found or (not support and found['owner'] != user['subject']):
            raise HTTPException(404, 'Ticket not found.')
        return dict(found)

    def view(ticket, support=False):
        result = {k: ticket[k] for k in ('id', 'message', 'language', 'status', 'version', 'created')}
        with db.connect() as conn:
            published = conn.execute('SELECT text,created FROM replies WHERE ticket_id=?', (ticket['id'],)).fetchone()
            run = conn.execute('SELECT * FROM runs WHERE ticket_id=? ORDER BY version DESC LIMIT 1', (ticket['id'],)).fetchone()
        result['published_reply'] = dict(published) if published else None
        if support:
            result['run'] = {**dict(run), 'result': json.loads(run['result']) if run['result'] else None,
                'debug': json.loads(run['debug']) if run['debug'] else None} if run else None
        return result

    async def process(ticket_id, run_id, version, refresh):
        async with semaphore:
            with db.connect() as conn:
                record = dict(conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone())
                conn.execute("UPDATE tickets SET status='generating' WHERE id=?", (ticket_id,))
                conn.execute("UPDATE runs SET status='generating' WHERE id=?", (run_id,))
            try:
                ticket = Ticket(id=ticket_id, message=record['message'], language=record['language'])
                result, debug = await asyncio.to_thread(pipeline.process, ticket, 'customer:' + record['owner'], refresh)
                with db.connect() as conn:
                    conn.execute("UPDATE runs SET status='completed',result=?,debug=? WHERE id=?", (result.model_dump_json(), canonical(debug), run_id))
                    conn.execute("UPDATE tickets SET status='awaiting_review' WHERE id=? AND version=?", (ticket_id, version))
            except Exception:
                # Never expose provider exceptions or authentication material.
                with db.connect() as conn:
                    conn.execute("UPDATE runs SET status='failed',error='Generation failed; support may retry.' WHERE id=?", (run_id,))
                    conn.execute("UPDATE tickets SET status='generation_failed' WHERE id=? AND version=?", (ticket_id, version))

    def launch(ticket_id, run_id, version, refresh=False):
        task = asyncio.create_task(process(ticket_id, run_id, version, refresh))
        tasks.add(task); task.add_done_callback(tasks.discard)

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/favicon.ico', include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get('/', response_class=HTMLResponse)
    def welcome(request: Request):
        return templates.TemplateResponse(request=request, name='welcome.html')

    @app.get('/auth/login')
    async def login():
        try:
            return await auth.login()
        except Exception:
            raise HTTPException(503, 'The sign-in service is unavailable. Start the local stack and try again.') from None

    @app.get('/auth/register')
    async def register():
        try:
            return await auth.login(registration=True)
        except Exception:
            raise HTTPException(503, 'Registration is unavailable. Start the local stack and try again.') from None

    @app.get('/auth/callback')
    async def callback(request: Request):
        try:
            return await auth.callback(request)
        except HTTPException:
            raise
        except Exception as exc:
            log.warning('OIDC callback failed (%s)', type(exc).__name__)
            raise HTTPException(400, 'Login verification failed. Please start sign-in again.') from None

    @app.post('/auth/logout')
    def logout(request: Request):
        response = JSONResponse({'redirect': auth.logout(request)})
        response.delete_cookie('support_session')
        return response

    @app.get('/tickets', response_class=HTMLResponse)
    def customer_page(request: Request):
        user = auth.principal(request)
        return templates.TemplateResponse(request=request, name='portal.html', context={'user': user, 'support': False})

    @app.get('/support', response_class=HTMLResponse)
    def support_page(request: Request):
        user = auth.principal(request, support=True)
        return templates.TemplateResponse(request=request, name='portal.html', context={'user': user, 'support': True})

    @app.get('/api/me')
    def me(request: Request):
        user = auth.principal(request)
        return {k: user[k] for k in ('name', 'roles', 'csrf')}

    @app.post('/api/tickets', status_code=202)
    async def submit(body: Submission, request: Request):
        user = auth.principal(request, csrf=True)
        if not body.message.strip():
            raise HTTPException(422, 'Enter a ticket message.')
        idem = request.headers.get('Idempotency-Key', '')
        if not 8 <= len(idem) <= 128 or not idem.strip():
            raise HTTPException(422, 'An idempotency key of 8–128 characters is required.')
        request_hash = digest(canonical(body.model_dump()))
        ticket_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
        with db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute('SELECT * FROM tickets WHERE owner=? AND idempotency=?', (user['subject'], idem)).fetchone()
            if existing:
                if existing['request_hash'] != request_hash:
                    raise HTTPException(409, 'This submission key was already used for another message.')
                return view(dict(existing))
            conn.execute('INSERT INTO tickets(id,owner,message,language,status,created,idempotency,request_hash) VALUES (?,?,?,?,?,?,?,?)',
                (ticket_id, user['subject'], body.message.strip(), body.language.strip().lower(), 'submitted', time.time(), idem, request_hash))
            conn.execute('INSERT INTO runs(id,ticket_id,status,version,created) VALUES (?,?,?,?,?)', (run_id,ticket_id,'queued',1,time.time()))
        launch(ticket_id, run_id, 1)
        return view(row(ticket_id, user))

    @app.get('/api/tickets')
    def my_tickets(request: Request):
        user = auth.principal(request)
        with db.connect() as conn:
            records = conn.execute('SELECT * FROM tickets WHERE owner=? ORDER BY created DESC', (user['subject'],)).fetchall()
        return [view(dict(t)) for t in records]

    @app.get('/api/tickets/{ticket_id}')
    def my_ticket(ticket_id: str, request: Request):
        user = auth.principal(request)
        return view(row(ticket_id, user))

    @app.get('/api/support/tickets')
    def inbox(request: Request):
        auth.principal(request, support=True)
        with db.connect() as conn:
            records = conn.execute('SELECT * FROM tickets ORDER BY created DESC').fetchall()
        return [view(dict(t), True) for t in records]

    @app.get('/api/support/tickets/{ticket_id}')
    def support_ticket(ticket_id: str, request: Request):
        user = auth.principal(request, support=True)
        return view(row(ticket_id, user, True), True)

    @app.post('/api/support/tickets/{ticket_id}/retry', status_code=202)
    async def retry(ticket_id: str, request: Request):
        user = auth.principal(request, support=True, csrf=True)
        run_id = str(uuid.uuid4())
        with db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            ticket = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
            if not ticket:
                raise HTTPException(404, 'Ticket not found.')
            if ticket['status'] in ('submitted', 'generating', 'published'):
                raise HTTPException(409, 'This ticket cannot be regenerated in its current state.')
            version = ticket['version'] + 1
            conn.execute("UPDATE tickets SET status='submitted',version=? WHERE id=?", (version,ticket_id))
            conn.execute('INSERT INTO runs(id,ticket_id,status,version,created) VALUES (?,?,?,?,?)', (run_id,ticket_id,'queued',version,time.time()))
        launch(ticket_id,run_id,version,True)
        return view(row(ticket_id,user,True),True)

    @app.post('/api/support/tickets/{ticket_id}/publish')
    def publish(ticket_id: str, body: Publication, request: Request):
        user = auth.principal(request,support=True,csrf=True)
        ticket = row(ticket_id,user,True)
        if not body.reply_text.strip():
            raise HTTPException(422,'Reply cannot be blank.')
        problems = unsafe_claims(body.reply_text,advice=advice_requested(ticket['message']))
        if problems:
            raise HTTPException(422,'Publication blocked: ' + ', '.join(problems))
        detail = view(ticket,True)
        run = detail['run']
        if not run or not run['result']:
            raise HTTPException(409,'No completed draft is available.')
        from .schemas import GenerationResult, RetrievedArticle, ReplySource
        candidate = GenerationResult(reply_draft=body.reply_text,sources=[ReplySource.model_validate(s) for s in run['debug']['reply_sources']],mode='reviewed')
        issues = check_grounding(candidate,[RetrievedArticle.model_validate(h) for h in run['debug']['retrieved']])
        if (issues or not run['result']['grounded']) and not body.acknowledge_grounding_warning:
            raise HTTPException(422,'Acknowledge unresolved grounding before publishing edited or uncertain text.')
        with db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            updated = conn.execute("UPDATE tickets SET status='published',version=version+1 WHERE id=? AND version=? AND status='awaiting_review'", (ticket_id,body.expected_version))
            if updated.rowcount != 1:
                raise HTTPException(409,'The draft changed or is no longer awaiting review. Refresh before publishing.')
            conn.execute('INSERT INTO replies VALUES (?,?,?,?,?,?)', (ticket_id,body.reply_text.strip(),user['subject'],run['id'],int(body.acknowledge_grounding_warning),time.time()))
        return view(row(ticket_id,user,True),True)

    return app
