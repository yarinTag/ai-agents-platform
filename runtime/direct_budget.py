"""Per-dispatch Direct API budget lease for trusted task workers."""
import json
import math
import os

from storage.direct_budget import DirectBudgetContext, reserve_direct
from storage.hosted_budget import settle
from .direct_pricing import request_cost_bound


class DirectBudgetError(ValueError):
    """The durable budget or current task scope denied dispatch."""


class DirectBudget:
    def __init__(self, provider, model, policy, max_tokens, session_id=None, max_budget=None):
        if max_tokens <= 0 or (max_budget is not None and (not math.isfinite(max_budget) or max_budget < 0)):
            raise DirectBudgetError('Model output and budget limits must be finite and non-negative.')
        self.policy = policy
        self.provider = provider
        self.max_tokens = max_tokens
        self.max_budget = max_budget
        self.spent = 0.0
        self.identity = None
        self.reserved = None
        self.dispatched = False
        self.db = self.context = None
        task = os.getenv('PLATFORM_PROVIDER_TASK_ID')
        if task:
            from persistence import DatabaseManager
            self.db = DatabaseManager(os.environ['PLATFORM_PROVIDER_DB'])
            self.context = DirectBudgetContext(task, os.environ['PLATFORM_PROVIDER_AGENT_ID'],
                os.environ['PLATFORM_PROVIDER_ORGANIZATION'], os.getenv('PLATFORM_PROVIDER_DEPARTMENT') or None, model,
                provider, os.environ['PLATFORM_PROVIDER_VERSION'], session_id=session_id)

    def before_send(self, body):
        if self.identity:
            raise ValueError('A Direct model request is already reserved.')
        rates = self.policy['rates']
        amount = None
        if rates is not None and (self.context is not None or self.max_budget is not None):
            # Full transcript (including thread replay) bounds text tokens plus wire framing.
            upper = len(json.dumps(body, ensure_ascii=False).encode('utf-8')) + 4096
            amount = request_cost_bound(self.provider, upper, self.max_tokens, rates)
        if self.max_budget is not None and (amount is None or self.spent + amount > self.max_budget):
            raise DirectBudgetError('The remaining API budget is too small for another model request.')
        if self.context is not None:
            try:
                self.identity = reserve_direct(self.db, self.context, amount, {**self.policy, 'provider': self.provider})
            except ValueError as exc:
                raise DirectBudgetError(str(exc)) from exc
        self.reserved = amount if self.identity is not None or self.max_budget is not None else None
        self.dispatched = True

    def finish(self, cost=None, usage=None):
        exceeded = self.reserved is not None and cost is not None and cost > self.reserved
        if self.identity is not None:
            settle(self.db, self.identity, cost, usage)
            self.identity = None
        if cost is not None:
            self.spent += cost
        self.reserved = None
        self.dispatched = False
        return exceeded
