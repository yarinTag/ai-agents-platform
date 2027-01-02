"""
Workflow Definition Parser:
Loads, validates, and converts workflow definitions between YAML and JSON formats.
Supports declarative playbooks with DAG dependencies, explicit flow transitions,
triggers with conditional matching, and step-level skills.
"""

import json
import re
import yaml
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Any, Union, TYPE_CHECKING

if TYPE_CHECKING:
    from .shared_workspace import SharedWorkspace


def _slugify(text: str) -> str:
    """Convert text to a clean slug identifier."""
    if not text:
        return ""
    s = text.lower().strip()
    s = re.sub(r'[^\w\s-]', '', s)
    s = re.sub(r'[\s_]+', '-', s)
    return s.strip('-')


@dataclass
class WorkflowStepDefinition:
    """Definition of an individual step in a workflow."""
    key: str
    name: str
    agent_id: str
    prompt_template: str
    depends_on: List[str] = field(default_factory=list)
    condition: Optional[str] = None
    timeout_seconds: int = 300
    acceptance_criteria: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 0
    retry_backoff_seconds: int = 0
    allow_failure: bool = False
    estimated_cost_usd: float = 0.0
    mcp_servers: List[str] = field(default_factory=list)
    skills: List[str] = field(default_factory=list)
    params: Dict[str, Any] = field(default_factory=dict)
    type: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        for field_name in ('max_retries', 'retry_backoff_seconds', 'allow_failure'):
            if not d[field_name]:
                d.pop(field_name)
        if not self.mcp_servers:
            d.pop("mcp_servers", None)
        if not self.skills:
            d.pop("skills", None)
        if not self.condition:
            d.pop("condition", None)
        if not self.acceptance_criteria:
            d.pop("acceptance_criteria", None)
        if not self.params:
            d.pop("params", None)
        if self.type is None:
            d.pop("type", None)
        return d


@dataclass
class WorkflowDefinition:
    """Full workflow definition containing metadata, triggers, steps, and flow."""
    id: str
    name: str
    description: Optional[str] = None
    department_id: Optional[str] = None
    priority: int = 0
    timeout_ms: int = 0
    triggers: List[Dict[str, Any]] = field(default_factory=list)
    steps: List[WorkflowStepDefinition] = field(default_factory=list)
    flow: List[Dict[str, str]] = field(default_factory=list)
    cron_expression: Optional[str] = None
    webhook_enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)
    skills: List[Dict[str, Any]] = field(default_factory=list)
    mcp_servers: List[str] = field(default_factory=list)
    settings: Dict[str, Any] = field(default_factory=dict)
    shared_workspace: Optional["SharedWorkspace"] = None
    branch_plan: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    lock_key: Optional[str] = None
    debounce_seconds: int = 0

    def to_dict(self) -> Dict[str, Any]:
        res: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "department_id": self.department_id,
        }
        if self.priority:
            res["priority"] = self.priority
        if self.timeout_ms:
            res["timeoutMs"] = self.timeout_ms
        if self.triggers:
            res["triggers"] = self.triggers
        if self.mcp_servers:
            res["mcp_servers"] = self.mcp_servers
        if self.skills:
            res["skills"] = self.skills
        if self.settings:
            res["settings"] = self.settings
        if self.shared_workspace is not None:
            res["shared_workspace"] = self.shared_workspace.model_dump(exclude_unset=True)
        res["steps"] = [s.to_dict() for s in self.steps]
        if self.flow:
            res["flow"] = self.flow
        if self.lock_key is not None:
            res['lock_key'] = self.lock_key
            res['debounce_seconds'] = self.debounce_seconds
        res["cron_expression"] = self.cron_expression
        res["webhook_enabled"] = self.webhook_enabled
        res["metadata"] = self.metadata
        return res

    def to_json(self, indent: int = 2) -> str:
        """Convert workflow definition to JSON string."""
        return json.dumps(self.to_dict(), indent=indent)

    def to_yaml(self) -> str:
        """Convert workflow definition to YAML string."""
        return yaml.dump(self.to_dict(), sort_keys=False)


class WorkflowParser:
    """Parses, validates, and serializes workflow YAML/JSON."""

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> WorkflowDefinition:
        """Parse raw dictionary into WorkflowDefinition with flow resolution."""
        from .step_attempts import attempt_options, validate_attempt_scope
        steps_raw = data.get("steps", [])
        parsed_steps: List[WorkflowStepDefinition] = []

        flow_raw = data.get("flow", [])
        flow_deps: Dict[str, List[str]] = {}

        # Parse flow transitions (from -> to)
        for transition in flow_raw:
            if isinstance(transition, dict):
                src = transition.get("from", "").strip()
                dst = transition.get("to", "").strip()
                if dst:
                    if dst not in flow_deps:
                        flow_deps[dst] = []
                    if src and src not in flow_deps[dst]:
                        flow_deps[dst].append(src)

        for s in steps_raw:
            name = s.get("name", "")
            raw_key = s.get("key") or s.get("id") or _slugify(name) or f"step_{len(parsed_steps)+1}"
            # Explicit keys are stable identifiers used by dependencies and prompt references.
            step_key = str(raw_key)

            # Determine agent_id from step or params
            params = s.get("params", {})
            agent_id = s.get("agent_id") or params.get("agentId") or s.get("agent") or "default-agent"

            # Determine prompt from instructions, prompt_template, prompt, or action
            prompt = s.get("prompt_template") or s.get("instructions") or s.get("prompt") or s.get("action") or ""

            # Determine timeout (seconds)
            timeout_sec = int(s.get("timeout_seconds") or 0)
            if not timeout_sec:
                if "stepMaxDurationMinutes" in s:
                    timeout_sec = int(s["stepMaxDurationMinutes"]) * 60
                elif "timeoutMs" in s:
                    timeout_sec = int(s["timeoutMs"]) // 1000
                else:
                    timeout_sec = 300

            # Dependencies: combine explicit depends_on with flow transitions
            deps = list(s.get("depends_on", []))
            if step_key in flow_deps:
                for src_dep in flow_deps[step_key]:
                    if src_dep not in deps:
                        deps.append(src_dep)
            # Also check if raw_key in flow_deps
            if raw_key in flow_deps and raw_key != step_key:
                for src_dep in flow_deps[raw_key]:
                    if src_dep not in deps:
                        deps.append(src_dep)

            parsed_steps.append(
                WorkflowStepDefinition(
                    key=step_key,
                    name=name or step_key,
                    agent_id=agent_id,
                    prompt_template=prompt,
                    depends_on=deps,
                    condition=s.get("condition"),
                    timeout_seconds=timeout_sec,
                    acceptance_criteria=s.get("acceptance_criteria"),
                    retry_count=int(s.get("retry_count", 0)),
                    **attempt_options(s),
                    estimated_cost_usd=float(s.get("estimated_cost_usd", 0.0)),
                    mcp_servers=s.get("mcp_servers", []),
                    skills=s.get("skills", []),
                    params=params,
                    type=s.get('type') if s.get('type') in ('script.run', 'agent.session', 'git.clone') else None,
                )
            )

        name = data.get("name", "Unnamed Workflow")
        wf_id = data.get("id") or _slugify(name) or "unnamed-workflow"

        timeout_ms = int(data.get("timeoutMs") or data.get("timeout_ms") or 0)
        priority = int(data.get("priority", 0))
        triggers = data.get("triggers", [])
        shared_workspace = None
        if "shared_workspace" in data:
            from .shared_workspace import parse_shared_workspace
            shared_workspace = parse_shared_workspace(data["shared_workspace"])
        from .branch_routing import plan_branches
        from .resource_locks import parse_lock_policy
        lock_policy = parse_lock_policy(data)
        from .script_config import checkout_input, script_configuration
        from .git_clone_config import clone_configuration
        from .agent_session_config import session_configuration
        by_key = {step.key: step for step in parsed_steps}
        for step in parsed_steps:
            validate_attempt_scope(step, data.get('settings'), shared_workspace, data.get('mcp_servers'))
            if clone_configuration(step) and shared_workspace is not None:
                raise ValueError('git.clone cannot use a shared workspace workflow.')
            if script_configuration(step):
                if shared_workspace is not None:
                    raise ValueError('script.run cannot use a shared workspace workflow.')
                if source := checkout_input(step):
                    checkout = clone_configuration(by_key.get(source.step)) if source.step in step.depends_on else None
                    if (not checkout or source.repository not in
                            {item.alias for item in checkout.repos} - checkout.submodule_parents().keys()):
                        raise ValueError('script.run must name a repository from a directly dependent git.clone step.')
            if session_configuration(step) and shared_workspace is not None:
                raise ValueError('agent.session cannot use a shared workspace workflow.')
        branch_plan = plan_branches(parsed_steps, flow_raw)
        if shared_workspace is not None and branch_plan:
            raise ValueError('SHARED_WORKSPACE_DAG: shared workspace execution requires a fixed unconditional workflow graph.')

        return WorkflowDefinition(
            id=wf_id,
            name=name,
            description=data.get("description"),
            department_id=data.get("department_id"),
            priority=priority,
            timeout_ms=timeout_ms,
            triggers=triggers,
            steps=parsed_steps,
            flow=flow_raw,
            cron_expression=data.get("cron_expression"),
            webhook_enabled=bool(data.get("webhook_enabled", True)),
            metadata=data.get("metadata", {}),
            skills=data.get("skills", []),
            mcp_servers=data.get("mcp_servers", []),
            settings=data.get("settings") or {},
            shared_workspace=shared_workspace,
            branch_plan=branch_plan,
            lock_key=lock_policy.template if lock_policy else None,
            debounce_seconds=lock_policy.debounce_seconds if lock_policy else 0,
        )

    @classmethod
    def from_yaml(cls, yaml_content: str) -> WorkflowDefinition:
        """Parse a YAML string into a WorkflowDefinition."""
        parsed = yaml.safe_load(yaml_content)
        if not isinstance(parsed, dict):
            raise ValueError("YAML content must be a mapping/dictionary")
        return cls.from_dict(parsed)

    @classmethod
    def from_json(cls, json_content: str) -> WorkflowDefinition:
        """Parse a JSON string into a WorkflowDefinition."""
        parsed = json.loads(json_content)
        if not isinstance(parsed, dict):
            raise ValueError("JSON content must be a mapping/dictionary")
        return cls.from_dict(parsed)

    @classmethod
    def yaml_to_json(cls, yaml_content: str, indent: int = 2) -> str:
        """Convert a YAML workflow definition directly to JSON string."""
        wf = cls.from_yaml(yaml_content)
        return wf.to_json(indent=indent)

    @classmethod
    def json_to_yaml(cls, json_content: str) -> str:
        """Convert a JSON workflow definition directly to YAML string."""
        wf = cls.from_json(json_content)
        return wf.to_yaml()


def workflow_domain_id(step):
    params = step.params or {}
    if 'agent_domain_id' not in params:
        return None
    domain_id = params['agent_domain_id']
    if (not isinstance(domain_id, str) or not re.fullmatch(r'dom_[a-f0-9]{12}', domain_id)
            or step.type not in (None, 'agent', 'agent.run')
            or set(params).intersection({'human_approval', 'dag_approval', 'shared_workspace', 'session',
                                         'channel_action', 'script', 'repos', 'open_pr_source',
                                         'discover_open_prs_author', 'pr_write_approval'})):
        raise ValueError('A valid agent domain requires an ordinary agent step.')
    return domain_id


def validate_workflow_definition(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("steps", []), list):
        raise ValueError("Workflow definition must be an object with a steps array")
    parsed = WorkflowParser.from_dict(data)
    from .settings import validate_settings
    settings = validate_settings(data.get("settings"))
    from .notification_modes import MODES
    binding = parsed.metadata.get('channel_binding')
    if binding is not None and (not isinstance(binding, dict) or binding.get('notify_mode', 'ON_COMPLETE') not in MODES):
        raise ValueError('Invalid workflow channel notification mode.')
    from .backend_policy import validate_step_backends
    validate_step_backends(parsed)
    from .approval_config import validate_gates
    validate_gates(parsed)
    from .channel_action import action_configuration
    from integrations.repo_workspace import workspace_configuration
    for step in parsed.steps:
        workflow_domain_id(step)
        action_configuration(step)
        workspace_configuration(step)
    keys = [step.get("key") or step.get("id") or item.key
            for step, item in zip(data.get("steps", []), parsed.steps)]
    if len(set(keys)) != len(keys):
        raise ValueError("Workflow step keys must be unique")
    if settings.online_evaluation and not set(settings.online_evaluation.output_steps) <= set(keys):
        raise ValueError('Evaluation outputs must reference existing workflow steps.')
    deps = {}
    for key, step in zip(keys, data.get("steps", [])):
        dependencies = step.get("depends_on", [])
        if not isinstance(dependencies, list) or not all(isinstance(dep, str) for dep in dependencies):
            raise ValueError("Step depends_on must be an array of step keys")
        deps[key] = set(dependencies)
    for transition in data.get("flow", []):
        src, dst = transition.get("from"), transition.get("to")
        if dst not in deps or (src and src not in deps):
            raise ValueError("Workflow flow references an unknown step")
        if src:
            deps[dst].add(src)
    if any(parent not in deps for parents in deps.values() for parent in parents):
        raise ValueError("Workflow dependency references an unknown step")
    pending = {key: set(parents) for key, parents in deps.items()}
    while pending:
        ready = {key for key, parents in pending.items() if not parents}
        if not ready:
            raise ValueError("Workflow dependencies contain a cycle")
        pending = {key: parents - ready for key, parents in pending.items() if key not in ready}
    from .shared_workspace import validate_shared_workspace
    validate_shared_workspace(parsed)
    return data
