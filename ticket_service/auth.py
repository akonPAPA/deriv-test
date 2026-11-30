"""Backend OIDC authorization-code flow. Browser stores only an opaque session ID."""
import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode
import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.jose import JsonWebToken
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from .text import canonical, digest

class Auth:
    def __init__(self, settings, database):
        self.settings, self.db = settings, database
        key_path = settings.database.parent / 'session.key'
        if not key_path.exists():
            # Exclusive creation avoids racing two first starts; production must supply a protected persistent volume.
            try:
                with os.fdopen(os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                    f.write(Fernet.generate_key())
                key_path.chmod(0o600)
            except FileExistsError:
                pass
        self.cipher = Fernet(key_path.read_bytes())
        self.jwt = JsonWebToken(['RS256'])

    async def metadata(self):
        async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
            response = await client.get(self.settings.internal_issuer + '/.well-known/openid-configuration')
            response.raise_for_status()
            data = response.json()
        if data.get('issuer') != self.settings.issuer:
            raise ValueError('Unexpected OIDC issuer')
        # Pin endpoints to configured origins; do not trust request headers or dynamic provider endpoints.
        return data

    def save(self, session_id, value, expires):
        with self.db.connect() as db:
            db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value,expires=excluded.expires',
                (digest(session_id), self.cipher.encrypt(canonical(value).encode()).decode(), expires))

    def read(self, session_id):
        import json
        if not session_id:
            return None
        with self.db.connect() as db:
            row = db.execute('SELECT * FROM sessions WHERE id=? AND expires>?', (digest(session_id), time.time())).fetchone()
        if not row:
            return None
        try:
            return json.loads(self.cipher.decrypt(row['value'].encode()))
        except Exception:
            return None

    def principal(self, request: Request, support=False, csrf=False):
        value = self.read(request.cookies.get('support_session'))
        if not value or value.get('kind') != 'login':
            raise HTTPException(401, 'Sign in to continue.')
        if support and 'support' not in value['roles']:
            raise HTTPException(403, 'Support access is required.')
        if csrf:
            token = request.headers.get('X-CSRF-Token', '')
            if not secrets.compare_digest(token, value['csrf']):
                raise HTTPException(403, 'Invalid request token.')
            origin = request.headers.get('origin')
            if origin and origin != self.settings.base_url:
                raise HTTPException(403, 'Invalid request origin.')
        return value

    def cookie(self, response, name, value, max_age):
        response.set_cookie(name, value, max_age=max_age, httponly=True, secure=self.settings.secure, samesite='lax', path='/')

    async def login(self, registration=False):
        await self.metadata()  # Fail clearly if the configured IdP is unavailable.
        state, nonce, verifier, sid = (secrets.token_urlsafe(32) for _ in range(4))
        self.save(sid, {'kind': 'oauth', 'state': state, 'nonce': nonce, 'verifier': verifier}, time.time() + 300)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        endpoint = '/protocol/openid-connect/registrations' if registration else '/protocol/openid-connect/auth'
        response = RedirectResponse(self.settings.issuer + endpoint + '?' + urlencode({
            'client_id': self.settings.client_id, 'redirect_uri': self.settings.base_url + '/auth/callback',
            'response_type': 'code', 'scope': 'openid profile email', 'state': state, 'nonce': nonce,
            'code_challenge': challenge, 'code_challenge_method': 'S256'}))
        self.cookie(response, 'support_oauth', sid, 300)
        return response

    async def callback(self, request):
        sid = request.cookies.get('support_oauth')
        temporary = self.read(sid)
        if not temporary or temporary.get('kind') != 'oauth' or not secrets.compare_digest(request.query_params.get('state', ''), temporary['state']):
            raise HTTPException(400, 'Invalid or expired login state.')
        # Burn state before exchanging a code so callbacks cannot be replayed.
        with self.db.connect() as db:
            consumed = db.execute('DELETE FROM sessions WHERE id=?', (digest(sid),))
            if consumed.rowcount != 1:
                raise HTTPException(400, 'Login state was already consumed.')
        code = request.query_params.get('code')
        if not code or request.query_params.get('error'):
            raise HTTPException(400, 'Login was cancelled or denied.')
        await self.metadata()
        async with AsyncOAuth2Client(self.settings.client_id, self.settings.client_secret,
                timeout=10, trust_env=False, follow_redirects=False) as client:
            token = await client.fetch_token(self.settings.internal_issuer + '/protocol/openid-connect/token',
                code=code, code_verifier=temporary['verifier'], redirect_uri=self.settings.base_url + '/auth/callback')
            keys = await client.request('GET', self.settings.internal_issuer + '/protocol/openid-connect/certs', withhold_token=True)
            keys.raise_for_status()
        claims = self.jwt.decode(token['id_token'], keys.json(), claims_options={
            'iss': {'essential': True, 'value': self.settings.issuer},
            'aud': {'essential': True, 'value': self.settings.client_id},
            'exp': {'essential': True}, 'iat': {'essential': True},
            'nonce': {'essential': True, 'value': temporary['nonce']}, 'sub': {'essential': True}})
        claims.validate(leeway=30)
        if claims.get('azp') and claims['azp'] != self.settings.client_id:
            raise ValueError('Unexpected authorized party')
        if claims.get('email_verified') is not True:
            raise HTTPException(403, 'Verify your email before using the portal.')
        roles = claims.get('realm_access', {}).get('roles', [])
        if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
            raise HTTPException(403, 'Invalid application role claims.')
        roles = [r for r in roles if r in ('customer', 'support')]
        if not roles:
            raise HTTPException(403, 'No application role is assigned.')
        new_sid = secrets.token_urlsafe(40)
        old_sid = request.cookies.get('support_session')
        if old_sid:
            with self.db.connect() as db:
                db.execute('DELETE FROM sessions WHERE id=?', (digest(old_sid),))
        self.save(new_sid, {'kind': 'login', 'subject': claims['sub'], 'name': claims.get('preferred_username', 'Customer'),
            'roles': roles, 'csrf': secrets.token_urlsafe(32), 'id_token': token['id_token']}, min(float(claims['exp']), time.time() + 900))
        response = RedirectResponse('/support' if 'support' in roles else '/tickets', status_code=303)
        response.delete_cookie('support_oauth')
        self.cookie(response, 'support_session', new_sid, 900)
        return response

    def logout(self, request):
        principal = self.principal(request, csrf=True)
        with self.db.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (digest(request.cookies['support_session']),))
        url = self.settings.issuer + '/protocol/openid-connect/logout?' + urlencode({
            'id_token_hint': principal['id_token'], 'post_logout_redirect_uri': self.settings.base_url + '/',
            'client_id': self.settings.client_id})
        return url
