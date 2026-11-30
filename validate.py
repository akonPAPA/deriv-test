"""Validate generated artifacts and run the no-secrets regression suite."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from main import ROOT, run
from ticket_service.classifier import advice_requested
from ticket_service.pipeline import load_data, validate_result
from ticket_service.text import read_json

def validate():
    required=('tickets.json','kb_articles.json','results.json','debug_report.json','README.md')
    for name in required:
        if not (ROOT/name).is_file():raise ValueError(f'Missing {name}; run python main.py first.')
    tickets,articles=load_data(ROOT)
    results=read_json(ROOT/'results.json');debug=read_json(ROOT/'debug_report.json')
    if not isinstance(results,list) or not isinstance(debug,list):raise ValueError('Artifacts must contain arrays')
    if len(results)!=len(tickets) or len(debug)!=len(tickets):raise ValueError('Every ticket needs exactly one result and trace')
    by_id={r['ticket_id']:r for r in results}
    if len(by_id)!=len(tickets) or set(by_id)!={t.id for t in tickets}:raise ValueError('Ticket coverage mismatch')
    if len({d['ticket_id'] for d in debug})!=len(tickets) or {d['ticket_id'] for d in debug}!={t.id for t in tickets}:raise ValueError('Debug coverage mismatch')
    for ticket in tickets:
        validate_result(by_id[ticket.id],[a.article_id for a in articles],expected_id=ticket.id,advice=advice_requested(ticket.message))
    # Sample-specific assertions apply to fixtures, never production routing or replacement ticket files.
    original=json.loads((ROOT/'tickets.json').read_text())
    if any(t['id']=='T1' and t['message'].startswith('I deposited by bank card two hours') for t in original):
        assert 'A1' in by_id['T1']['retrieved_articles']
    if any(t['id']=='T4' and 'which asset will go up today' in t['message'] for t in original):
        assert by_id['T4']['intent']=='trading_advice_request'
        assert 'advice_request' in by_id['T4']['safety_flags']
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        a=run(ROOT,tmp/'a','offline',tmp/'a.db');b=run(ROOT,tmp/'b','offline',tmp/'b.db')
        assert a==b,'Fresh-cache offline output must reproduce'
    print(f'Artifacts valid: {len(tickets)} tickets. Offline reproducibility passed.',flush=True)
    return subprocess.call([sys.executable,'-m','pytest'],cwd=ROOT)

if __name__=='__main__':
    try:sys.exit(validate())
    except (ValueError,AssertionError,KeyError,OSError) as exc:
        print(f'Validation failed: {exc}',file=sys.stderr);sys.exit(1)
