"""Workflow API composition and compatibility exports."""
from ..dependencies import get_db_manager
from .router_composition import compose_routers
from .workflows_models import *
from .workflows_mapping import _workflow_actor, _check_workflow_scope, _workflow_to_response, _execution_to_response
from . import workflows_generation as _generation
from .workflows_generation import *
from . import workflows_crud as _crud
from .workflows_crud import *
from . import workflows_channels as _channels
from .workflows_channels import *
from . import workflows_execution as _execution
from .workflows_execution import *
from . import workflows_playground as _playground
from .workflows_playground import *
from . import workflows_queries as _queries
from .workflows_queries import *


from . import workflow_chat as _chat
from . import workflows_settings as _settings
from . import workflows_approvals as _approvals
from . import workflows_pr_diff as _pr_diff
from . import workflows_channel_triggers as _channel_triggers
from . import workflows_dag_approvals as _dag_approvals

from . import workflows_reliability as _reliability
from . import workflows_impact as _impact
from . import workflow_impact_reconcile as _impact_reconcile
from . import workflows_online_evaluation as _online_evaluation
from . import workflows_activity as _activity
from . import workflows_tool_activity as _tool_activity
from . import workflows_controls as _controls
from . import workflows_resource_locks as _resource_locks
from . import workflows_schedule as _schedule

router = compose_routers(
    _reliability.router, _impact.router, _impact_reconcile.router, _online_evaluation.router, _dag_approvals.router,
    _approvals.router, _pr_diff.router, _chat.router,
    _settings.router, _generation.router, _queries.router, _activity.router, _tool_activity.router, _controls.router,
    _resource_locks.router, _channels.router,
    _channel_triggers.router, _schedule.router, _playground.router, _execution.router, _crud.router,
)
