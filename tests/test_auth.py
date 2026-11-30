"""Cryptographic OIDC callback tests, with HTTP transport replaced by an in-process IdP."""
import time
from urllib.parse import parse_qs, urlparse
import pytest
from authlib.jose import JsonWebKey, JsonWebToken
from fastapi.testclient import TestClient
from main import ROOT
from ticket_service.settings import Settings
from ticket_service.web import create_app

@pytest.mark.parametrize('defect',[None,'issuer','audience','nonce','expired','unverified','unverified_string','malformed_role','missing_role'])
def test_signed_oidc_exchange(monkeypatch,tmp_path,defect):
    app=create_app(Settings(root=ROOT,database=tmp_path/'web.db',model=''))
    auth=app.state.auth
    key=JsonWebKey.generate_key('RSA',2048,is_private=True)
    public=key.as_dict(is_private=False)
    jwt=JsonWebToken(['RS256'])
    async def metadata():return {'issuer':auth.settings.issuer}
    monkeypatch.setattr(auth,'metadata',metadata)
    current={}
    class Client:
        def __init__(self,*args,**kwargs):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def fetch_token(self,url,**kwargs):
            assert kwargs['code_verifier']==current['temporary']['verifier']
            assert kwargs['redirect_uri']=='http://localhost:8000/auth/callback'
            claims={'iss':auth.settings.issuer,'sub':'verified-subject','aud':'support-web','iat':int(time.time()),
                'exp':int(time.time())+900,'nonce':current['temporary']['nonce'],'email_verified':True,
                'preferred_username':'new-customer','realm_access':{'roles':['customer']}}
            if defect=='issuer':claims['iss']='https://attacker.test'
            if defect=='audience':claims['aud']='wrong-client'
            if defect=='nonce':claims['nonce']='wrong-nonce'
            if defect=='expired':claims['exp']=int(time.time())-100
            if defect=='unverified':claims['email_verified']=False
            if defect=='unverified_string':claims['email_verified']='false'
            if defect=='malformed_role':claims['realm_access']={'roles':{'support':True}}
            if defect=='missing_role':claims['realm_access']={'roles':['unrelated']}
            return {'id_token':jwt.encode({'alg':'RS256'},claims,key).decode()}
        async def request(self,*args,**kwargs):
            class Response:
                def raise_for_status(self):pass
                def json(self):return {'keys':[public]}
            return Response()
    monkeypatch.setattr('ticket_service.auth.AsyncOAuth2Client',Client)
    with TestClient(app,follow_redirects=False) as client:
        response=client.get('/auth/login')
        assert response.status_code==307
        params=parse_qs(urlparse(response.headers['location']).query)
        assert params['code_challenge_method']==['S256']
        current['temporary']=auth.read(client.cookies['support_oauth'])
        url='/auth/callback?code=example-code&state='+params['state'][0]
        result=client.get(url)
        if defect:
            assert result.status_code in (400,403),result.text
            assert 'support_session' not in client.cookies
        else:
            assert result.status_code==303,result.text
            principal=auth.read(client.cookies['support_session'])
            assert principal['subject']=='verified-subject' and principal['roles']==['customer']
            cookie=result.headers['set-cookie']
            assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie
        assert client.get(url).status_code==400,'Login callback must not replay'

def test_real_oauth_client_transport(monkeypatch,tmp_path):
    """Exercise Authlib's actual methods; do not replace its API with a permissive fake."""
    from authlib.integrations.httpx_client._compat import httpx2 as httpx
    from authlib.integrations.httpx_client import AsyncOAuth2Client
    from urllib.parse import parse_qs
    app=create_app(Settings(root=ROOT,database=tmp_path/'transport.db',model=''))
    auth=app.state.auth;key=JsonWebKey.generate_key('RSA',2048,is_private=True);jwt=JsonWebToken(['RS256']);state={}
    async def metadata():return {'issuer':auth.settings.issuer}
    monkeypatch.setattr(auth,'metadata',metadata)
    def transport(request):
        if request.url.path.endswith('/token'):
            body=parse_qs(request.content.decode())
            assert body['code_verifier']==[state['temporary']['verifier']]
            assert body['grant_type']==['authorization_code']
            claims={'iss':auth.settings.issuer,'sub':'transport-customer','aud':['support-web','account'],
                'iat':int(time.time()),'exp':int(time.time())+900,'nonce':state['temporary']['nonce'],
                'email_verified':True,'realm_access':{'roles':['customer']}}
            return httpx.Response(200,json={'access_token':'test-access','token_type':'Bearer',
                'id_token':jwt.encode({'alg':'RS256'},claims,key).decode()})
        assert request.url.path.endswith('/certs')
        assert 'authorization' not in request.headers
        return httpx.Response(200,json={'keys':[key.as_dict(is_private=False)]})
    def client(*args,**kwargs):return AsyncOAuth2Client(*args,**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr('ticket_service.auth.AsyncOAuth2Client',client)
    with TestClient(app,follow_redirects=False) as browser:
        response=browser.get('/auth/login');params=parse_qs(urlparse(response.headers['location']).query)
        state['temporary']=auth.read(browser.cookies['support_oauth'])
        response=browser.get('/auth/callback?code=test&state='+params['state'][0])
        assert response.status_code==303,response.text
