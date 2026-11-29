import { WorkflowCanvasGraph } from './WorkflowCanvasGraph';

import { useWorkflowBuilder } from './useWorkflowBuilder';

export function WorkflowDiagramPanel({ model }: { model: ReturnType<typeof useWorkflowBuilder> }) {
  const {
    workflowName, channelProvider, channelId, getChannelLabel, triggerEnabled, notifyMode,
    allowedMcps, workflowSkills, steps,
  } = model;
  return <WorkflowCanvasGraph
    workflowName={workflowName}
    steps={steps}
    channelBinding={{
      provider: channelProvider, channel_id: channelId,
      channel_name: getChannelLabel(channelProvider, channelId),
      trigger_enabled: triggerEnabled, notify_mode: notifyMode,
    }}
    skills={workflowSkills}
    allowedMcps={allowedMcps}
    height={460}
  />;
}
