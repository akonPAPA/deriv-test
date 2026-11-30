"""Guard the security-relevant realm import contract, independent of a running IdP."""
import json
from main import ROOT

def test_self_registration_has_customer_only_default_role():
    realm=json.loads((ROOT/'infra/realm.json').read_text())
    assert realm['registrationAllowed'] and realm['verifyEmail']
    roles={r['name']:r for r in realm['roles']['realm']}
    default=roles[realm['defaultRole']['name']]
    assert default['composites']['realm']==['customer']
    client=next(c for c in realm['clients'] if c['clientId']=='support-web')
    assert not client['publicClient'] and not client['directAccessGrantsEnabled']
    assert client['attributes']['pkce.code.challenge.method']=='S256'
    assert client['redirectUris']==['http://localhost:8000/auth/callback']
    assert all('support' not in roles[r].get('composites',{}).get('realm',[]) for r in ['customer'])

def test_email_first_theme_keeps_password_validation_conditional():
    template=(ROOT/'infra/themes/support/login/register.ftl').read_text()
    assert '<#if passwordRequired??>\n            <@validator.templates/>' in template
    assert '<@validator.script field="password"/>' in template
