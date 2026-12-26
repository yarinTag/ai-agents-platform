import type { AgentMiniChatDrawerProps } from './agentChatTypes';
import { useState, useEffect, useRef, useMemo } from 'react';
import { message } from 'antd';

import { Task } from '../../types/task';
import { ChatMessage, AgentSession, Conversation } from '../../types/chat';
import { useAuth } from '../../context/AuthContext';
import { getChatHistory, sendChatMessage, clearChatHistory, respondToApproval, getPendingApprovals, getTasks, getAgentSessions, createAgentSession, activateAgentSession } from '../../services/api';
import { ApprovalRequest } from '../../types/scheduler';


export function useAgentChat({ agent, tasks = [], visible, onClose, onTaskDispatched }: AgentMiniChatDrawerProps) {
  const { activeDepartmentId, token } = useAuth();
  const scope = useMemo(() => ({}), [agent?.id, visible, activeDepartmentId, token]);
  const currentScope = useRef(scope);
  currentScope.current = scope;
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [creatingSession, setCreatingSession] = useState<boolean>(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loaded, setLoaded] = useState<{ scope: object; conversation: Conversation; traceTaskId?: string } | null>(null);
  const [traceVersion, setTraceVersion] = useState(0);
  const [agentTasks, setAgentTasks] = useState<Task[]>([]);
  const [inputText, setInputText] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);
  const [sending, setSending] = useState<boolean>(false);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [approvalResponse, setApprovalResponse] = useState<string>('');
  const [activeTab, setActiveTab] = useState<'chat' | 'tasks'>('chat');
  const [copiedTaskId, setCopiedTaskId] = useState<string | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const [resourceErrors, setResourceErrors] = useState<Record<string, string | null>>({});
  const requestGeneration = useRef(0);
  const creating = useRef(false);
  const selectedSession = useRef(currentSessionId);
  selectedSession.current = currentSessionId;

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  const loadHistory = async (targetSessionId?: string | null, background = false) => {
    if (!agent || !visible || creating.current || currentScope.current !== scope) return;
    const sessionToLoad = targetSessionId !== undefined ? targetSessionId : selectedSession.current;
    if (sessionToLoad !== selectedSession.current) return;
    const requestId = ++requestGeneration.current;
    const agentId = agent.id;
    const current = () => requestId === requestGeneration.current && currentScope.current === scope
      && selectedSession.current === sessionToLoad;
    try {
      if (!background) setLoading(true);
      const responses = await Promise.allSettled([
        getChatHistory(agent.id, sessionToLoad),
        getPendingApprovals({ agent_id: agent.id }),
        getTasks({ agent_id: agent.id }),
        getAgentSessions(agent.id),
      ]);
      if (!current()) return;
      const labels = ['Conversation history', 'Approvals', 'Task history', 'Sessions'];
      setResourceErrors(Object.fromEntries(responses.map((result, index) => [
        labels[index], result.status === 'rejected' ? `${labels[index]} is unavailable. Retry this section.` : null,
      ])));
      const historyRes = responses[0].status === 'fulfilled' ? responses[0].value : null;
      const appRes = responses[1].status === 'fulfilled' ? responses[1].value : null;
      const tasksRes = responses[2].status === 'fulfilled' ? responses[2].value : null;
      const sessionsRes = responses[3].status === 'fulfilled' ? responses[3].value : null;

      const sessList: AgentSession[] = sessionsRes?.data?.sessions || [];
      const conversation = historyRes?.data?.conversation;
      const verified = conversation?.agent_id === agentId && (!sessionToLoad || conversation.id === sessionToLoad)
        ? conversation : null;
      const scopedSessions = sessList.filter(session => session.agent_id === agentId);
      setSessions(verified && !scopedSessions.some(session => session.id === verified.id)
        ? [verified, ...scopedSessions] : scopedSessions);
      const traceTaskId = verified?.task_id && historyRes?.data?.tasks?.some(task =>
        task.run_id === verified.task_id && task.agent_id === agentId) ? verified.task_id : undefined;
      setLoaded(verified ? { scope, conversation: verified, traceTaskId } : null);
      if (!sessionToLoad && verified) setCurrentSessionId(verified.id);

      const rawMessages = (historyRes?.data?.messages || [])
        .filter(msg => msg.conversation_id === verified?.id && msg.agent_id === agentId);
      const seenMsgIds = new Set<string>();
      const seenContentKeys = new Set<string>();
      const dedupedMessages = rawMessages.filter((m) => {
        if (!m.id || seenMsgIds.has(m.id)) return false;
        seenMsgIds.add(m.id);
        const contentKey = `${m.sender_type}_${m.task_id || ''}_${m.content}`;
        if (m.sender_type === 'USER' && seenContentKeys.has(contentKey)) return false;
        seenContentKeys.add(contentKey);
        return true;
      });
      setMessages(dedupedMessages);

      const pending = appRes?.data || [];
      setPendingApproval(pending.find(item => traceTaskId && item.task_id === traceTaskId) || null);

      const fetchedTasks: Task[] = tasksRes?.data || historyRes?.data?.tasks || [];
      setAgentTasks(fetchedTasks);
    } catch (err) {
      console.error('Failed to load chat history:', err);
    } finally {
      if (current()) setLoading(false);
    }
  };

  useEffect(() => {
    selectedSession.current = null;
    setCurrentSessionId(null);
    setSessions([]);
    setMessages([]);
    setAgentTasks([]);
    setPendingApproval(null);
    setApprovalResponse('');
    setLoaded(null);
    creating.current = false;
    setCreatingSession(false);
    setSending(false);
    setResourceErrors({});
    if (visible && agent) {
      loadHistory(null);
      const interval = setInterval(() => {
        loadHistory(undefined, true);
      }, 3500);
      return () => { clearInterval(interval); requestGeneration.current += 1; };
    }
  }, [scope]);

  useEffect(() => {
    if (activeTab === 'chat') {
      scrollToBottom();
    }
  }, [messages, pendingApproval, activeTab]);

  const allAgentTasks = useMemo(() => {
    const map = new Map<string, Task>();
    tasks.filter((t) => String(t.agent_id) === String(agent?.id)).forEach((t) => {
      const tid = t.run_id || t.id;
      if (tid) map.set(tid, t);
    });
    agentTasks.forEach((t) => {
      const tid = t.run_id || t.id;
      if (tid) map.set(tid, t);
    });
    return Array.from(map.values()).sort((a, b) => {
      const da = new Date(a.created_at || 0).getTime();
      const db = new Date(b.created_at || 0).getTime();
      return db - da;
    });
  }, [tasks, agentTasks, agent?.id]);

  const getTaskPrompt = (t: Task): string => {
    if (t.prompt) return t.prompt;
    if (typeof t.input_data === 'string') return t.input_data;
    if (t.input_data && typeof t.input_data === 'object') {
      return t.input_data.prompt || t.input_data.task || JSON.stringify(t.input_data);
    }
    return 'Autonomous Task';
  };

  const getTaskResult = (t: Task): string | null => {
    if (t.result) return t.result;
    if (typeof t.output_data === 'string') return t.output_data;
    if (t.output_data && typeof t.output_data === 'object') {
      return t.output_data.result || t.output_data.output || JSON.stringify(t.output_data, null, 2);
    }
    return null;
  };

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text);
    setCopiedTaskId(id);
    message.success('Copied output to clipboard');
    setTimeout(() => setCopiedTaskId(null), 2000);
  };

  const handleCreateNewSession = async (customTaskId?: string, customTitle?: string) => {
    if (!agent) return;
    if (creating.current) return;
    const previousSession = selectedSession.current;
    creating.current = true;
    requestGeneration.current += 1;
    try {
      setCreatingSession(true);
      const nextNum = sessions.length + 1;
      const title = customTitle || (customTaskId ? `Execution ${customTaskId.slice(-6)}` : `Session ${nextNum}`);
      const res = await createAgentSession(agent.id, {
        title,
        task_id: customTaskId || null,
      });
      if (currentScope.current !== scope || selectedSession.current !== previousSession) return;
      const newSess = res.data.session;
      message.success(`Closed old session and started new: ${newSess.title}`);
      selectedSession.current = newSess.id;
      setCurrentSessionId(newSess.id);
      setMessages([]);
      creating.current = false;
      await loadHistory(newSess.id);
    } catch (err: any) {
      message.error(err.response?.data?.detail || 'Failed to create new session');
    } finally {
      if (currentScope.current === scope) {
        creating.current = false;
        setCreatingSession(false);
      }
    }
  };

  const handleSelectSession = async (sessionId: string) => {
    if (!agent) return;
    requestGeneration.current += 1;
    selectedSession.current = sessionId;
    setCurrentSessionId(sessionId);
    setApprovalResponse('');
    try {
      await activateAgentSession(agent!.id, sessionId);
      if (currentScope.current !== scope || selectedSession.current !== sessionId) return;
      setSessions((prev) =>
        prev.map((s) => ({
          ...s,
          status: s.id === sessionId ? 'ACTIVE' : 'CLOSED',
        }))
      );
    } catch (err) {
      console.warn('Could not activate session on backend:', err);
    }
    if (currentScope.current === scope && selectedSession.current === sessionId) loadHistory(sessionId);
  };

  const handleOpenTaskInSession = async (task: Task) => {
    const tid = task.run_id || task.id;
    const existing = sessions.find((s) => s.task_id === tid);
    if (existing) {
      await handleSelectSession(existing.id);
      setActiveTab('chat');
    } else {
      await handleCreateNewSession(tid, `Execution ${tid.slice(-6)}`);
      setActiveTab('chat');
    }
  };

  const handleSend = async (textToSend?: string) => {
    const text = textToSend || inputText.trim();
    if (!text || !agent) return;
    if (!currentSession || resourceErrors['Conversation history'] || resourceErrors.Sessions) {
      message.error('Conversation resources are unavailable. Retry before sending.');
      return;
    }

    try {
      setSending(true);
      setInputText('');
      const conversationId = currentSession.id;
      const res = await sendChatMessage(agent.id, text, null, conversationId);
      if (currentScope.current !== scope || selectedSession.current !== conversationId) return;
      setTraceVersion(version => version + 1);
      if (res.data.user_message?.conversation_id === conversationId) {
        setMessages((prev) => {
          if (prev.some((m) => m.id === res.data.user_message.id)) return prev;
          return [...prev, res.data.user_message];
        });
      }
      if (res.data.status === 'resumed_task') {
        message.success(`Resumed execution for ${agent.name}`);
      } else {
        message.success(`Task dispatched to ${agent.name}`);
      }
      if (onTaskDispatched) onTaskDispatched();
      loadHistory(conversationId);
    } catch (err: any) {
      message.error(err.response?.data?.detail || 'Failed to send message');
    } finally {
      setSending(false);
    }
  };

  const handleClear = async () => {
    if (!agent) return;
    const conversationId = selectedSession.current;
    try {
      if (!conversationId) return;
      await clearChatHistory(agent.id, conversationId);
      if (currentScope.current !== scope || selectedSession.current !== conversationId) return;
      setMessages([]);
      selectedSession.current = null;
      setCurrentSessionId(null);
      message.success('Chat history cleared');
      loadHistory(null);
    } catch (err) {
      message.error('Failed to clear chat');
    }
  };

  const handleApprovalDecision = async (decision: 'approve' | 'reject') => {
    if (!pendingApproval || pendingApproval.task_id !== traceTaskId) return;
    const conversationId = selectedSession.current;
    try {
      await respondToApproval({
        interaction_id: pendingApproval.id,
        decision,
        response_text: approvalResponse || (decision === 'approve' ? 'Approved in Mini-Chat' : 'Rejected in Mini-Chat'),
        responder: 'OPERATOR_MINI_CHAT',
      });
      if (currentScope.current !== scope || selectedSession.current !== conversationId) return;
      message.success(decision === 'approve' ? 'Action approved!' : 'Action rejected');
      setPendingApproval(null);
      setApprovalResponse('');
      loadHistory(conversationId);
    } catch (err) {
      message.error('Failed to submit approval response');
    }
  };

  const verified = loaded?.scope === scope && loaded.conversation.id === currentSessionId ? loaded : null;
  const currentSession = verified?.conversation;
  const traceTaskId = verified?.traceTaskId;
  const selectedTask = traceTaskId ? allAgentTasks.find(task => (task.run_id || task.id) === traceTaskId
    && task.agent_id === agent?.id) : undefined;
  const activeTask = selectedTask && ['running', 'queued', 'waiting_input', 'pending_approval'].includes(selectedTask.status)
    ? selectedTask : undefined;
  const visibleApproval = traceTaskId && pendingApproval?.task_id === traceTaskId ? pendingApproval : null;
  const isWaitingInput = visibleApproval !== null || activeTask?.status === 'waiting_input' || activeTask?.status === 'pending_approval';
  const supervisorName = currentSession?.supervisor_agent_name || (agent?.parent_id ? `Supervisor (${agent.parent_id})` : null);
  const supervisorSessionTitle = currentSession?.supervisor_session_title || 'Active Session';

  return {
    resourceErrors,
    agent, tasks, visible, onClose, onTaskDispatched,
    sessions, setSessions, currentSessionId, setCurrentSessionId, creatingSession,
    setCreatingSession, messages: currentSession ? messages : [], setMessages, agentTasks, setAgentTasks,
    inputText, setInputText, loading, setLoading, sending,
    setSending, pendingApproval: visibleApproval, setPendingApproval, approvalResponse, setApprovalResponse,
    activeTab, setActiveTab, copiedTaskId, setCopiedTaskId, messagesEndRef,
    scrollToBottom, loadHistory, allAgentTasks, getTaskPrompt, getTaskResult,
    copyToClipboard, handleCreateNewSession, handleSelectSession, handleOpenTaskInSession, handleSend,
    handleClear, handleApprovalDecision, activeTask, isWaitingInput, currentSession,
    supervisorName, supervisorSessionTitle, traceTaskId, traceVersion, traceStartedAt: selectedTask?.started_at,
  };
}
