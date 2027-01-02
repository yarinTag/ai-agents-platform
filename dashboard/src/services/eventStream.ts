import { getRequestDepartment } from './requestScope';
import { readSseFrames } from './sseFrames';
/**
 * Global SSE Event Stream Service.
 * Connects to the FastAPI backend SSE endpoint (/api/v1/events/stream)
 * with auto-reconnection, sequence tracking, and typed subscriber callbacks.
 * ZERO MOCKS: Consumes real platform events from SQLite event_log.
 */

export interface PlatformEventPayload {
  event_id: string;
  sequence_number: number;
  event_type: string;
  agent_id?: string | null;
  task_id?: string | null;
  execution_id?: string | null;
  parent_task_id?: string | null;
  project_id?: string | null;
  correlation_id?: string | null;
  payload: Record<string, any>;
  source: string;
  timestamp: string;
}

export type ConnectionStatus = 'connecting' | 'connected' | 'reconnecting' | 'disconnected';
export type EventHandler = (event: PlatformEventPayload) => void;

class EventStreamService {
  private controller: AbortController | null = null;
  private lastSequence: number = 0;
  private status: ConnectionStatus = 'disconnected';
  private listeners: Map<string, Set<EventHandler>> = new Map();
  private statusListeners: Set<(status: ConnectionStatus) => void> = new Set();
  private reconnectTimer: any = null;
  private baseUrl: string = import.meta.env.PROD ? window.location.origin : 'http://localhost:8000';

  constructor() {
    this.listeners.set('*', new Set());
  }

  public setBaseUrl(url: string) {
    this.baseUrl = url;
  }

  public getStatus(): ConnectionStatus {
    return this.status;
  }

  public getLastSequence(): number {
    return this.lastSequence;
  }

  public connect(): void {
    if (this.controller) {
      return;
    }

    const token = localStorage.getItem('agents_platform_auth_token');
    if (!token) {
      this.setStatus('disconnected');
      return;
    }

    this.setStatus('connecting');

    const streamUrl = new URL(`${this.baseUrl}/api/v1/events/stream`);
    const department = getRequestDepartment();
    if (this.lastSequence > 0) {
      streamUrl.searchParams.set('after_sequence', String(this.lastSequence));
    }

    const controller = new AbortController();
    this.controller = controller;
    void this.readStream(streamUrl, token, department, controller);
  }

  private async readStream(url: URL, token: string, department: string | null | undefined, controller: AbortController) {
    const { signal } = controller;
    const current = () => this.controller === controller && !signal.aborted;
    let denied = false;
    try {
      const response = await fetch(url, {
        signal, redirect: 'error', cache: 'no-store',
        headers: { Accept: 'text/event-stream', Authorization: `Bearer ${token}`,
          ...(department ? { 'X-Department-ID': department } : {}) },
      });
      if (!current()) {
        await response.body?.cancel().catch(() => undefined);
        return;
      }
      if (!response.ok || !response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
        denied = [401, 403, 404].includes(response.status);
        await response.body?.cancel().catch(() => undefined);
        return;
      }
      this.setStatus('connected');
      for await (const frame of readSseFrames(response.body, signal, 4_194_304)) {
        if (!current()) return;
        if (frame.name === 'access_revoked') {
          denied = true;
          return;
        }
        this.handleIncomingMessage(frame.name, frame.data);
      }
    } catch {
      // Transport errors reconnect from the last scoped sequence.
    } finally {
      if (current()) {
        this.controller = null;
        this.setStatus(denied ? 'disconnected' : 'reconnecting');
        if (!denied) this.scheduleReconnect();
      }
    }
  }

  private handleIncomingMessage(eventType: string, rawData: string): void {
    try {
      const parsed = JSON.parse(rawData);

      // Extract sequence number if present
      if (parsed.sequence_number && parsed.sequence_number > this.lastSequence) {
        this.lastSequence = parsed.sequence_number;
      }

      const eventPayload: PlatformEventPayload = {
        event_id: parsed.event_id || parsed.id || `evt-${Date.now()}`,
        sequence_number: parsed.sequence_number || this.lastSequence,
        event_type: parsed.event_type || eventType,
        agent_id: parsed.agent_id,
        task_id: parsed.task_id,
        execution_id: parsed.execution_id,
        parent_task_id: parsed.parent_task_id,
        project_id: parsed.project_id,
        correlation_id: parsed.correlation_id,
        payload: parsed.payload || parsed,
        source: parsed.source || 'backend_sse',
        timestamp: parsed.timestamp || new Date().toISOString(),
      };

      // Dispatch to specific event listeners (supporting both dot and underscore)
      const rawType = eventPayload.event_type;
      const typeWithDots = rawType.replace(/_/g, '.');
      const typeWithUnderscores = rawType.replace(/\./g, '_');
      const typesToNotify = new Set([rawType, typeWithDots, typeWithUnderscores]);

      typesToNotify.forEach((t) => {
        const specific = this.listeners.get(t);
        if (specific) {
          specific.forEach((fn) => fn(eventPayload));
        }
      });

      // Dispatch to wildcard listeners
      const wildcard = this.listeners.get('*');
      if (wildcard) {
        wildcard.forEach((fn) => fn(eventPayload));
      }
    } catch (err) {
      console.warn('[EventStream] Failed to parse event JSON.');
    }
  }

  private setStatus(newStatus: ConnectionStatus): void {
    if (this.status !== newStatus) {
      this.status = newStatus;
      this.statusListeners.forEach((listener) => listener(newStatus));
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer) return;
    const token = localStorage.getItem('agents_platform_auth_token');
    if (!token) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, 3000);
  }

  private closeEventSource(): void {
    const controller = this.controller;
    this.controller = null;
    controller?.abort();
  }

  public disconnect(): void {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.closeEventSource();
    this.setStatus('disconnected');
    this.lastSequence = 0;
  }

  public subscribe(eventType: string, handler: EventHandler): () => void {
    if (!this.listeners.has(eventType)) {
      this.listeners.set(eventType, new Set());
    }
    this.listeners.get(eventType)!.add(handler);

    return () => {
      this.listeners.get(eventType)?.delete(handler);
    };
  }

  public subscribeAll(handler: EventHandler): () => void {
    return this.subscribe('*', handler);
  }

  public onStatusChange(callback: (status: ConnectionStatus) => void): () => void {
    this.statusListeners.add(callback);
    callback(this.status);
    return () => {
      this.statusListeners.delete(callback);
    };
  }
}

export const eventStream = new EventStreamService();
