"""Offline review policy contracts; no provider, database or model substitutes."""
import pytest

from integrations.github_pr_evidence import review_requirement
from integrations.github_prs import readiness_blockers
from integrations.pr_approval_policy import review_satisfied


@pytest.mark.parametrize('user,exempt', [
    ({'login': 'dependabot[bot]', 'type': 'Bot'}, True),
    ({'login': 'dependabot[bot]', 'type': 'User'}, False),
    ({'login': 'dependabot[bot]'}, False),
    ({'login': 'dependabot', 'type': 'Bot'}, False),
    ({'login': 'other[bot]', 'type': 'Bot'}, False),
    ({}, False),
])
def test_dependabot_exemption_requires_exact_provider_identity(user, exempt):
    approved, satisfied, reason = review_requirement(
        {'user': user}, [], {'required_approvals': 2})
    assert approved is False
    assert satisfied is exempt
    assert reason == ('dependabot' if exempt else None)


def test_ordinary_review_count_and_legacy_evidence_remain_required():
    row = {'user': {'login': 'developer', 'type': 'User'}}
    assert review_requirement(row, [{'trusted_approval': True}],
                              {'required_approvals': 2}) == (False, False, None)
    assert review_requirement(row, [{'trusted_approval': True}],
                              {'required_approvals': 1}) == (True, True, None)
    assert review_satisfied({'review_approved': True})
    assert not review_satisfied({'review_approved': False})
    assert not review_satisfied({})
    assert review_satisfied({'review_approved': False, 'review_requirement_satisfied': True})
    assert not review_satisfied({'review_approved': True, 'review_requirement_satisfied': False})


def test_dependabot_exemption_does_not_remove_change_requests_or_ci_blockers():
    row = {'user': {'login': 'dependabot[bot]', 'type': 'Bot'}}
    reviews = [{'trusted_approval': False, 'state': 'CHANGES_REQUESTED'}]
    assert review_requirement(row, reviews, {'required_approvals': 1})[1]
    pull = {'state': 'open', 'draft': False, 'mergeable': True, 'mergeable_state': 'clean'}
    blockers = readiness_blockers(pull, False, False, False, reviews)
    assert 'A reviewer requested changes' in blockers
    assert 'CI is missing, pending or unsuccessful' in blockers
