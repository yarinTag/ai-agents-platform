"""Contract data only. No provider, worker, socket or credentials."""
import json

import pytest

from runner.internal_inference import Route, response
from workflows.runner_pilot import Pilot, fingerprint


def policy_pair():
    route = Route(host='model.corp.internal',ip='10.1.2.3',port=443,
        ca_sha256='1'*64,server_sha256='2'*64,client_sha256='3'*64,
        max_input_tokens=3000,input_micros_per_million=500000,output_micros_per_million=1500000)
    policy = Pilot(version='runner.v1',organization_id='org-a',installation='site',revision=1,
        model='internal-model',max_request_micros=3000,max_output_tokens=1000,
        profiles_sha256='4'*64,broker_public_key='5'*64,inference_sha256=fingerprint(route.model_dump()))
    return route,policy


@pytest.mark.parametrize('change',[dict(ip='127.0.0.1'),dict(ip='169.254.169.254'),dict(ip='8.8.8.8'),
    dict(host='other.example/path'),dict(port=8443),dict(output_micros_per_million=1500001)])
def test_binding_and_ceiling(change):
    route,policy = policy_pair()
    route.check(policy)
    other = Route.model_validate({**route.model_dump(),**change})
    with pytest.raises(PermissionError):
        other.check(policy)
    if 'port' not in change:
        with pytest.raises(PermissionError):
            other.check(policy.model_copy(update=dict(inference_sha256=fingerprint(other.model_dump()))))


def test_usage_and_tool_free_result():
    route,policy = policy_pair()
    obj = dict(model=policy.model,choices=[dict(finish_reason='stop',message=dict(role='assistant',content='ok'))],
               usage=dict(prompt_tokens=2,completion_tokens=1,total_tokens=3))
    def parse():
        return response(json.dumps(obj).encode(),route,policy)
    assert parse() == ('ok',dict(input_tokens=2,output_tokens=1,charged_micros=3,status='COMPLETED'))
    obj['choices'][0]['finish_reason']='length'
    assert parse()[1]['status']=='FAILED'
    for key,value in [('completion_tokens',True),('prompt_tokens',3001),('total_tokens',4)]:
        old = obj['usage'][key]
        obj['usage'][key] = value
        with pytest.raises(ValueError):
            parse()
        obj['usage'][key] = old
    with pytest.raises(ValueError):
        response(b'{"model":"other",'+json.dumps(obj).encode()[1:],route,policy)
    obj['choices'][0]['message']['tool_calls'] = []
    with pytest.raises(ValueError):
        parse()
