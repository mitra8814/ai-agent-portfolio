'''Tool specs, validation, runtime execution, and the circuit breaker.'''

import pytest

from conversation_agent import tools
from conversation_agent.stages import LIFECYCLE
from conversation_agent.tools import breaker as breaker_module
from conversation_agent.tools import runtime as runtime_module


def test_tool_specs_surface():
    '''The catalog declares eight tools with lifecycle stages and fallbacks.'''
    assert set(tools.TOOL_SPECS) == {
        'find_product', 'search_faq', 'fetch_profile', 'check_order',
        'start_order', 'escalate_to_human', 'record_concern', 'send_media'}
    for name, spec in tools.TOOL_SPECS.items():
        assert spec.name == name
        assert spec.stages and set(spec.stages) <= set(LIFECYCLE)
        assert spec.fallback_message


def test_list_tools_filtering():
    '''list_tools returns all specs, and only NEW-safe tools for NEW.'''
    assert len(tools.list_tools()) == len(tools.TOOL_SPECS)
    new_names = {spec.name for spec in tools.list_tools('NEW')}
    assert new_names == {'find_product', 'search_faq', 'escalate_to_human', 'record_concern'}


def test_lookup_known_and_unknown():
    '''lookup returns specs and raises KeyError for unknown names.'''
    assert tools.lookup('find_product').kind == 'knowledge'
    with pytest.raises(KeyError):
        tools.lookup('no_such_tool')


def test_validate_missing_required_argument():
    '''A missing required argument fails validation.'''
    result = tools.validate('search_faq', {})
    assert result['ok'] is False
    assert 'missing required argument: question' in result['errors']


def test_validate_bad_enum_and_type():
    '''Enum and type violations are reported per declared field.'''
    enum_result = tools.validate('record_concern', {'kind': 'color'})
    assert enum_result['ok'] is False
    assert any('invalid value for kind' in error for error in enum_result['errors'])
    type_result = tools.validate('start_order', {'user_id': 'u', 'item_id': 'i', 'quantity': 'two'})
    assert type_result['ok'] is False
    assert any('invalid type for quantity' in error for error in type_result['errors'])
    bool_result = tools.validate('start_order', {'user_id': 'u', 'item_id': 'i', 'quantity': True})
    assert bool_result['ok'] is False


def test_validate_extra_keys_tolerated_and_valid_args():
    '''Extra keys are tolerated and fully valid arguments pass.'''
    extra = tools.validate('find_product', {'query': 'widget', 'mystery': 1})
    assert extra['ok'] is True and extra['errors'] == ()
    good = tools.validate('send_media', {'item_id': 'SAMPLE-ITEM-1', 'kind': 'photo'})
    assert good == {'ok': True, 'errors': ()}


def test_validate_unknown_tool_never_raises():
    '''An unknown tool name surfaces as an error entry, not an exception.'''
    result = tools.validate('no_such_tool', {})
    assert result['ok'] is False
    assert result['errors'] == ('unknown tool: no_such_tool',)


def test_runtime_success_path_calls_audit_hook(toolbox):
    '''A valid call returns the handler result and reports to the audit hook.'''
    calls = []
    runtime = tools.ToolRuntime(audit=lambda *args: calls.append(args))
    outcome = runtime.run('find_product', {'query': 'widget'}, tools.Toolbox.seeded())
    assert outcome['ok'] is True
    assert outcome['result']['found'] is True
    assert outcome['result']['count'] == 1
    assert outcome['error'] == ''
    assert isinstance(outcome['elapsed_ms'], int)
    assert len(calls) == 1
    assert calls[0][0] == 'find_product' and calls[0][2] is True


def test_runtime_invalid_arguments_fall_back(toolbox):
    '''Invalid arguments answer with the spec fallback and ok False.'''
    outcome = tools.ToolRuntime().run('search_faq', {}, toolbox)
    assert outcome['ok'] is False
    assert outcome['error'] == 'invalid_arguments'
    assert outcome['fallback_message'] == tools.TOOL_SPECS['search_faq'].fallback_message
    assert outcome['result']['errors']


def test_runtime_unknown_tool(toolbox):
    '''An unknown tool fails with the unknown_tool error and generic fallback.'''
    outcome = tools.ToolRuntime().run('time_travel', {}, toolbox)
    assert outcome['ok'] is False
    assert outcome['error'] == 'unknown_tool'
    assert outcome['fallback_message'] == runtime_module.GENERIC_FALLBACK


def _boom_spec():
    '''A probe spec whose handler fails four times, then succeeds.'''
    return tools.ToolSpec(
        name='boom', kind='probe', summary='Fails four times, then succeeds.',
        stages=LIFECYCLE, input_fields={}, fallback_message='The probe is unavailable.',
        rate=(99, 99))


def test_breaker_opens_half_opens_and_closes(toolbox, monkeypatch):
    '''4 failures open the circuit; after open_seconds a success closes it again.'''
    clock = {'now': 1000.0}
    handler_calls = []

    def flaky_handler(args, box):
        handler_calls.append(1)
        if len(handler_calls) <= 4:
            raise RuntimeError('probe down')
        return {'recovered': True}

    monkeypatch.setattr(
        runtime_module, 'MOCK_HANDLERS', {**tools.MOCK_HANDLERS, 'boom': flaky_handler})
    breaker = breaker_module.CircuitBreaker(
        fail_threshold=4, open_seconds=120, clock=lambda: clock['now'])
    audits = []
    runtime = tools.ToolRuntime(
        specs={**tools.TOOL_SPECS, 'boom': _boom_spec()},
        breaker=breaker, audit=lambda *args: audits.append(args))

    for _ in range(4):
        outcome = runtime.run('boom', {}, toolbox)
        assert outcome['ok'] is False and outcome['error'] == 'tool_error'
    assert breaker.blocks('boom') is True
    assert breaker.state == 'open'
    outcome = runtime.run('boom', {}, toolbox)
    assert outcome['error'] == 'breaker_open'
    assert outcome['fallback_message'] == 'The probe is unavailable.'
    assert len(handler_calls) == 4
    assert audits[-1][0] == 'boom' and audits[-1][4] == 'breaker_open'

    clock['now'] += 121
    assert breaker.blocks('boom') is False
    assert breaker.state == 'half-open'
    outcome = runtime.run('boom', {}, toolbox)
    assert outcome['ok'] is True and outcome['result'] == {'recovered': True}
    assert breaker.blocks('boom') is False
    assert breaker.state == 'closed'
    assert len(handler_calls) == 5
