import { useConnectorResourceText } from '../i18n/connectorResources';
import { Modal, Form, message, Drawer } from 'antd';
import { installMCPConnector, updateMCPConnector, deleteMCPConnector, testMCPConnector, getMCPTools, getMCPPermissions, grantMCPPermission, revokeMCPPermission, discoverMCPResources, testChannelMessage } from '../services/api';
import { MCPCatalogItem, MCPConnector } from '../types/mcp';
import { Agent } from '../types/agent';
import type { useMcpState } from './useMcpState';

export const useMcpConnectorActions = (state: Pick<
  ReturnType<typeof useMcpState>,
  | 'resourceErrors'
  | 'catalog'
  | 'agents'
  | 'permissions'
  | 'setPermissions'
  | 'setModalVisible'
  | 'selectedCatalogItem'
  | 'setSelectedCatalogItem'
  | 'editingConnector'
  | 'setEditingConnector'
  | 'setSubmitting'
  | 'form'
  | 'discoveredResources'
  | 'setDiscoveredResources'
  | 'selectedResources'
  | 'setSelectedResources'
  | 'customResourceInput'
  | 'setCustomResourceInput'
  | 'setFetchingResources'
  | 'setResourceDiscoveryError'
  | 'setCustomModalVisible'
  | 'customForm'
  | 'setToolsDrawerVisible'
  | 'setDrawerConnector'
  | 'setConnectorTools'
  | 'setLoadingTools'
  | 'setPermModalVisible'
  | 'permConnector'
  | 'setPermConnector'
  | 'setUpdatingPerms'
  | 'setTestingMap'
  | 'setTestingChannelMap'
  | 'loadData'
>) => {
  const resourceText = useConnectorResourceText();
  const {
    resourceErrors,
    catalog,
    agents,
    permissions,
    setPermissions,
    setModalVisible,
    selectedCatalogItem,
    setSelectedCatalogItem,
    editingConnector,
    setEditingConnector,
    setSubmitting,
    form,
    discoveredResources,
    setDiscoveredResources,
    selectedResources,
    setSelectedResources,
    customResourceInput,
    setCustomResourceInput,
    setFetchingResources,
    setResourceDiscoveryError,
    setCustomModalVisible,
    customForm,
    setToolsDrawerVisible,
    setDrawerConnector,
    setConnectorTools,
    setLoadingTools,
    setPermModalVisible,
    permConnector,
    setPermConnector,
    setUpdatingPerms,
    setTestingMap,
    setTestingChannelMap,
    loadData,
  } = state;
  const handleFetchResources = async (
    provider: string,
    token?: string,
    currentSelected?: string[],
    isManual: boolean = false
  ) => {
    setFetchingResources(true);
    setResourceDiscoveryError(null);

    const isGitProvider = provider === 'github' || provider === 'git' || provider === 'gitlab';
    const trimmedToken = (token || '').trim();

    if (isGitProvider && isManual && !trimmedToken) {
      const providerLabel = provider === 'gitlab' ? 'GitLab' : 'GitHub';
      const errMsg = `Please enter a valid ${providerLabel} Personal Access Token before fetching repositories.`;
      setResourceDiscoveryError(errMsg);
      message.error(errMsg);
      setFetchingResources(false);
      return;
    }

    try {
      const allFormValues = form.getFieldsValue();
      const res = await discoverMCPResources(provider, trimmedToken || undefined, allFormValues, editingConnector?.id);

      if (res.data?.requires_token && isManual) {
        const errMsg = res.data.message || 'Please enter a valid Personal Access Token to view accessible repositories.';
        setResourceDiscoveryError(errMsg);
        message.error(errMsg);
        setFetchingResources(false);
        return;
      }

      if (isGitProvider) {
        const repos = res.data?.repositories || [];
        const mergedRepos = [...repos];
        if (currentSelected && !isManual) {
          currentSelected.forEach((rName) => {
            if (!mergedRepos.some((r: any) => (r.name || r.full_name) === rName)) {
              mergedRepos.push({ name: rName, full_name: rName, description: 'Configured repository', is_local: false });
            }
          });
        }
        setDiscoveredResources(mergedRepos);
        if (isManual) {
          const validRepoNames = new Set(repos.flatMap((r: any) => [r.full_name, r.name].filter(Boolean)));
          const filteredSelected = (currentSelected || []).filter((rName) => validRepoNames.has(rName));
          setSelectedResources(filteredSelected.length > 0 ? filteredSelected : repos.map((r: any) => r.full_name || r.name));
        } else if (selectedResources.length === 0 && (!currentSelected || currentSelected.length === 0) && mergedRepos.length > 0) {
          const mainRepo = mergedRepos.find((r: any) => (r.name || r.full_name) === 'ai-agents-platform') || mergedRepos[0];
          setSelectedResources([mainRepo.full_name || mainRepo.name]);
        }
        if (isManual) {
          message.success(`Discovered ${repos.length} accessible ${provider === 'gitlab' ? 'GitLab' : 'GitHub'} repositories!`);
        }
      } else if (provider === 'slack') {
        const channels = res.data?.channels || [];
        setDiscoveredResources(channels);
        if (isManual) message.success(`Found ${channels.length} configured Slack channel IDs`);
      } else if (provider === 'telegram') {
        const chats = res.data?.chats || [];
        setDiscoveredResources(chats);
        // Discovery suggests IDs; only an explicit selection/save grants a destination.
        if (isManual) {
          if (chats.length) message.success(`Discovered ${chats.length} Telegram chat IDs. Select and save the intended target.`);
          else message.info('No recent bot chats were found. Enter a real numeric ID or public @channel username. Webhook bots cannot use getUpdates.');
        }
      }
    } catch (err: any) {
      console.error('Resource discovery failed');
      setDiscoveredResources([]);
      const detail = err.response?.data?.detail || err.message || `Failed to discover ${provider} resources`;
      if (isManual) {
        setResourceDiscoveryError(detail);
        message.error(detail);
      } else {
        message.warning('Resource discovery is unavailable. No default destination was selected.');
      }
    } finally {
      setFetchingResources(false);
    }
  };

  const handleFetchTokenRepositories = async () => {
    const provider = (selectedCatalogItem?.provider || editingConnector?.provider || 'github').toLowerCase();
    if (provider === 'github' && form.getFieldValue('github_auth_mode') === 'app') return;
    const token = form.getFieldValue('token') || form.getFieldValue('personal_access_token') || form.getFieldValue('api_key');
    await handleFetchResources(provider, token, selectedResources, true);
  };

  // Open Connect / Configure Modal
  const handleOpenConnect = async (catItem: MCPCatalogItem, existingConn?: MCPConnector) => {
    setSelectedCatalogItem(catItem);
    setEditingConnector(existingConn || null);
    form.resetFields();
    setCustomResourceInput('');
    setResourceDiscoveryError(null);

    const provider = catItem.provider.toLowerCase();
    let initialSelected: string[] = [];

    // Pre-populate existing config or catalog defaults
    if (existingConn) {
      form.setFieldsValue({
        name: existingConn.name,
        ...(provider === 'github' ? { github_auth_mode: 'pat' } : {}),
        ...existingConn.configuration,
      });

      if (provider === 'github' || provider === 'git' || provider === 'gitlab') {
        initialSelected = existingConn.configuration?.allowed_repos || ['ai-agents-platform'];
      } else if (provider === 'telegram') {
        if (Array.isArray(existingConn.configuration?.allowed_channels) && existingConn.configuration.allowed_channels.length > 0) {
          initialSelected = existingConn.configuration.allowed_channels;
        } else if (typeof existingConn.configuration?.chat_id === 'string' && existingConn.configuration.chat_id.trim()) {
          initialSelected = [existingConn.configuration.chat_id.trim()];
        } else {
          initialSelected = [];
        }
      } else if (provider === 'slack') {
        if (Array.isArray(existingConn.configuration?.allowed_channels) && existingConn.configuration.allowed_channels.length > 0) {
          initialSelected = existingConn.configuration.allowed_channels;
        } else if (typeof existingConn.configuration?.default_channel === 'string' && existingConn.configuration.default_channel.trim()) {
          initialSelected = [existingConn.configuration.default_channel.trim()];
        } else {
          initialSelected = [];
        }
      }
    } else {
      const defaults: Record<string, any> = { name: catItem.name, ...(provider === 'github' ? { github_auth_mode: 'pat' } : {}) };
      Object.entries(catItem.config_schema).forEach(([key, field]) => {
        if (field.default !== undefined) {
          defaults[key] = field.default;
        }
      });
      form.setFieldsValue(defaults);
      if (provider === 'github' || provider === 'git' || provider === 'gitlab') {
        initialSelected = provider === 'github' ? [] : ['ai-agents-platform'];
      } else if (provider === 'telegram') {
        initialSelected = [];
      } else if (provider === 'slack') {
        initialSelected = [];
      }
    }

    setSelectedResources(initialSelected);
    setModalVisible(true);

    // Fetch available resources for selection
    if (['github', 'git', 'gitlab', 'slack', 'telegram'].includes(provider)) {
      const existingToken = existingConn?.configuration?.token || existingConn?.configuration?.personal_access_token || existingConn?.configuration?.bot_token;
      if (existingToken && !(provider === 'github' && existingConn?.configuration?.github_auth_mode === 'app')) {
        await handleFetchResources(provider, existingToken, initialSelected, false);
      }
    }
  };

  // Add custom typed resource (repo or channel)
  const handleAddCustomResource = () => {
    if (!customResourceInput.trim()) return;
    const val = customResourceInput.trim();
    if (!selectedResources.includes(val)) {
      setSelectedResources((prev) => [...prev, val]);
      setDiscoveredResources((prev) => [
        ...prev,
        { name: val, full_name: val, id: val, description: 'Custom added' },
      ]);
    }
    setCustomResourceInput('');
  };

  // Submit Connect Form
  const handleSaveConnector = async () => {
    if (resourceErrors.catalog || resourceErrors.connectors) { message.error('Required MCP data is unavailable. Refresh and retry.'); return; }
    try {
      const values = await form.validateFields();
      setSubmitting(true);

      const name = values.name;
      const provider = (selectedCatalogItem?.provider || editingConnector?.provider || '').toLowerCase();
      const config: Record<string, any> = provider === 'github' ? { ...editingConnector?.configuration } : {};
      Object.keys(values).forEach((k) => {
        if (k !== 'name') {
          config[k] = values[k];
        }
      });

      if (provider === 'github' && config.github_auth_mode === 'app' &&
          (!selectedResources.length || selectedResources.some(repo =>
            !/^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}$/.test(repo) || /\/\.{1,2}$/.test(repo)))) {
        message.error(resourceText.githubAppRepositories);
        return;
      }
      const validTarget = (value: string) => provider === 'telegram'
        ? /^(-?[1-9][0-9]{0,19}|@[A-Za-z][A-Za-z0-9_]{4,31})$/.test(value)
        : /^[CG][A-Z0-9]{7,30}$/.test(value);
      if (['telegram', 'slack'].includes(provider) && selectedResources.some(value => !validTarget(value))) {
        message.error(resourceText.invalidTarget);
        return;
      }


      // Attach selected repos or channels
      if (provider === 'github' || provider === 'git' || provider === 'gitlab') {
        config.allowed_repos = selectedResources;
      } else if (provider === 'slack' || provider === 'telegram') {
        config.allowed_channels = selectedResources;
        const previousLabels = editingConnector?.configuration?.channel_labels || {};
        config.channel_labels = Object.fromEntries(selectedResources.map(id => {
          const observed = discoveredResources.find((item: { id?: string; name?: string }) => item.id === id);
          return [id, observed?.name || previousLabels[id] || id];
        }));
        if (provider === 'telegram') {
          config.chat_id = selectedResources[0] || '';
        }
        if (provider === 'slack') {
          config.default_channel = selectedResources[0] || '';
        }
      }

      if (editingConnector) {
        await updateMCPConnector(editingConnector.id, {
          name,
          configuration: config,
          status: 'CONNECTED',
        });
        message.success(`Updated ${name} integration`);
      } else if (selectedCatalogItem) {
        await installMCPConnector({
          name,
          provider: selectedCatalogItem.provider,
          configuration: config,
          capabilities: selectedCatalogItem.default_tools.map((t) => t.name),
        });
        message.success(`Installed and connected ${name}`);
      }

      setModalVisible(false);
      loadData();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || 'Failed to save connector');
    } finally {
      setSubmitting(false);
    }
  };

  // Submit Custom MCP Form
  const handleSaveCustom = async () => {
    if (resourceErrors.connectors) { message.error('Required MCP data is unavailable. Refresh and retry.'); return; }
    try {
      const values = await customForm.validateFields();
      setSubmitting(true);

      await installMCPConnector({
        name: values.name,
        provider: 'custom',
        configuration: {
          command: values.command,
          args: values.args ? values.args.split(' ') : [],
          env: values.env ? JSON.parse(values.env) : {},
        },
        custom_command: values.command,
      });

      message.success(`Custom MCP server "${values.name}" registered`);
      setCustomModalVisible(false);
      customForm.resetFields();
      loadData();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || 'Failed to create custom MCP');
    } finally {
      setSubmitting(false);
    }
  };

  // Test Connection (Ping)
  const handleTestConnection = async (connector: MCPConnector) => {
    setTestingMap((prev) => ({ ...prev, [connector.id]: true }));
    try {
      const res = await testMCPConnector(connector.id);
      message.success(res.data?.message || `Tested connection for ${connector.name}`);
      loadData();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || `Connection test failed for ${connector.name}`);
    } finally {
      setTestingMap((prev) => ({ ...prev, [connector.id]: false }));
    }
  };

  // Test Channel Message
  const handleTestChannelMessage = async (provider: string, channelId: string, connectorId?: string) => {
    const key = `${connectorId || provider}:${channelId}`;
    setTestingChannelMap((prev) => ({ ...prev, [key]: true }));
    try {
      await testChannelMessage({
        provider,
        connector_id: connectorId,
        channel_id: channelId,
        message: `🔔 Test notification from ConduitCross to ${channelId}`,
      });
      message.success(`Sent test message to ${channelId} (${provider})`);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || `Failed to send test message to ${channelId}`);
    } finally {
      setTestingChannelMap((prev) => ({ ...prev, [key]: false }));
    }
  };

  // Uninstall
  const handleUninstall = async (connectorId: string) => {
    try {
      await deleteMCPConnector(connectorId);
      message.success('Connector uninstalled successfully');
      loadData();
    } catch (err: any) {
      message.error('Failed to uninstall connector');
    }
  };

  // View Tools Drawer
  const handleOpenToolsDrawer = async (connector: MCPConnector) => {
    setDrawerConnector(connector);
    setToolsDrawerVisible(true);
    setLoadingTools(true);
    try {
      const res = await getMCPTools(connector.id);
      setConnectorTools(res.data?.tools || []);
    } catch (err: any) {
      message.error('Failed to load connector tools');
    } finally {
      setLoadingTools(false);
    }
  };

  // Open Permissions Modal
  const handleOpenPermissions = (connector: MCPConnector) => {
    setPermConnector(connector);
    setPermModalVisible(true);
  };

  // Toggle Agent Permission
  const handleToggleAgentPerm = async (agentId: string, isAllowed: boolean) => {
    if (resourceErrors.permissions || resourceErrors.agents || resourceErrors.connectors) { message.error('Required MCP data is unavailable. Refresh and retry.'); return; }
    if (!permConnector) return;
    setUpdatingPerms(true);
    try {
      if (isAllowed) {
        await revokeMCPPermission({
          agent_id: agentId,
          connector_id: permConnector.id,
        });
        message.info(`Access revoked for agent`);
      } else {
        await grantMCPPermission({
          agent_id: agentId,
          connector_id: permConnector.id,
        });
        message.success(`Access granted for agent`);
      }
      const res = await getMCPPermissions();
      setPermissions(res.data?.permissions || []);
    } catch (err) {
      message.error('Failed to update agent permission');
    } finally {
      setUpdatingPerms(false);
    }
  };

  // Workflow Channel Binding Handlers
  return {
    handleFetchResources,
    handleFetchTokenRepositories,
    handleOpenConnect,
    handleAddCustomResource,
    handleSaveConnector,
    handleSaveCustom,
    handleTestConnection,
    handleTestChannelMessage,
    handleUninstall,
    handleOpenToolsDrawer,
    handleOpenPermissions,
    handleToggleAgentPerm,
  };
};
