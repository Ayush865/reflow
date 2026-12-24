import pytest

from reflow.domain.errors import InvalidTransitionError
from reflow.domain.runs.states import ACTIVE, TRANSITIONS, RunState, check_transition

S = RunState


def test_only_a_certified_run_can_be_published():
    assert [s for s in S if S.PUBLISHED in TRANSITIONS[s]] == [S.READY_TO_PUBLISH]


def test_only_validation_leads_to_ready():
    assert [s for s in S if S.READY_TO_PUBLISH in TRANSITIONS[s]] == [S.VALIDATING]


@pytest.mark.parametrize("state", [S.PUBLISHED, S.CANCELLED, S.STALE, S.REJECTED])
def test_final_states_have_no_exit(state):
    assert not TRANSITIONS[state]
    assert state not in ACTIVE


def test_illegal_transition_is_refused_with_both_states_named():
    with pytest.raises(InvalidTransitionError, match="FAILED to PUBLISHED"):
        check_transition(S.FAILED, S.PUBLISHED)


def test_every_state_is_reachable():
    seen, todo = set(), [S.CREATED]
    while todo:
        state = todo.pop()
        if state not in seen:
            seen.add(state)
            todo.extend(TRANSITIONS[state])
    assert seen == set(S)
