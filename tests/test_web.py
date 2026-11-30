import json
import time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from ticket_service.settings import Settings
from ticket_service.web import create_app
from main import ROOT

@pytest.fixture
def web(tmp_path):
    app=create_app(Settings(root=ROOT,database=tmp_path/'web.db',mode='offline',model=''))
    with TestClient(app) as client:
        yield app,client

def login(app,client,subject='alice',roles=None):
    sid=subject+'-session'
    app.state.auth.save(sid,{'kind':'login','subject':subject,'name':subject,'roles':roles or ['customer'],'csrf':'csrf-test-token','id_token':'test-id-token'},time.time()+900)
    client.cookies.set('support_session',sid)
    client.headers['X-CSRF-Token']='csrf-test-token'

def submit(client,key='submission-key-1',message='My bank card deposit is missing.'):
    return client.post('/api/tickets',headers={'Idempotency-Key':key},json={'message':message,'language':'en'})

def complete(client,ticket_id):
    for _ in range(100):
        result=client.get('/api/tickets/'+ticket_id).json()
        if result['status'] not in ('submitted','generating'):return result
        time.sleep(.01)
    pytest.fail('generation did not complete')

def test_customer_support_publication_and_isolation(web):
    app,client=web
    assert client.get('/api/tickets').status_code==401
    login(app,client)
    response=submit(client);assert response.status_code==202,response.text
    tid=response.json()['id']
    customer=complete(client,tid)
    assert customer['status']=='awaiting_review' and 'run' not in customer and customer['published_reply'] is None
    assert client.get('/api/support/tickets').status_code==403
    login(app,client,'bob')
    assert client.get('/api/tickets/'+tid).status_code==404
    assert client.get('/api/tickets').json()==[]
    login(app,client,'agent',['support'])
    detail=client.get('/api/support/tickets/'+tid).json();assert detail['run']['debug']['retrieved']
    body={'reply_text':detail['run']['result']['reply_draft'],'expected_version':detail['version'],'acknowledge_grounding_warning':True}
    result=client.post('/api/support/tickets/'+tid+'/publish',json=body)
    assert result.status_code==200,result.text
    assert client.post('/api/support/tickets/'+tid+'/publish',json=body).status_code==409
    login(app,client)
    result=client.get('/api/tickets/'+tid).json()
    assert result['published_reply']['text']==body['reply_text'] and 'debug' not in json.dumps(result)

def test_csrf_expiry_and_role_enforcement(web):
    app,client=web;login(app,client)
    assert client.post('/api/tickets',headers={'X-CSRF-Token':'bad','Idempotency-Key':'a-valid-key'},json={'message':'hello'}).status_code==403
    assert client.post('/api/tickets',headers={'Origin':'https://foreign.test','Idempotency-Key':'a-valid-key'},json={'message':'hello'}).status_code==403
    assert client.post('/api/support/tickets/x/retry').status_code==403
    app.state.auth.save('alice-session',{'kind':'login','subject':'alice','roles':['customer'],'csrf':'csrf-test-token'},time.time()-1)
    assert client.get('/api/tickets').status_code==401

def test_idempotency(web):
    app,client=web;login(app,client)
    a=submit(client);b=submit(client)
    assert a.json()['id']==b.json()['id']
    assert submit(client,message='different').status_code==409
    assert client.post('/api/tickets',json={'message':'hello'}).status_code==422

def test_publish_safety_edit_warning_and_stale_version(web):
    app,client=web;login(app,client)
    tid=submit(client).json()['id'];complete(client,tid)
    login(app,client,'agent',['support'])
    url='/api/support/tickets/'+tid+'/publish'
    assert client.post(url,json={'reply_text':'Your deposit will arrive in 2 hours.','expected_version':1,'acknowledge_grounding_warning':True}).status_code==422
    assert client.post(url,json={'reply_text':'An agent is reviewing your request.','expected_version':1}).status_code==422
    detail=client.get('/api/support/tickets/'+tid).json()
    assert client.post(url,json={'reply_text':detail['run']['result']['reply_draft'],'expected_version':999,'acknowledge_grounding_warning':True}).status_code==409

def test_retry_increments_version(web):
    app,client=web;login(app,client)
    tid=submit(client).json()['id'];complete(client,tid)
    login(app,client,'agent',['support'])
    response=client.post('/api/support/tickets/'+tid+'/retry')
    assert response.status_code==202 and response.json()['version']==2

def test_pages_escape_user_content_and_headers(web):
    app,client=web
    assert 'A little help' in client.get('/').text
    login(app,client,'<script>alert(1)</script>')
    response=client.get('/tickets')
    assert '&lt;script&gt;' in response.text and '<script>alert(1)</script>' not in response.text
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']
    assert response.headers['cache-control']=='no-store'

def test_restart_marks_interrupted_run_failed(tmp_path):
    settings=Settings(root=ROOT,database=tmp_path/'web.db',model='')
    app=create_app(settings)
    with app.state.db.connect() as db:
        db.execute("INSERT INTO tickets VALUES ('id','alice','test','en','generating',1,0,'key','hash')")
        db.execute("INSERT INTO runs VALUES ('run','id','generating',1,NULL,NULL,NULL,0)")
    app2=create_app(settings)
    with TestClient(app2):
        with app2.state.db.connect() as db:
            assert db.execute('SELECT status FROM tickets').fetchone()[0]=='generation_failed'
            assert db.execute('SELECT status FROM runs').fetchone()[0]=='failed'

def test_callback_rejects_missing_state(web):
    _,client=web
    assert client.get('/auth/callback?code=forged&state=forged').status_code==400

def test_logout_removes_session(web):
    app,client=web;login(app,client)
    response=client.post('/auth/logout')
    assert response.status_code==200
    assert response.json()['redirect'].startswith('http://localhost:18080/realms/support/protocol/openid-connect/logout?')
    assert client.get('/api/tickets').status_code==401

@pytest.mark.parametrize('body',[{'message':'   ','language':'en'},{'message':'Hello','language':'  '}])
def test_blank_submission_fields_rejected(web,body):
    app,client=web;login(app,client)
    assert client.post('/api/tickets',headers={'Idempotency-Key':'blank-field-test'},json=body).status_code==422


def test_publication_preserves_generated_evidence_and_is_terminal(web):
    app, client = web
    login(app, client)
    tid = submit(client).json()['id']
    complete(client, tid)
    login(app, client, 'agent', ['support'])
    url = '/api/support/tickets/' + tid
    before = client.get(url).json()
    publication = client.post(url + '/publish', json={
        'reply_text': before['run']['result']['reply_draft'],
        'expected_version': before['version'],
        'acknowledge_grounding_warning': True,
    })
    assert publication.status_code == 200, publication.text
    assert client.post(url + '/retry').status_code == 409
    after = client.get(url).json()
    assert after['status'] == 'published'
    assert after['run']['result'] == before['run']['result']
    assert after['run']['debug'] == before['run']['debug']
    assert after['run']['id'] == before['run']['id']
    login(app, client)
    customer = client.get('/api/tickets/' + tid).json()
    assert customer['published_reply']['text'] == before['run']['result']['reply_draft']
    assert 'run' not in customer
