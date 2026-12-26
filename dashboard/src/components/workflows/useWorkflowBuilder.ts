import { collectWorkflowSkills } from './workflowSkillSelection';
import { useWorkflowResources } from './useWorkflowResources';
import { removeSharedWorkspaceRole } from './sharedWorkspaceDefinition';
import { useState, useEffect, useLayoutEffect, useRef } from 'react';
import { Form, message } from 'antd';

import { createWorkflow, updateWorkflow, generateWorkflowDefinition, convertWorkflowFormat, createSkill } from '../../services/api';

import { useAuth } from '../../context/AuthContext';
import { useRequestGeneration } from '../../hooks/useRequestGeneration';

import type { WorkflowStep, AttachedSkill, CreateWorkflowModalProps, SharedRepositoryWorkspace } from './workflowBuilderTypes';

function clearUnavailableSummary(step: WorkflowStep): WorkflowStep {
  const policy = step.params?.dag_approval;
  if (!policy?.summary_step || step.depends_on.includes(policy.summary_step)) return step;
  return { ...step, params: { ...step.params, dag_approval: { ...policy, summary_step: undefined } } };
}

function readBuilderSteps(data: Record<string, any>): WorkflowStep[] {
  return (data.steps || []).map((step: WorkflowStep & {
    id?: string; prompt?: string; instructions?: string; action?: string;
    agent?: string; params?: { agentId?: string };
  }, index: number) => {
    const key = step.key || step.id || step.name?.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || `step_${index + 1}`;
    return { ...step, key,
      agent_id: step.agent_id || step.params?.agentId || step.agent || 'default-agent',
      prompt_template: step.prompt_template || step.instructions || step.prompt || step.action || '',
      depends_on: Array.from(new Set([...(step.depends_on || []),
        ...(data.flow || []).filter((edge: { from: string; to: string }) => edge.to === key && edge.from).map((edge: { from: string }) => edge.from)])),
    };
  });
}

export function useWorkflowBuilder({ open, onClose, onSuccess, defaultChannelProvider = '', defaultChannelId = '', departmentId, workflow }: CreateWorkflowModalProps) {
  const { departments, activeDepartmentId } = useAuth();
  const effectiveDepartmentId = workflow ? workflow.department_id : departmentId || activeDepartmentId || departments[0]?.id;
  const baseDefinition = useRef<Record<string, any>>({});
  const { begin: beginConversion, invalidate: invalidateConversion } = useRequestGeneration();
  const { begin: beginSave, invalidate: invalidateSave } = useRequestGeneration();
  const { begin: beginSkill, invalidate: invalidateSkill } = useRequestGeneration();
  const draftId = useRef(`wf_${Math.random().toString(36).substring(2, 10)}`);
  const [formatting, setFormatting] = useState(false);
  const [definitionError, setDefinitionError] = useState(false);
  const [sharedWorkspace, setSharedWorkspace] = useState<SharedRepositoryWorkspace | null>(null);
  const [sharedValidation, setSharedValidation] = useState<string | null>(null);
  const [changeSummary, setChangeSummary] = useState('');

  const [activeTab, setActiveTab] = useState<string>('');
  const [generating, setGenerating] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);

  const [promptText, setPromptText] = useState<string>('');
  const [workflowName, setWorkflowName] = useState('');
  const [description, setDescription] = useState('');
  const [cronExpression, setCronExpression] = useState<string>('');
  const [webhookEnabled, setWebhookEnabled] = useState(false);
  const [targetRepo, setTargetRepo] = useState<string>('');

  const [channelProvider, setChannelProvider] = useState<string>(defaultChannelProvider);
  const [channelId, setChannelId] = useState<string>(defaultChannelId);
  const [triggerEnabled, setTriggerEnabled] = useState(false);
  const [notifyMode, setNotifyMode] = useState<string>('COMPLETION_ONLY');
  const [allowedMcps, setAllowedMcps] = useState<string[]>([]);
  const [workflowSkills, setWorkflowSkills] = useState<AttachedSkill[]>([]);
  const resources = useWorkflowResources({ open, editing: Boolean(workflow), channelProvider, channelId, setChannelId, setTargetRepo, departmentId: effectiveDepartmentId, workflowId: workflow?.id });
  const { agentOptions, getChannelLabel, installedMcps, telegramChannels, slackChannels, githubRepos, catalogSkills, setCatalogSkills, resourcesLoading, connectorError, skillsError, repositoryError, reloadResources } = resources;
  const [createSkillModalOpen, setCreateSkillModalOpen] = useState<boolean>(false);
  const [newSkillForm] = Form.useForm();
  const [creatingSkill, setCreatingSkill] = useState<boolean>(false);

  const [steps, setSteps] = useState<WorkflowStep[]>([]);

  const [yamlContent, setYamlContent] = useState<string>('');
  const [yamlDirty, setYamlDirty] = useState<boolean>(false);

  const syncToYaml = async (
    curName = workflowName,
    curDesc = description,
    curSteps = steps,
    curCron = cronExpression,
    curWebhook = webhookEnabled,
    curProv = channelProvider,
    curChan = channelId,
    curTrig = triggerEnabled,
    curNotif = notifyMode,
    curMcps = allowedMcps,
    curSkills = workflowSkills
  ) => {
    const metadata: Record<string, any> = { ...(baseDefinition.current.metadata || {}) };
    if (curProv && curChan) {
      metadata.channel_binding = {
        ...(metadata.channel_binding || {}),
        provider: curProv,
        connector_id: curProv,
        channel_id: curChan,
        channel_name: getChannelLabel(curProv, curChan),
        trigger_enabled: curTrig,
        notify_mode: curNotif,
        message_template: metadata.channel_binding?.message_template || `🚀 Workflow ${curName} finished step execution with status: {{status}}`,
      };
    }

    if (!curProv || !curChan) delete metadata.channel_binding;
    const payload = {
      ...baseDefinition.current,
      id: workflow?.id || draftId.current,
      name: curName,
      description: curDesc,
      department_id: effectiveDepartmentId || null,
      mcp_servers: Array.from(new Set([...curMcps,
        ...curSteps.map(step => step.params?.workspace?.connector_id).filter((id): id is string => Boolean(id))])),
      skills: curSkills,
      steps: curSteps.map(({ skills: _legacySkills, ...step }) => step),
      ...(baseDefinition.current.flow ? { flow: baseDefinition.current.flow.filter((edge: { from: string; to: string }) =>
        curSteps.some(step => step.key === edge.to && (!edge.from || step.depends_on.includes(edge.from)))) } : {}),
      cron_expression: curCron || null,
      webhook_enabled: curWebhook,
      metadata,
    };

    const isCurrent = beginConversion();
    setGenerating(false);
    setFormatting(true);
    try {
      const res = await convertWorkflowFormat({ json_content: JSON.stringify(payload, null, 2) });
      if (isCurrent()) {
        setYamlContent(res.data.yaml_content);
        setYamlDirty(false);
        setDefinitionError(false);
        setSharedValidation(null);
      }
    } catch (err: any) {
      if (isCurrent()) {
        setDefinitionError(true);
        const detail = err?.response?.data?.detail;
        if (baseDefinition.current.shared_workspace) {
          setSharedValidation(typeof detail === 'string' ? detail : null);
        } else {
          message.error('Could not update YAML. Check step dependencies before saving.');
        }
      }
    } finally { if (isCurrent()) setFormatting(false); }
  };

  useLayoutEffect(() => {
    invalidateConversion(); invalidateSave(); invalidateSkill();
    setFormatting(false); setGenerating(false); setSaving(false); setCreatingSkill(false);
    if (!open) return;
    if (!workflow) {
      if (!yamlDirty) syncToYaml();
      return () => { invalidateConversion(); invalidateSave(); invalidateSkill(); };
    }
    const isCurrent = beginConversion();
    try {
      const data = JSON.parse(workflow.definition_json);
      baseDefinition.current = data;
      setSharedWorkspace(data.shared_workspace || null);
      setSharedValidation(null);
      setWorkflowName(workflow.name);
      setDescription(workflow.description || '');
      setCronExpression(workflow.cron_expression || '');
      setWebhookEnabled(workflow.webhook_enabled);
      setSteps(readBuilderSteps(data));
      setAllowedMcps(data.mcp_servers || []);
      setWorkflowSkills(collectWorkflowSkills(data));
      const binding = data.metadata?.channel_binding;
      setChannelProvider(binding?.provider || ''); setChannelId(binding?.channel_id || '');
      setTriggerEnabled(binding?.trigger_enabled ?? false); setNotifyMode(binding?.notify_mode || 'NONE');
      setChangeSummary(''); setYamlDirty(false); setDefinitionError(false); setActiveTab('');
      setFormatting(true);
      convertWorkflowFormat({ json_content: workflow.definition_json }).then(response => {
        if (isCurrent()) setYamlContent(response.data.yaml_content);
      }).catch(() => { if (isCurrent()) { setDefinitionError(true); message.error('Unable to load workflow definition'); } })
        .finally(() => { if (isCurrent()) setFormatting(false); });
    } catch { message.error('Invalid saved workflow definition'); }
    return () => { invalidateConversion(); invalidateSave(); invalidateSkill(); };
  }, [open, workflow?.id, effectiveDepartmentId]);

  useEffect(() => {
    if (open && !workflow && !resourcesLoading && !yamlDirty) syncToYaml();
  }, [resourcesLoading]);

  const resourcesUnavailable = resourcesLoading ||
    Boolean(connectorError && (allowedMcps.length || channelId || steps.some(step => step.mcp_servers?.length))) ||
    Boolean(skillsError && (workflowSkills.length || steps.some(step => step.skills?.length)));

  const handleYamlChange = (value: string) => {
    invalidateConversion(); setGenerating(false);
    setFormatting(false); setYamlContent(value); setYamlDirty(true);
  };

  const handleGenerateTemplate = async (tmplType?: string) => {
    if (resourcesUnavailable) { message.error('Required workflow resources are unavailable. Retry loading them first.'); return; }
    const isCurrent = beginConversion();
    setFormatting(false);
    setGenerating(true);
    try {
      const res = await generateWorkflowDefinition({
        prompt: promptText || undefined,
        template_type: tmplType,
        channel_provider: channelProvider,
        channel_id: channelId,
        allowed_mcps: allowedMcps,
        skills: workflowSkills,
        target_repo: targetRepo,
      });

      if (!isCurrent()) return;
      const data = res.data;
      setWorkflowName(data.name);
      setDescription(data.description);
      setYamlContent(data.definition_yaml);

      // Parse generated steps from definition_json
      try {
        const parsed = JSON.parse(data.definition_json);
        baseDefinition.current = parsed;
        setSharedWorkspace(parsed.shared_workspace || null);
        setSharedValidation(null);
        if (parsed.steps) {
          setSteps(parsed.steps);
        }
        if (parsed.mcp_servers) {
          setAllowedMcps(parsed.mcp_servers);
        }
        setWorkflowSkills(collectWorkflowSkills(parsed));
        if (parsed.cron_expression) {
          setCronExpression(parsed.cron_expression);
        }
        if (parsed.metadata?.channel_binding) {
          setChannelProvider(parsed.metadata.channel_binding.provider);
          setChannelId(parsed.metadata.channel_binding.channel_id);
          setTriggerEnabled(parsed.metadata.channel_binding.trigger_enabled);
          setNotifyMode(parsed.metadata.channel_binding.notify_mode);
        }
      } catch (e) {
        // ignore json parse error
      }

      message.success(`Generated workflow playbook: "${data.name}" (${data.steps_count} steps)`);
      setActiveTab('');
    } catch (err) {
      if (isCurrent()) message.error('Failed to generate workflow');
    } finally {
      if (isCurrent()) setGenerating(false);
    }
  };

  const handleAddStep = () => {
    let stepNumber = steps.length + 1;
    while (steps.some(step => step.key === `step_${stepNumber}`)) stepNumber += 1;
    const newKey = `step_${stepNumber}`;
    const prevKey = steps.length > 0 ? steps[steps.length - 1].key : '';
    const newStep: WorkflowStep = {
      key: newKey,
      name: `Step ${steps.length + 1}`,
      agent_id: workflow ? `wf-agent-${workflow.id}` : '__workflow_runner__',
      prompt_template: '',
      depends_on: prevKey ? [prevKey] : [],
      timeout_seconds: 300,
      mcp_servers: [],
      skills: [],
    };
    const updated = [...steps, newStep];
    setSteps(updated);
    syncToYaml(workflowName, description, updated);
  };

  const handleUpdateStep = (index: number, patch: Partial<WorkflowStep>) => {
    const updated = [...steps];
    updated[index] = clearUnavailableSummary({ ...updated[index], ...patch });
    setSteps(updated);
    syncToYaml(workflowName, description, updated);
  };

  const handleSharedWorkspaceChange = (value: SharedRepositoryWorkspace | null) => {
    setSharedWorkspace(value);
    setSharedValidation(null);
    if (value) {
      baseDefinition.current.shared_workspace = value;
      syncToYaml();
      return;
    }
    delete baseDefinition.current.shared_workspace;
    const updated = steps.map(removeSharedWorkspaceRole);
    setSteps(updated);
    syncToYaml(workflowName, description, updated);
  };

  const handleDeleteStepByKey = (stepKey: string) => {
    const deletedStep = steps.find((s) => s.key === stepKey);
    const parentKeys = deletedStep?.depends_on || [];
    const updated = steps
      .filter((s) => s.key !== stepKey)
      .map((s) => {
        if (!s.depends_on?.includes(stepKey)) return s;
        const nextDeps = Array.from(
          new Set([
            ...s.depends_on.filter((d) => d !== stepKey),
            ...parentKeys.filter((p) => p !== s.key),
          ])
        );
        return clearUnavailableSummary({ ...s, depends_on: nextDeps });
      });
    setSteps(updated);
    syncToYaml(workflowName, description, updated);
    message.info(`Removed step "${deletedStep?.name || stepKey}"`);
  };

  const handleDeleteStep = (index: number) => {
    const target = steps[index];
    if (target) {
      handleDeleteStepByKey(target.key);
    }
  };

  // Skill management
  const handleAttachExistingSkill = (skillId: string) => {
    const found = catalogSkills.find((s) => s.id === skillId);
    if (!found) return;
    if (workflowSkills.some((s) => s.id === (found.path || skillId))) {
      message.info('Skill already attached to this workflow');
      return;
    }
    const newSkill: AttachedSkill = {
      id: found.path || found.id,
      name: found.name,
      source: found.source || (found.path ? 'local' : 'builtin'),
      location: found.path || found.location,
      description: found.description,
      content: found.content || found.content_preview,
    };
    const updated = [...workflowSkills, newSkill];
    setWorkflowSkills(updated);
    syncToYaml(workflowName, description, steps, cronExpression, webhookEnabled, channelProvider, channelId, triggerEnabled, notifyMode, allowedMcps, updated);
    message.success(`Attached skill "${found.name}" to workflow playbook`);
  };

  const handleRemoveSkill = (skillId: string) => {
    const updated = workflowSkills.filter((s) => s.id !== skillId);
    setWorkflowSkills(updated);
    syncToYaml(workflowName, description, steps, cronExpression, webhookEnabled, channelProvider, channelId, triggerEnabled, notifyMode, allowedMcps, updated);
  };

  const handleCreateNewSkill = async (values: any) => {
    const isCurrent = beginConversion(), skillCurrent = beginSkill();
    setFormatting(false); setGenerating(false);
    setCreatingSkill(true);
    try {
      const skillId = values.name.toLowerCase().replace(/[^a-z0-9]/g, '-');
      const newSkill: AttachedSkill = {
        id: skillId,
        name: values.name,
        source: values.source || 'custom',
        location: values.location || undefined,
        description: values.description || '',
        content: values.content || `# Skill: ${values.name}\n\n${values.description || ''}`,
      };

      if (values.save_to_library) {
        await createSkill({
          name: values.name,
          description: values.description,
          content: values.content || `# ${values.name}`,
        }).catch(() => {});
      }

      if (!isCurrent()) return;
      setCreatingSkill(false);
      const updated = [...workflowSkills, newSkill];
      setWorkflowSkills(updated);
      syncToYaml(workflowName, description, steps, cronExpression, webhookEnabled, channelProvider, channelId, triggerEnabled, notifyMode, allowedMcps, updated);
      message.success(`Skill "${values.name}" created and added to workflow!`);
      setCreateSkillModalOpen(false);
      newSkillForm.resetFields();
    } catch (err) {
      if (isCurrent()) message.error('Failed to create skill');
    } finally {
      if (skillCurrent()) setCreatingSkill(false);
    }
  };

  // Copy YAML
  const handleCopyYaml = () => {
    navigator.clipboard.writeText(yamlContent);
    setCopied(true);
    message.success('YAML playbook copied to clipboard!');
    setTimeout(() => setCopied(false), 2000);
  };

  // Download YAML
  const handleDownloadYaml = () => {
    const blob = new Blob([yamlContent], { type: 'text/yaml' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${workflowName.toLowerCase().replace(/[^a-z0-9]/g, '_')}.yaml`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    message.success('Downloaded workflow.yaml');
  };

  // Sync edited YAML back to visual state
  const handleSyncYamlToVisual = async () => {
    const isCurrent = beginConversion();
    setGenerating(false);
    setFormatting(true);
    try {
      const res = await convertWorkflowFormat({ yaml_content: yamlContent });
      if (!isCurrent()) return;
      const parsed = JSON.parse(res.data.json_content);
      baseDefinition.current = parsed;
      setSharedWorkspace(parsed.shared_workspace || null);
      setSharedValidation(null);
      setWorkflowName(parsed.name || '');
      setDescription(parsed.description || '');
      setSteps(readBuilderSteps(parsed));
      setAllowedMcps(parsed.mcp_servers || []);
      setWorkflowSkills(collectWorkflowSkills(parsed));
      setCronExpression(parsed.cron_expression || '');
      setWebhookEnabled(parsed.webhook_enabled ?? false);
      if (parsed.metadata?.channel_binding) {
        setChannelProvider(parsed.metadata.channel_binding.provider);
        setChannelId(parsed.metadata.channel_binding.channel_id);
        setTriggerEnabled(parsed.metadata.channel_binding.trigger_enabled ?? false);
        setNotifyMode(parsed.metadata.channel_binding.notify_mode || 'NONE');
      } else {
        setChannelProvider(''); setChannelId(''); setTriggerEnabled(false); setNotifyMode('NONE');
      }
      setDefinitionError(false);
      setYamlDirty(false);
      message.success('YAML changes applied.');
    } catch (err: any) {
      if (isCurrent()) message.error(err?.response?.data?.detail || 'Invalid YAML format');
    } finally {
      if (isCurrent()) setFormatting(false);
    }
  };

  // Submit & Save
  const handleSaveWorkflow = async () => {
    if (resourcesUnavailable) { message.error('Required workflow resources are unavailable. Retry loading them first.'); return; }
    const isCurrent = beginSave();
    setSaving(true);
    try {
      const converted = await convertWorkflowFormat({ yaml_content: yamlContent });
      if (!isCurrent()) return;
      const data = JSON.parse(converted.data.json_content);
      const payload = {
        name: data.name || workflowName,
        description: data.description !== undefined ? data.description : description,
        department_id: data.department_id !== undefined ? data.department_id : effectiveDepartmentId,
        definition_json: converted.data.json_content,
        cron_expression: data.cron_expression || '',
        webhook_enabled: data.webhook_enabled ?? webhookEnabled,
      };
      const res = workflow
        ? await updateWorkflow(workflow.id, { ...payload, expected_revision: workflow.revision || 1,
            change_summary: changeSummary || undefined })
        : await createWorkflow({ ...payload, initially_active: false });
      if (!isCurrent()) return;
      message.success(workflow ? `Workflow saved as revision ${res.data.revision}` : `Workflow "${workflowName}" saved as inactive.`);
      onSuccess(res.data);
      onClose();
    } catch (err: any) {
      if (isCurrent()) message.error(err?.response?.data?.detail || 'Failed to create workflow');
    } finally {
      if (isCurrent()) setSaving(false);
    }
  };

  return {
    workspaceCatalog: resources.workspaceCatalog, workspaceCatalogError: resources.workspaceCatalogError,
    sharedWorkspace, sharedValidation, handleSharedWorkspaceChange,
    executionBackend: baseDefinition.current.settings?.execution_backend,
    workflow, formatting, definitionError, changeSummary, setChangeSummary, handleDeleteStepByKey,
    resourcesLoading, connectorError, skillsError, repositoryError, reloadResources, resourcesUnavailable,
    open, onClose, onSuccess, defaultChannelProvider, defaultChannelId,
    departmentId, departments, activeDepartmentId, effectiveDepartmentId, activeTab,
    setActiveTab, generating, setGenerating, saving, setSaving,
    copied, setCopied, promptText, setPromptText, workflowName,
    setWorkflowName, description, setDescription, cronExpression, setCronExpression,
    webhookEnabled, setWebhookEnabled, targetRepo, setTargetRepo, channelProvider,
    setChannelProvider, channelId, setChannelId, triggerEnabled, setTriggerEnabled,
    notifyMode, setNotifyMode, agentOptions, getChannelLabel, telegramChannels, slackChannels,
    githubRepos, installedMcps,
    allowedMcps, setAllowedMcps, workflowSkills, setWorkflowSkills, catalogSkills,
    setCatalogSkills, createSkillModalOpen, setCreateSkillModalOpen, newSkillForm, creatingSkill,
    setCreatingSkill, steps, setSteps, yamlContent, setYamlContent,
    yamlDirty, setYamlDirty, syncToYaml, handleGenerateTemplate, handleAddStep,
    handleUpdateStep, handleDeleteStep, handleAttachExistingSkill, handleRemoveSkill, handleCreateNewSkill,
    handleCopyYaml, handleDownloadYaml, handleSyncYamlToVisual, handleSaveWorkflow, handleYamlChange,
  };
}
