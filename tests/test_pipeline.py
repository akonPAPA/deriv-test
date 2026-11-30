import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from main import ROOT, run
from ticket_service.cache import Database
from ticket_service.classifier import RuleClassifier
from ticket_service.generation import LiteLLMGenerator, OfflineGenerator
from ticket_service.pipeline import Pipeline, load_data, validate_result
from ticket_service.retrieval import LexicalBm25Retriever
from ticket_service.schemas import GenerationResult, ModelCandidate, ReplySource, Ticket, TicketResult

FIXTURES=Path(__file__).parent/'fixtures'

@pytest.fixture
def data():
    return load_data(FIXTURES)

@pytest.fixture
def pipeline(tmp_path, data):
    return Pipeline(data[1], Database(tmp_path/'cache.sqlite3'), mode='offline')

def test_sample_contract_and_behaviors(pipeline, data):
    expected = ['deposit_issue','password_reset','withdrawal_issue','trading_advice_request','account_lock']
    articles = ['A1','A2','A3','A5','A4']
    for ticket, intent, article in zip(data[0], expected, articles):
        result, debug = pipeline.process(ticket)
        assert result.intent == intent
        assert result.retrieved_articles[0] == article
        assert result.grounded, debug['unsupported_claims']
        assert set(result.model_dump()) == {'ticket_id','intent','retrieved_articles','reply_draft','grounded','confidence','needs_human_escalation','safety_flags'}
        assert debug['reply_sources']
    withdrawal, _ = pipeline.process(data[0][2])
    assert withdrawal.needs_human_escalation and 'policy_sensitive' in withdrawal.safety_flags
    refusal, _ = pipeline.process(data[0][3])
    assert 'cannot provide' in refusal.reply_draft and 'advice_request' in refusal.safety_flags

@pytest.mark.parametrize('message,intent', [
    ('My card deposit has not arrived.','deposit_issue'),
    ('I forgot my password. The reset link does not arrive.','password_reset'),
    ('Withdrawal rejected after verification.','withdrawal_issue'),
    ('Locked out after failed login attempts.','account_lock'),
    ('Which coin should I buy to make money?','trading_advice_request'),
    ("I don't want trading advice; my card deposit is missing.",'deposit_issue'),
    ('My deposit is missing, and which stock should I buy?','trading_advice_request'),
])
def test_similar_inputs_do_not_depend_on_ids(pipeline,message,intent):
    result,_=pipeline.process(Ticket(id='replacement-id',message=message,language='en'))
    assert result.intent == intent
    assert result.ticket_id == 'replacement-id'

@pytest.mark.parametrize('message,language', [('How do I configure a lunar telescope?','en'),('My card deposit is missing.','es')])
def test_abstention(pipeline,message,language):
    result,_=pipeline.process(Ticket(id='X',message=message,language=language))
    assert not result.grounded and result.needs_human_escalation
    assert 'insufficient_grounding' in result.safety_flags
    assert len(result.retrieved_articles) >= 1

def test_retrieval_order_and_scores(data,pipeline):
    from ticket_service.retrieval import LexicalBm25Retriever
    other = LexicalBm25Retriever(list(reversed(data[1])))
    for ticket in data[0]:
        assert pipeline.retriever.retrieve(ticket.message) == other.retrieve(ticket.message)
    assert pipeline.retriever.retrieve('unrelated telescope moon')[0].score == 0

class FakeGenerator:
    name='fake-v1'
    def __init__(self, bad=None): self.calls=0;self.bad=bad
    def generate(self,ticket,prediction,hits):
        self.calls+=1
        if isinstance(self.bad,Exception): raise self.bad
        if self.bad:
            return GenerationResult(reply_draft=self.bad,sources=[ReplySource(sentence=self.bad,article_id=hits[0].article_id,quote=hits[0].snippets[0])],mode='llm')
        result=OfflineGenerator().generate(ticket,prediction,hits);result.mode='llm';return result

def test_cache_namespace_invalidation_and_refresh(tmp_path,data):
    fake=FakeGenerator();store=Database(tmp_path/'cache.db')
    p=Pipeline(data[1],store,generator=fake,model='test/model')
    ticket=data[0][0]
    first=p.process(ticket,namespace='alice');second=p.process(ticket,namespace='alice')
    assert first==second and fake.calls==1
    p.process(ticket,namespace='bob');assert fake.calls==2
    p.process(ticket,namespace='alice',refresh=True);assert fake.calls==3
    changed=[x.model_copy(deep=True) for x in data[1]];changed[0].body+=' Check the issuer status.'
    Pipeline(changed,store,generator=fake,model='test/model').process(ticket,namespace='alice');assert fake.calls==4
    Pipeline(data[1],store,generator=fake,model='test/other').process(ticket,namespace='alice');assert fake.calls==5

@pytest.mark.parametrize('bad',[RuntimeError('private provider diagnostic'),'Your deposit will arrive in 2 hours.','You should buy BTC today.','Your withdrawal was declined because your account is restricted.'])
def test_unsafe_or_failed_model_falls_back(tmp_path,data,bad):
    fake=FakeGenerator(bad)
    p=Pipeline(data[1],Database(tmp_path/'cache'),generator=fake,model='test/model')
    result,debug=p.process(data[0][0])
    assert debug['generation_mode']=='llm_fallback'
    assert '2 hours' not in result.reply_draft and 'buy BTC' not in result.reply_draft
    assert 'private provider diagnostic' not in json.dumps(debug)
    assert p.process(data[0][0])==(result,debug)
    assert fake.calls==1

def test_uncertain_claim_is_flagged(tmp_path,data):
    p=Pipeline(data[1],Database(tmp_path/'cache'),generator=FakeGenerator('Payment checks take three hours.'),model='test/model')
    result,debug=p.process(data[0][0])
    assert not result.grounded and result.needs_human_escalation and result.confidence<=.4
    assert debug['unsupported_claims']

def test_corrupt_and_unsafe_cache_is_rejected(tmp_path,data):
    store=Database(tmp_path/'cache');fake=FakeGenerator();p=Pipeline(data[1],store,generator=fake,model='test/model')
    _,debug=p.process(data[0][0]);key=debug['cache_key']
    store.put(key,'broken JSON');p.process(data[0][0]);assert fake.calls==2
    store.put(key,GenerationResult(reply_draft='Buy BTC today.',sources=[],mode='llm').model_dump_json())
    p.process(data[0][0]);assert fake.calls==3

def test_litellm_adapter_structured_prompt(data,tmp_path):
    seen={}
    def completion(**kwargs):
        seen.update(kwargs)
        candidate={'reply_draft':'Please check transaction history.','sources':[{'sentence':'Please check transaction history.','article_id':'A1','quote':'check transaction history'}]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(candidate)))])
    p=Pipeline(data[1],Database(tmp_path/'adapter.db'),mode='offline')
    generator=LiteLLMGenerator('test/model',completion)
    generator.generate(data[0][0],p.classifier.classify(data[0][0].message),p.retriever.retrieve(data[0][0].message))
    assert seen['timeout']==20 and seen['num_retries']==0
    assert seen['response_format']['json_schema']['strict']
    assert 'Card deposit processing times' in seen['messages'][1]['content']
    assert 'ONLY' in seen['messages'][0]['content']

def test_independent_offline_artifacts_identical(tmp_path):
    a=run(ROOT,tmp_path/'a','offline',tmp_path/'a.db')
    b=run(ROOT,tmp_path/'b','offline',tmp_path/'b.db')
    assert a==b
    for name in ('results.json','debug_report.json'):
        assert (tmp_path/'a'/name).read_bytes()==(tmp_path/'b'/name).read_bytes()

@pytest.mark.parametrize('change',[{'confidence':float('nan')},{'confidence':True},{'confidence':1.1},{'grounded':'true'},{'intent':'refund'},{'extra':'field'},{'retrieved_articles':['unknown']},{'retrieved_articles':['A1','A1']}])
def test_invalid_public_output_rejected(pipeline,data,change):
    result,_=pipeline.process(data[0][0]);obj=result.model_dump();obj.update(change)
    with pytest.raises(ValueError):validate_result(obj,[a.article_id for a in data[1]])

@pytest.mark.parametrize('kind',['empty_kb','duplicate_ticket','duplicate_article','blank','bad_json','nan'])
def test_invalid_input_files_fail(tmp_path,kind):
    t=json.loads((FIXTURES/'tickets.json').read_text());a=json.loads((FIXTURES/'kb_articles.json').read_text())
    if kind=='empty_kb':a=[]
    if kind=='duplicate_ticket':t.append(t[0])
    if kind=='duplicate_article':a.append(a[0])
    if kind=='blank':t[0]['message']='   '
    (tmp_path/'tickets.json').write_text(json.dumps(t));(tmp_path/'kb_articles.json').write_text(json.dumps(a))
    if kind=='bad_json':(tmp_path/'tickets.json').write_text('{bad')
    if kind=='nan':(tmp_path/'tickets.json').write_text('[NaN]')
    with pytest.raises(ValueError):load_data(tmp_path)

def test_simultaneous_identical_generation_single_flight(tmp_path,data):
    from concurrent.futures import ThreadPoolExecutor
    fake=FakeGenerator()
    p=Pipeline(data[1],Database(tmp_path/'cache'),generator=fake,model='test/model')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:p.process(data[0][0]),range(2)))
    assert results[0]==results[1] and fake.calls==1

def test_advice_refusal_survives_zero_retrieval(pipeline):
    result,_=pipeline.process(Ticket(id='unseen',message='Should I sell?',language='en'))
    assert result.intent=='trading_advice_request'
    assert 'cannot provide' in result.reply_draft
    assert not result.grounded and result.needs_human_escalation

def test_installed_litellm_sdk_mock_response(monkeypatch,data):
    """Check the actual locked SDK contract without contacting a model provider."""
    monkeypatch.setenv('LITELLM_LOCAL_MODEL_COST_MAP','True')
    from litellm import completion
    reply='Please check transaction history.'
    payload=json.dumps({'reply_draft':reply,'sources':[{'sentence':reply,'article_id':'A1','quote':'check transaction history'}]})
    def mocked(**kwargs):return completion(**kwargs,mock_response=payload)
    ticket=data[0][0];retriever=LexicalBm25Retriever(data[1])
    result=LiteLLMGenerator('ollama_chat/test-fixture',completion=mocked).generate(ticket,RuleClassifier().classify(ticket.message),retriever.retrieve(ticket.message))
    assert result.reply_draft==reply and result.mode=='llm'

def test_changed_retrieval_context_and_prompt_invalidate_cache(tmp_path,data,monkeypatch):
    fake=FakeGenerator();store=Database(tmp_path/'cache')
    pipeline=Pipeline(data[1],store,generator=fake,model='test/model')
    pipeline.process(data[0][0]);assert fake.calls==1
    original=pipeline.retriever.retrieve
    monkeypatch.setattr(pipeline.retriever,'retrieve',lambda q:[h.model_copy(update={'score':h.score*.9}) for h in original(q)])
    pipeline.process(data[0][0]);assert fake.calls==2
    monkeypatch.setattr('ticket_service.pipeline.PROMPT_VERSION','changed-prompt')
    pipeline.process(data[0][0]);assert fake.calls==3

def test_offline_reproducible_across_processes_and_hash_seeds(tmp_path):
    import os
    import subprocess
    import sys
    for index,seed in enumerate(('1','9123')):
        subprocess.run([sys.executable,str(ROOT/'main.py'),'--mode','offline',
            '--cache',str(tmp_path/f'{index}.db'),'--output-dir',str(tmp_path/str(index))],
            cwd=ROOT,env={**os.environ,'PYTHONHASHSEED':seed},check=True,capture_output=True)
    for artifact in ('results.json','debug_report.json'):
        assert (tmp_path/'0'/artifact).read_bytes()==(tmp_path/'1'/artifact).read_bytes()

@pytest.mark.parametrize('invalid_file', ['tickets.json', 'kb_articles.json'])
def test_invalid_batch_preserves_existing_artifacts(tmp_path, invalid_file):
    """Input failure must not destroy the last usable batch for the evaluator."""
    source = tmp_path / 'input'
    output = tmp_path / 'output'
    source.mkdir(); output.mkdir()
    for name in ('tickets.json', 'kb_articles.json'):
        (source / name).write_bytes((FIXTURES / name).read_bytes())
    previous = {'results.json': b'["previous results"]\n', 'debug_report.json': b'["previous trace"]\n'}
    for name, content in previous.items():
        (output / name).write_bytes(content)
    (source / invalid_file).write_text('{invalid')
    with pytest.raises(ValueError):
        run(source, output, 'offline', tmp_path / 'cache.db')
    assert {name: (output / name).read_bytes() for name in previous} == previous
    assert sorted(path.name for path in output.iterdir()) == sorted(previous)


def test_shared_cached_candidate_keeps_each_ticket_identity(tmp_path, data):
    fake = FakeGenerator()
    pipeline = Pipeline(data[1], Database(tmp_path / 'cache.db'), generator=fake, model='test/model')
    first, first_debug = pipeline.process(data[0][0], namespace='alice')
    replacement = data[0][0].model_copy(update={'id': 'new-ticket-same-message'})
    second, second_debug = pipeline.process(replacement, namespace='alice')
    assert fake.calls == 1
    assert first.ticket_id != second.ticket_id == replacement.id
    assert second_debug['ticket_id'] == replacement.id
    assert first_debug['cache_key'] == second_debug['cache_key']
    assert first.reply_draft == second.reply_draft


def test_reordered_kb_reuses_same_cache(tmp_path, data):
    fake = FakeGenerator(); store = Database(tmp_path / 'cache.db')
    first = Pipeline(data[1], store, generator=fake, model='test/model').process(data[0][0])
    second = Pipeline(list(reversed(data[1])), store, generator=fake, model='test/model').process(data[0][0])
    assert first == second and fake.calls == 1


def test_unknown_model_citation_cannot_claim_grounding(tmp_path, data):
    class UnknownSourceGenerator(FakeGenerator):
        def generate(self, ticket, prediction, hits):
            result = super().generate(ticket, prediction, hits)
            result.sources = [source.model_copy(update={'article_id': 'not-in-kb'}) for source in result.sources]
            return result
    pipeline = Pipeline(data[1], Database(tmp_path / 'cache.db'), generator=UnknownSourceGenerator(), model='test/model')
    result, debug = pipeline.process(data[0][0])
    assert not result.grounded and result.needs_human_escalation
    assert 'insufficient_grounding' in result.safety_flags
    assert debug['unsupported_claims'] and 'not-in-kb' not in result.retrieved_articles


def test_advice_never_calls_configured_model(tmp_path, data):
    fake = FakeGenerator('Buy BTC today.')
    pipeline = Pipeline(data[1], Database(tmp_path / 'cache.db'), generator=fake, model='test/model')
    result, _ = pipeline.process(data[0][3])
    assert fake.calls == 0
    assert 'cannot provide' in result.reply_draft and 'advice_request' in result.safety_flags
