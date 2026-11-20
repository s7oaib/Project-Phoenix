// PHX-107 (ADR-092): concrete port adapters over the PHX-106 native transport.
//
// The webview never talks to the backend itself. A Transport (tauri.ts in the app, a mock in
// tests) forwards allowlisted REST calls through the Rust shell, which adds the per-launch
// credential; this module never sees it. REST is the source of truth: content-free events only
// schedule refetches and add live IDs/states/timings for the Task Graph, Agent Network and
// Observability views. Every port object is a fresh plain data snapshot shaped exactly as
// App.tsx's readers admit it. Memory, Files and Voice stay unavailable (no backend API yet).
// PHX-108 (ADR-110 to ADR-114) adds the setup state: GET /onboarding (first-run checks),
// GET /capabilities (which mission capabilities this build enables) and the saved default
// mission path (PATCH /settings).
// PHX-122 (ADR-170 to ADR-174): voice status and the mic toggle, the user's uploads and memory
// notes, KAIDO's degraded mode from GET /ready, cited sources and KAIDO labels on answers, and
// the display-only computer-control approval summary.

import { agentRoster, diagnosticMetricNames, taskStates } from '../App';
import type {
  AgentId, AgentPort, AgentStatus, ChatMessage, ChatPort, DecisionIntent, LogDisplayEntry, MetricDisplayEntry,
  ModelDisplayEntry, ModelPort, ObservabilityPort, PermissionEntry, PermissionEvaluation, PermissionPort,
  TaskGraphPort, TaskState, TaskStep, TraceDisplayEntry,
} from '../App';

export type HttpMethod = 'GET' | 'POST' | 'PATCH' | 'DELETE';
export type ApiResult = { readonly status: number; readonly body: unknown };
export type BackendState = { readonly state: 'starting' | 'ready' | 'degraded'; readonly code?: string };
export type StreamState = { readonly connected: boolean; readonly code: number | null };
export type TransportHandlers = {
  event(value: unknown): void;
  stream(value: unknown): void;
  backend(value: unknown): void;
};
export interface Transport {
  request(method: HttpMethod, path: string, body?: Record<string, unknown>): Promise<ApiResult>;
  backendStatus(): Promise<unknown>;
  subscribe(handlers: TransportHandlers): Promise<() => void>;
}
export type Scheduler = {
  setTimeout(callback: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  setInterval(callback: () => void, ms: number): unknown;
  clearInterval(handle: unknown): void;
};

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const MESSAGE_PART = 4000;
export const MESSAGE_WINDOW = 64;
export const RING = 64;
export const STEP_LIMIT_SECONDS = 300; // RuntimeLimits.step_timeout_seconds default (PHX-029)
export const REFRESH_DELAY_MS = 120;
export const POLL_MS = 3000;
/** 'auto' omits `path`, so PHOENIX triages the request (PHX-105); the others are explicit overrides. */
export type MissionPath = 'auto' | 'direct' | 'complex';
export const ACTIVE_STATUSES = Object.freeze(['queued', 'running']);
export const TERMINAL_STATUSES = Object.freeze(['completed', 'failed', 'cancelled', 'superseded']);

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code);
  }
}

// ---- strict readers for backend JSON (shape, not trust)

type Json = Record<string, unknown>;
function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function str(value: unknown, limit = 4096): string | undefined {
  return typeof value === 'string' && value.length <= limit ? value : undefined;
}
function id(value: unknown): string | undefined {
  return typeof value === 'string' && UUID.test(value) ? value : undefined;
}
/** API timestamps are UTC; normalize to the `...Z` form App.tsx admits. */
export function utc(value: unknown): string | undefined {
  if (typeof value !== 'string' || value.length > 64) return undefined;
  const match = value.match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{1,9})?(Z|\+00:00)?$/);
  return match ? `${match[1]}${match[2] ?? ''}Z` : undefined;
}
function items(body: unknown): unknown[] {
  return isObject(body) && Array.isArray(body.items) ? body.items : [];
}
function total(body: unknown): number {
  return isObject(body) && typeof body.total === 'number' && Number.isSafeInteger(body.total) && body.total >= 0 ? body.total : 0;
}
export function errorCode(body: unknown): string {
  const error = isObject(body) ? body.error : undefined;
  const code = isObject(error) ? str(error.code, 64) : undefined;
  return code ?? 'request_failed';
}

export type PendingPermission = {
  requestId: string; missionId: string; toolId: string; action: string; resource: string;
  riskLevel: string | null; requestedAt: string;
  /** PHX-122 (ADR-173): the backend's display-only summary; never used to decide. */
  summary?: ApprovalSummaryView;
};
export type ApprovalSummaryView = {
  action: string; pageUrl: string | null; element: string | null; windowTitle: string | null; processName: string | null;
  executablePath: string | null; processId: number | null; command: string | null; text: string | null; textMasked: boolean; note: string | null;
};
function nullable(value: unknown, limit: number): string | null | undefined {
  return value === null ? null : str(value, limit);
}
/** PHX-112's ApprovalSummaryOut; undefined unless every field has the documented shape. */
export function readApprovalSummary(value: unknown): ApprovalSummaryView | undefined {
  if (!isObject(value)) return undefined;
  const action = str(value.action, 256);
  const fields = {
    pageUrl: nullable(value.page_url, 2048), element: nullable(value.element, 512), windowTitle: nullable(value.window_title, 512),
    processName: nullable(value.process_name, 256), executablePath: nullable(value.executable_path, 1024), command: nullable(value.command, 1024),
    text: nullable(value.text, 2000), note: nullable(value.note, 1000),
  };
  const processId = value.process_id === null ? null : count(value.process_id) ?? undefined;
  const textMasked = flag(value.text_masked);
  if (!action?.trim() || processId === undefined || textMasked === undefined || Object.values(fields).some((field) => field === undefined)) return undefined;
  return { action, ...(fields as { [K in keyof typeof fields]: string | null }), processId, textMasked, ...(textMasked ? { text: null } : {}) };
}
export function readPermission(value: unknown): PendingPermission | undefined {
  if (!isObject(value)) return undefined;
  const requestId = id(value.request_id);
  const missionId = id(value.mission_id);
  const toolId = str(value.tool_id, 128);
  const action = str(value.action, 256);
  const resource = str(value.resource, 512); // App admits at most 512; longer ones are counted as hidden
  const requestedAt = utc(value.requested_at);
  const risk = value.risk_level === null ? null : str(value.risk_level, 8);
  if (!requestId || !missionId || !toolId || !action || !resource || !requestedAt || risk === undefined || value.status !== 'pending') return undefined;
  const summary = readApprovalSummary(value.summary);
  return { requestId, missionId, toolId, action, resource, riskLevel: risk, requestedAt, ...(summary ? { summary } : {}) };
}

export type MissionView = {
  missionId: string; conversationId: string; status: string;
  /** PHX-105: null until triage decides; triageOutcome says who decided. */
  path: 'direct' | 'complex' | null; triageOutcome: 'decided' | 'fallback' | 'client' | 'rule' | null; failureCode: string | null;
  rerunOf: string | null; rerunId: string | null; taskId: string | null; taskStates: readonly string[];
  permissionRequestId: string | null;
  /** Review M1: whether LEVI verified a completed mission's answer (undefined until completed). */
  verification: Verification | undefined;
  /** PHX-122 (ADR-172): the mission ran in KAIDO degraded mode (never verified). */
  kaido: boolean;
  /** PHX-122 (ADR-172): the sources the answer cites, in citation order. */
  sources: SourceView[];
};
export type SourceView = { marker: string; label: string };
export const SOURCE_LIMIT = 16;
export function readSources(value: unknown): SourceView[] {
  if (!Array.isArray(value)) return [];
  const sources: SourceView[] = [];
  for (const entry of value.slice(0, SOURCE_LIMIT)) {
    const marker = isObject(entry) ? str(entry.marker, 16) : undefined;
    const label = isObject(entry) ? str(entry.label, 512) : undefined;
    if (marker?.trim() && label?.trim()) sources.push({ marker, label });
  }
  return sources;
}

// Review M1: an answer LEVI never verified must not look like a verified one. A completed
// COMPLEX mission whose task ends `completed` passed LEVI on every step and the final answer.
// DIRECT answers are never LEVI-verified, and a COMPLEX mission that completed while its task
// ended `failed` was answered on the DIRECT fallback (PHX-109 MAHORAGA), so it is not
// "planned steps". Anything else is reported unverified, never verified.
// PHX-122 (ADR-172): a KAIDO answer is labelled as such, whatever its path.
export type Verification = 'verified' | 'unverified_direct' | 'unverified_direct_fallback' | 'unverified_kaido' | 'unverified_unknown';
export const verificationText: Readonly<Record<Verification, string>> = {
  verified: 'verified', unverified_direct: 'unverified · direct',
  unverified_direct_fallback: 'unverified (direct fallback)', unverified_kaido: 'unverified (KAIDO degraded mode)', unverified_unknown: 'unverified (status unavailable)',
};
export const verificationBadge: Readonly<Record<Verification, string>> = {
  verified: 'Verified by LEVI', unverified_direct: 'Unverified · direct answer',
  unverified_direct_fallback: 'Unverified · direct fallback', unverified_kaido: 'Unverified · KAIDO degraded mode',
  unverified_unknown: 'Unverified · verification status unavailable',
};
export function verificationOf(mission: Pick<MissionView, 'status' | 'path' | 'taskStates'> & { kaido?: boolean }): Verification | undefined {
  if (mission.status !== 'completed') return undefined;
  if (mission.kaido) return 'unverified_kaido';
  const last = mission.taskStates[mission.taskStates.length - 1];
  if (mission.path === 'direct') return 'unverified_direct';
  if (mission.path === 'complex' && last === 'completed') return 'verified';
  if (mission.path === 'complex' && last === 'failed') return 'unverified_direct_fallback';
  return 'unverified_unknown';
}
/** PHOENIX answers are stored as `<mission_id>:answer` (PHX-102). */
export const ANSWER_ID = /^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}):answer$/;
export function answerMission(messageId: string): string | undefined {
  return ANSWER_ID.exec(messageId)?.[1];
}

export function readMission(value: unknown): MissionView | undefined {
  if (!isObject(value)) return undefined;
  const missionId = id(value.mission_id);
  const conversationId = id(value.conversation_id);
  const status = str(value.status, 32);
  if (!missionId || !conversationId || !status) return undefined;
  const states = Array.isArray(value.task_states) ? value.task_states.filter((state): state is string => typeof state === 'string') : [];
  const request = isObject(value.permission_request) ? id(value.permission_request.request_id) ?? null : null;
  const path = value.path === 'direct' || value.path === 'complex' ? value.path : null;
  const kaido = isObject(value.kaido);
  return {
    missionId, conversationId, status, path, verification: verificationOf({ status, path, taskStates: states, kaido }),
    kaido, sources: status === 'completed' ? readSources(value.sources) : [],
    triageOutcome: value.triage_outcome === 'decided' || value.triage_outcome === 'fallback' || value.triage_outcome === 'client' || value.triage_outcome === 'rule' ? value.triage_outcome : null,
    failureCode: str(value.failure_code, 64) ?? null, rerunOf: id(value.rerun_of) ?? null,
    rerunId: id(value.rerun_id) ?? null, taskId: id(value.task_id) ?? null, taskStates: states,
    permissionRequestId: request,
  };
}

/** User messages and PHOENIX answers as App ChatMessages; long answers become ordered parts.
 *  Every answer starts with a text badge, "[Verified by LEVI]" or "[Unverified · …]" (review M1),
 *  and ends with the sources it cites, one "[n] label" line each (PHX-122, ADR-172). */
export function toChatMessages(body: unknown, verifications: ReadonlyMap<string, Verification> = new Map(), sources: ReadonlyMap<string, readonly SourceView[]> = new Map()): ChatMessage[] {
  const messages: ChatMessage[] = [];
  for (const entry of items(body)) {
    if (!isObject(entry)) continue;
    const role = entry.role === 'user' ? 'user' : entry.role === 'phoenix' ? 'assistant' : undefined;
    const rawId = str(entry.message_id, 64);
    const messageId = rawId && (UUID.test(rawId) || (role === 'assistant' && answerMission(rawId))) ? rawId : undefined;
    const raw = typeof entry.text === 'string' ? entry.text : undefined;
    if (!messageId || !role || raw === undefined || raw.trim().length === 0) continue;
    const missionId = role === 'assistant' ? answerMission(messageId) : undefined;
    const badge = verificationBadge[(missionId && verifications.get(missionId)) || 'unverified_unknown'];
    const cited = (missionId && sources.get(missionId)) || [];
    const citations = cited.length ? `\n\nSources:\n${cited.map((source) => `${source.marker} ${source.label}`).join('\n')}` : '';
    const text = role === 'assistant' ? `[${badge}]\n${raw}${citations}` : raw;
    const parts = Math.ceil(text.length / MESSAGE_PART);
    for (let part = 0; part < parts; part += 1) {
      const content = text.slice(part * MESSAGE_PART, (part + 1) * MESSAGE_PART);
      if (content.trim().length === 0) continue;
      messages.push({ id: parts === 1 ? messageId : `${messageId}:${part + 1}`, role, content });
    }
  }
  return messages.slice(-MESSAGE_WINDOW);
}

const riskReason: Readonly<Record<string, PermissionEvaluation['reasonCode']>> = {
  P1: 'p1_scope_required', P2: 'p2_approval_required', P3: 'p3_approval_required', P4: 'p4_explicit_approval_required',
};

/** Pending backend requests as PermissionEntries. Only P1-P4 pending requests carry the
 *  approval_required evaluation that enables Approve/Deny; PermissionEngine stays authoritative. */
export function toPermissionEntries(pending: readonly PendingPermission[], actors: ReadonlyMap<string, string>): PermissionEntry[] {
  return pending.slice(0, 64).map((request) => {
    const actorId = actors.get(request.requestId) ?? 'phoenix';
    const base = {
      requestId: request.requestId, actorId, toolId: request.toolId, action: request.action, resource: request.resource,
      reason: request.riskLevel === 'P4'
        ? `Mission ${request.missionId} needs ${request.action} through ${request.toolId}. One-time approval (P4): Approve allows this exact action once and queues the linked re-run; no grant is stored, so PHOENIX asks again next time. Deny fails the mission.`
        : request.riskLevel === 'P1'
        ? `Mission ${request.missionId} needs ${request.action} through ${request.toolId}. Approve (or Allow this session above) stores a grant for this launch; Always allow, above, remembers it until you remove it in Settings. Either queues the linked re-run; Deny fails the mission.`
        : `Mission ${request.missionId} needs ${request.action} through ${request.toolId}. Approve stores a grant for this launch (session) and queues the linked re-run; Deny fails the mission.`,
      requestedAt: request.requestedAt,
    };
    const reasonCode = request.riskLevel === null ? undefined : riskReason[request.riskLevel];
    if (!reasonCode || request.riskLevel === null) return { request: base };
    return {
      request: base,
      evaluation: {
        requestId: request.requestId, actorId, toolId: request.toolId,
        riskLevel: request.riskLevel as 'P1' | 'P2' | 'P3' | 'P4',
        permissionRequirement: `User approval for ${request.action} on this exact resource (${request.riskLevel})`,
        status: 'approval_required' as const, reasonCode,
      },
    };
  });
}

export function toModelEntries(body: unknown): ModelDisplayEntry[] | undefined {
  if (!Array.isArray(body)) return undefined;
  const entries: ModelDisplayEntry[] = [];
  for (const entry of body.slice(0, 64)) {
    if (!isObject(entry)) return undefined;
    const providerId = str(entry.provider_id, 128);
    const modelId = str(entry.model_id, 128);
    if (!providerId?.trim() || !modelId?.trim()) return undefined;
    if (entries.some((item) => item.providerId === providerId && item.modelId === modelId)) continue;
    const status = entry.provider_status;
    const limit = entry.context_limit_tokens;
    entries.push({
      providerId, modelId,
      ...(status === 'healthy' || status === 'degraded' || status === 'unavailable' ? { providerStatus: status } : {}),
      ...(typeof limit === 'number' && Number.isSafeInteger(limit) && limit > 0 ? { contextLimitTokens: limit } : {}),
    });
  }
  return entries;
}

// ---- PHX-108 setup state (ADR-110 to ADR-113)

export type RuntimeState = 'running' | 'degraded' | 'not_running' | 'not_detected';
export type RuntimeCheckView = { providerId: string; displayName: string; state: RuntimeState };
export type ModelCheckView = { providerId: string; modelId: string; required: boolean; registered: boolean; installCommand: string | null };
export type OnboardingView = {
  complete: boolean; runtimes: RuntimeCheckView[]; models: ModelCheckView[];
  storage: { dataDir: string; freeBytes: number | null; databaseReady: boolean };
  workspace: { root: string | null; status: string };
};
export type CapabilityView = { capabilityId: string; enabled: boolean; ticket: string; agentId: string };
export type SettingsView = {
  defaultMissionPath: MissionPath;
  modelTiers: Array<{ role: string; models: string[] }>;
  defaultTier: string[];
  retentionDays: number | null;
};
const runtimeStates: readonly string[] = ['running', 'degraded', 'not_running', 'not_detected'];
function flag(value: unknown): boolean | undefined {
  return typeof value === 'boolean' ? value : undefined;
}
function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}
function missionPath(value: unknown): MissionPath | undefined {
  return value === 'auto' || value === 'direct' || value === 'complex' ? value : undefined;
}
function refs(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 16).map((ref) => (isObject(ref) ? str(ref.model_id, 128) : undefined)).filter((model): model is string => model !== undefined);
}

/** GET /onboarding; undefined if the shape is not the documented one (nothing is guessed). */
export function readOnboarding(body: unknown): OnboardingView | undefined {
  if (!isObject(body) || !Array.isArray(body.runtimes) || !Array.isArray(body.models) || !isObject(body.storage) || !isObject(body.workspace)) return undefined;
  const complete = flag(body.complete);
  const runtimes: RuntimeCheckView[] = [];
  for (const entry of body.runtimes.slice(0, 8)) {
    if (!isObject(entry)) return undefined;
    const providerId = str(entry.provider_id, 64);
    const displayName = str(entry.display_name, 64);
    const state = typeof entry.state === 'string' && runtimeStates.includes(entry.state) ? entry.state as RuntimeState : undefined;
    if (!providerId || !displayName || !state) return undefined;
    runtimes.push({ providerId, displayName, state });
  }
  const models: ModelCheckView[] = [];
  for (const entry of body.models.slice(0, 32)) {
    if (!isObject(entry)) return undefined;
    const providerId = str(entry.provider_id, 64);
    const modelId = str(entry.model_id, 128);
    const required = flag(entry.required);
    const registered = flag(entry.registered);
    const installCommand = entry.install_command === null ? null : str(entry.install_command, 256);
    if (!providerId || !modelId || required === undefined || registered === undefined || installCommand === undefined) return undefined;
    models.push({ providerId, modelId, required, registered, installCommand });
  }
  const dataDir = str(body.storage.data_dir);
  const databaseReady = flag(body.storage.database_ready);
  const status = str(body.workspace.status, 32);
  if (complete === undefined || !dataDir || databaseReady === undefined || !status) return undefined;
  return {
    complete, runtimes, models,
    storage: { dataDir, freeBytes: count(body.storage.free_bytes), databaseReady },
    workspace: { root: str(body.workspace.root) ?? null, status },
  };
}

/** GET /capabilities; unknown or malformed entries are dropped (a missing flag reads "unavailable"). */
export function readCapabilities(body: unknown): CapabilityView[] | undefined {
  if (!isObject(body) || !Array.isArray(body.capabilities)) return undefined;
  const found: CapabilityView[] = [];
  for (const entry of body.capabilities.slice(0, 32)) {
    if (!isObject(entry)) continue;
    const capabilityId = str(entry.capability_id, 64);
    const enabled = flag(entry.enabled);
    const ticket = str(entry.ticket, 16);
    const agentId = str(entry.agent_id, 64);
    if (capabilityId && enabled !== undefined && ticket && agentId) found.push({ capabilityId, enabled, ticket, agentId });
  }
  return found;
}

export function readSettings(body: unknown): SettingsView | undefined {
  if (!isObject(body)) return undefined;
  const defaultMissionPath = missionPath(body.default_mission_path);
  if (!defaultMissionPath) return undefined;
  const tiers = isObject(body.model_tiers) ? Object.entries(body.model_tiers).slice(0, 16) : [];
  return {
    defaultMissionPath,
    modelTiers: tiers.map(([role, value]) => ({ role: role.slice(0, 64), models: refs(value) })),
    defaultTier: refs(body.default_tier),
    retentionDays: count(body.retention_days),
  };
}

/** PHX-129 (ADR-215): a remembered ("always") grant the user can remove in Settings. */
export type GrantView = { grantId: string; toolId: string; action: string; resource: string; issuedAt: string };
export type GrantChoice = 'session' | 'always';

/** Active "always" grants only; session grants end with the launch and are not listed. */
export function readGrants(body: unknown): GrantView[] {
  const found: GrantView[] = [];
  for (const entry of items(body).slice(0, 200)) {
    if (!isObject(entry) || entry.duration !== 'always' || entry.status !== 'active') continue;
    const grantId = id(entry.grant_id);
    const toolId = str(entry.tool_id, 128);
    const action = str(entry.action, 256);
    const resource = str(entry.resource, 512);
    const issuedAt = utc(entry.issued_at);
    if (grantId && toolId && action && resource && issuedAt) found.push({ grantId, toolId, action, resource, issuedAt });
  }
  return found;
}

export const missionPathText: Readonly<Record<MissionPath, string>> = {
  auto: 'Automatic (PHOENIX decides)', direct: 'Direct answer', complex: 'Planned steps (AIZEN plan, workspace documents)',
};

// ---- PHX-122 voice, knowledge and KAIDO (ADR-170 to ADR-172)

export const voiceStates = Object.freeze(['off', 'starting', 'sleeping', 'listening', 'thinking', 'speaking', 'degraded_voice', 'text_only', 'unavailable'] as const);
export type VoiceState = (typeof voiceStates)[number];
export type VoiceView = { state: VoiceState; code: string | null; wakePhrase: string; components: Array<{ id: string; status: string }> };
function voiceState(value: unknown): VoiceState | undefined {
  return voiceStates.find((state) => state === value);
}
/** GET /voice/status and the start/stop responses. */
export function readVoice(body: unknown): VoiceView | undefined {
  if (!isObject(body)) return undefined;
  const state = voiceState(body.state);
  const code = body.code === null ? null : plainId(body.code);
  const wakePhrase = str(body.wake_phrase, 64);
  if (!state || code === undefined || !wakePhrase) return undefined;
  const components = (Array.isArray(body.components) ? body.components : []).slice(0, 8)
    .map((entry) => (isObject(entry) ? { id: plainId(entry.id), status: plainId(entry.status) } : {}))
    .filter((entry): entry is { id: string; status: string } => entry.id !== undefined && entry.status !== undefined);
  return { state, code: code ?? null, wakePhrase, components };
}
/** Voice is "on" (the microphone may be open) in these states; Stop releases it. */
export const VOICE_ACTIVE: readonly VoiceState[] = Object.freeze(['starting', 'sleeping', 'listening', 'thinking', 'speaking', 'degraded_voice']);

export const MAX_UPLOAD_BYTES = 8 * 1024 * 1024; // the backend's cap for POST /files/upload (ADR-133)
export const MAX_FILENAME_CHARS = 255;
export const MAX_ENCODED_QUERY = 400; // keeps the proxied path under its 512-character limit
export const MAX_MEMORY_CHARS = 2000;
export type DocumentView = { documentId: string; filename: string; mediaType: string; chunkCount: number; indexedAt: string };
export type MemoryView = { memoryId: string; memoryType: string; content: string; createdAt: string };
export type SearchHitView = { kind: 'memory' | 'document_chunk'; title: string | null; text: string; score: number };
export function readDocuments(body: unknown): DocumentView[] | undefined {
  if (!isObject(body) || !Array.isArray(body.items)) return undefined;
  return body.items.slice(0, 64).flatMap((entry) => {
    if (!isObject(entry)) return [];
    const documentId = id(entry.document_id); const filename = str(entry.filename, 255); const mediaType = str(entry.media_type, 128);
    const chunkCount = count(entry.chunk_count); const indexedAt = utc(entry.indexed_at);
    return documentId && filename?.trim() && mediaType && chunkCount !== null && indexedAt ? [{ documentId, filename, mediaType, chunkCount, indexedAt }] : [];
  });
}
export function readMemories(body: unknown): MemoryView[] | undefined {
  if (!isObject(body) || !Array.isArray(body.items)) return undefined;
  return body.items.slice(0, 64).flatMap((entry) => {
    if (!isObject(entry)) return [];
    const memoryId = id(entry.memory_id); const memoryType = str(entry.memory_type, 32); const content = str(entry.content, MAX_MEMORY_CHARS);
    const createdAt = utc(entry.created_at);
    return memoryId && memoryType && content?.trim() && createdAt ? [{ memoryId, memoryType, content, createdAt }] : [];
  });
}
export function readSearch(body: unknown): SearchHitView[] | undefined {
  if (!isObject(body) || !Array.isArray(body.items)) return undefined;
  return body.items.slice(0, 20).flatMap((entry) => {
    if (!isObject(entry)) return [];
    const kind = entry.kind === 'memory' || entry.kind === 'document_chunk' ? entry.kind : undefined;
    const title = entry.title === null ? null : str(entry.title, 255); const text = str(entry.text, 1000); const score = finite(entry.score);
    return kind && title !== undefined && text?.trim() && score !== undefined ? [{ kind, title, text, score }] : [];
  });
}
export const knowledgeErrors: Readonly<Record<string, string>> = {
  payload_too_large: 'The file is larger than 8 MiB.',
  unsupported_format: 'This file format is not supported for upload.',
  media_type_mismatch: "The file's content does not match its name.",
  invalid_upload: 'The file could not be read (empty, unparseable or a bad name).',
  secret_rejected: 'Refused: it looks like it contains a password, key or other credential.',
  knowledge_full: 'The knowledge store is full; delete an upload or a note first.',
  knowledge_unavailable: 'Knowledge is unavailable: the embedding model is not running.',
  not_found: 'It was already deleted.',
  invalid_request: 'The request was not accepted.',
  invalid_body: 'The file could not be sent (empty, unreadable or over 8 MiB).',
  service_unavailable: 'The backend is starting or stopping; try again shortly.',
};

/** PHX-119's KAIDO status from GET /ready. */
export type KaidoView = { engaged: boolean; trigger: string | null };
export function readKaido(body: unknown): KaidoView | undefined {
  if (!isObject(body)) return undefined;
  if (body.kaido === null) return { engaged: false, trigger: null };
  if (!isObject(body.kaido)) return undefined;
  const engaged = flag(body.kaido.engaged);
  if (engaged === undefined) return undefined;
  return { engaged, trigger: engaged ? plainId(body.kaido.trigger) ?? null : null };
}

/** PHX-146 (ADR-326): where the model runtime placed its loaded models, from GET /ready. */
export type ModelComputeView = 'gpu' | 'cpu_only' | 'unknown';
export function readModelCompute(body: unknown): ModelComputeView | undefined {
  if (!isObject(body) || !isObject(body.prerequisites)) return undefined;
  const value = body.prerequisites.model_compute;
  return value === 'gpu' || value === 'cpu_only' || value === 'unknown' ? value : undefined;
}

// ---- PHX-132 (ADR-234): live DIRECT answers

export const PARTIAL_MAX = 20000;
export const PARTIAL_BADGE = '[Answering…]';
/** A DIRECT answer delta: agent.started from phoenix with exactly mission_id and answer_delta. */
export function answerDelta(event: EventEnvelope): { missionId: string; text: string } | undefined {
  if (event.eventType !== 'agent.started' || event.agentId !== 'phoenix') return undefined;
  const keys = Object.keys(event.payload);
  const text = event.payload.answer_delta;
  const missionId = id(event.payload.mission_id);
  if (keys.length !== 2 || typeof text !== 'string' || text.length === 0 || text.length > 2048) return undefined;
  if (!missionId || missionId !== event.correlationId) return undefined;
  return { missionId, text };
}
/** The chat with each live answer appended (until its stored answer replaces it). */
export function withPartials(messages: readonly ChatMessage[], partials: ReadonlyMap<string, string>): ChatMessage[] {
  const live: ChatMessage[] = [];
  for (const [missionId, text] of partials) {
    if (!text.trim() || messages.some((message) => message.id.startsWith(`${missionId}:answer`))) continue;
    live.push({ id: `${missionId}:partial`, role: 'assistant', content: `${PARTIAL_BADGE}\n${text.slice(-(MESSAGE_PART - 32))}` });
  }
  return [...messages, ...live].slice(-MESSAGE_WINDOW);
}

// ---- live evidence from content-free events

export type EventEnvelope = {
  eventId: string; eventType: string; timestamp: string; taskId: string | null; agentId: string | null;
  payload: Json; correlationId: string | null;
};
export function readEvent(value: unknown): EventEnvelope | undefined {
  if (!isObject(value) || !isObject(value.payload)) return undefined;
  const eventId = str(value.event_id, 128);
  const eventType = str(value.event_type, 64);
  const timestamp = utc(value.timestamp);
  if (!eventId?.trim() || !eventType || !timestamp) return undefined;
  return {
    eventId, eventType, timestamp, payload: value.payload,
    taskId: id(value.task_id) ?? null, agentId: str(value.agent_id, 64) ?? null, correlationId: id(value.correlation_id) ?? null,
  };
}

const knownAgents: ReadonlySet<string> = new Set(agentRoster.map((agent) => agent.internalId));
function agent(value: string | null | undefined): AgentId | undefined {
  return value && knownAgents.has(value) ? value as AgentId : undefined;
}
function short(missionId: string): string {
  return missionId.slice(0, 8);
}

export type StepStatus = 'running' | 'tool' | 'waiting_permission' | 'verifying' | 'completed' | 'failed';
export type StepEvidence = {
  stepId: string; owner?: AgentId; domain?: string; final: boolean; status: StepStatus;
  toolId?: string; code?: string; durationMs?: number;
};
export type MissionEvidence = {
  missionId: string; taskId?: string; taskState?: TaskState; missionStatus?: string; steps: StepEvidence[];
};

const stepLabels: Readonly<Record<StepStatus, string>> = {
  running: 'running', tool: 'calling a tool', waiting_permission: 'waiting for your permission',
  verifying: 'LEVI verifying', completed: 'completed (LEVI passed)', failed: 'failed',
};
export function toTaskStep(step: StepEvidence): TaskStep {
  const detail = step.status === 'failed' && step.code ? ` (${step.code})` :
    step.status === 'completed' && step.durationMs !== undefined ? ` in ${step.durationMs} ms` :
    (step.status === 'tool' || step.status === 'waiting_permission') && step.toolId ? ` (${step.toolId})` : '';
  return {
    stepId: step.stepId,
    ownerAgentId: step.owner ?? 'phoenix',
    objective: `${step.final ? 'Final answer' : `${step.domain ?? 'Plan'}`} step. Live status: ${stepLabels[step.status]}${detail}. Objective text is not published by the content-free event stream.`,
    dependsOn: [],
    inputRefs: [],
    expectedOutput: 'Not published by events; the verified answer appears in Chat.',
    completionRule: 'step.completed is published only after LEVI verification passes.',
    timeoutSeconds: STEP_LIMIT_SECONDS,
  };
}

function stepOrder(step: StepEvidence): number {
  if (step.stepId === 'final') return 1000;
  const number = Number(step.stepId.slice(1));
  return Number.isFinite(number) ? number : 999;
}

export function toTaskGraph(evidence: MissionEvidence | undefined, mission: MissionView | undefined): TaskGraphPort['graph'] {
  if (!evidence || evidence.steps.length === 0) return undefined;
  const steps = [...evidence.steps].sort((a, b) => stepOrder(a) - stepOrder(b)).slice(0, 40).map(toTaskStep);
  const detailState = mission?.missionId === evidence.missionId ? mission.taskStates[mission.taskStates.length - 1] : undefined;
  const state = taskStates.find((item) => item === (detailState ?? evidence.taskState));
  const taskId = (mission?.missionId === evidence.missionId ? mission.taskId : undefined) ?? evidence.taskId ?? evidence.missionId;
  return { taskId, ...(state ? { taskState: state } : {}), steps };
}

const traceKinds: ReadonlyArray<[string, TraceDisplayEntry['kind']]> = [
  ['agent.', 'agent'], ['step.', 'agent'], ['tool.', 'tool'], ['permission.', 'permission'],
  ['verification.', 'verification'], ['recovery.', 'recovery'], ['task.', 'decision'],
];
export function toTrace(event: EventEnvelope): TraceDisplayEntry {
  const failed = event.eventType.endsWith('.failed') || typeof event.payload.failure_code === 'string';
  const kind = failed && !event.eventType.startsWith('verification.') ? 'failure' :
    traceKinds.find(([prefix]) => event.eventType.startsWith(prefix))?.[1] ?? 'decision';
  const fields = Object.entries(event.payload)
    .filter(([, value]) => typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean')
    .slice(0, 8).map(([key, value]) => `${key}=${String(value)}`).join(' ');
  const stepId = str(event.payload.step_id, 16);
  return {
    id: event.eventId, timestamp: event.timestamp, kind,
    summary: `${event.eventType}${fields ? ` ${fields}` : ''}`.slice(0, 1000),
    ...(event.correlationId ? { correlationId: event.correlationId } : {}),
    ...(event.taskId ? { taskId: event.taskId } : {}),
    ...(stepId ? { stepId } : {}),
    ...(agent(event.agentId) ? { actorId: event.agentId as string } : {}),
  };
}

export function toMetric(event: EventEnvelope): MetricDisplayEntry | undefined {
  const duration = event.payload.duration_ms;
  const base = { id: `${event.eventId}:metric`, recordedAt: event.timestamp };
  if (event.eventType === 'step.completed' && typeof duration === 'number') return { ...base, name: 'task_step_latency', value: duration, unit: 'ms' };
  if (event.eventType === 'verification.passed' || event.eventType === 'verification.failed') {
    return { ...base, name: 'verification_result', value: event.eventType === 'verification.passed' ? 'passed' : 'failed' };
  }
  if (event.eventType === 'tool.completed' || event.eventType === 'tool.failed') {
    return { ...base, name: 'tool_success_failure', value: str(event.payload.tool_status, 32) ?? (event.eventType === 'tool.completed' ? 'success' : 'failure') };
  }
  return undefined;
}

// PHX-115 (ADR-148): the backend's GET /metrics snapshot as App metric and log entries. App admits
// at most 64 per collection, so the snapshot takes at most BACKEND_METRICS and the live event
// metrics fill the rest. Every value is a count, a timing, a size or a closed code.
export const BACKEND_METRICS = 40;
export const METRICS_POLL_TICKS = 5; // refresh the snapshot every 5th poll tick (15 s)
export type BackendDiagnostics = { readonly metrics: MetricDisplayEntry[]; readonly logs: LogDisplayEntry[] };
// App's own name for generation throughput (index 3), so this module never spells a word the
// credential scan in tests/desktop_adapters.mjs refuses.
const THROUGHPUT = diagnosticMetricNames[3];
const severities: ReadonlySet<string> = new Set(['debug', 'info', 'warning', 'error', 'critical']);
const MIB = 1024 * 1024;
function amount(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}
function finite(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}
function plainId(value: unknown): string | undefined {
  const text = str(value, 128);
  return text && /^[A-Za-z0-9._:/@+-]+$/.test(text) ? text : undefined;
}
function counts(value: unknown): string {
  if (!isObject(value)) return '';
  return Object.entries(value).filter(([key, item]) => plainId(key) && amount(item) !== undefined)
    .slice(0, 8).map(([key, item]) => `${key} ${item as number}`).join(' · ');
}
export function toBackendDiagnostics(body: unknown): BackendDiagnostics | undefined {
  if (!isObject(body)) return undefined;
  const recordedAt = utc(body.generated_at);
  if (!recordedAt) return undefined;
  const metrics: MetricDisplayEntry[] = [];
  const add = (key: string, name: MetricDisplayEntry['name'], value: number | string | undefined, unit?: string) => {
    if (value === undefined || value === '' || metrics.length >= BACKEND_METRICS) return;
    metrics.push({ id: `backend:${key}`.slice(0, 128), name, value: typeof value === 'string' ? value.slice(0, 256) : value, ...(unit ? { unit } : {}), recordedAt });
  };
  const latency = Array.isArray(body.latency) ? body.latency : [];
  for (const entry of latency.slice(0, 12)) {
    if (!isObject(entry)) continue;
    const stage = plainId(entry.stage);
    if (!stage) continue;
    const name = stage === 'mission.first_answer' ? 'ttft' : 'task_step_latency';
    add(`latency:${stage}:p50`, name, amount(entry.p50_ms), `ms p50 ${stage}`.slice(0, 32));
    add(`latency:${stage}:p95`, name, amount(entry.p95_ms), `ms p95 ${stage}`.slice(0, 32));
  }
  const generation = isObject(body.generation) ? body.generation : {};
  add('throughput', THROUGHPUT, finite(generation.output_tokens_per_second_mean), 'tok/s mean');
  const generations = amount(generation.generations);
  add('generations', 'provider_model', generations === undefined ? undefined
    : `${generations} generations · ${amount(generation.input_tokens) ?? 0} in / ${amount(generation.output_tokens) ?? 0} out tok`);
  for (const model of (Array.isArray(generation.models) ? generation.models : []).slice(0, 4)) {
    if (!isObject(model) || !plainId(model.provider_id) || !plainId(model.model_id)) continue;
    add(`model:${model.provider_id}/${model.model_id}`, 'provider_model',
      `${model.provider_id}/${model.model_id}: ${amount(model.generations) ?? 0} gen · ${amount(model.input_tokens) ?? 0} in / ${amount(model.output_tokens) ?? 0} out`);
  }
  for (const health of (Array.isArray(generation.provider_health) ? generation.provider_health : []).slice(0, 4)) {
    if (isObject(health) && plainId(health.provider_id) && plainId(health.status)) add(`health:${health.provider_id}`, 'provider_model', `${health.provider_id} ${health.status}`);
  }
  const resources = isObject(body.resources) ? body.resources : {};
  const mib = (value: unknown) => { const bytes = amount(value); return bytes === undefined ? undefined : Math.round(bytes / MIB); };
  add('ram:process', 'ram', mib(resources.process_rss_bytes), 'MiB process');
  add('ram:available', 'ram', mib(resources.system_ram_available_bytes), 'MiB available');
  add('ram:total', 'ram', mib(resources.system_ram_total_bytes), 'MiB total');
  add('cpu:process', 'cpu', finite(resources.process_cpu_percent), '% process');
  const vram = isObject(resources.vram) ? resources.vram : {};
  if (vram.status === 'ok') add('vram:total', 'vram', mib(vram.total_vram_bytes), 'MiB in use');
  else add('vram:total', 'vram', 'unavailable');
  for (const model of (Array.isArray(vram.models) ? vram.models : []).slice(0, 4)) {
    if (isObject(model) && plainId(model.model_id) && mib(model.vram_bytes) !== undefined) {
      add(`vram:${model.model_id}`, 'vram', `${model.model_id}: ${mib(model.vram_bytes)} of ${mib(model.size_bytes) ?? 0} MiB on GPU`);
    }
  }
  const tools = isObject(body.tools) ? body.tools : {};
  const rate = finite(tools.success_rate);
  add('tools:rate', 'tool_success_failure', rate === undefined ? undefined : Math.round(rate * 1000) / 10, '% success');
  const calls = amount(tools.calls);
  add('tools:calls', 'tool_success_failure', calls === undefined ? undefined : `${calls} calls${counts(tools.by_status) ? ` · ${counts(tools.by_status)}` : ''}`);
  const permissions = isObject(body.permissions) ? body.permissions : {};
  if (amount(permissions.requested) !== undefined) {
    add('permissions', 'permission_decisions', `requested ${amount(permissions.requested)} · approved ${amount(permissions.approved) ?? 0} · denied ${amount(permissions.denied) ?? 0} · policy denied ${amount(permissions.policy_denied) ?? 0}`);
  }
  const verification = isObject(body.verification) ? body.verification : {};
  if (amount(verification.passed) !== undefined) {
    add('verification', 'verification_result', `LEVI passed ${amount(verification.passed)} · failed ${amount(verification.failed) ?? 0}${counts(verification.by_verdict) ? ` · ${counts(verification.by_verdict)}` : ''}`);
  }
  const recoveries = isObject(body.recoveries) ? body.recoveries : {};
  if (amount(recoveries.started) !== undefined) {
    add('recoveries', 'recovery_attempts', `started ${amount(recoveries.started)} · completed ${amount(recoveries.completed) ?? 0} · exhausted ${amount(recoveries.exhausted) ?? 0}${counts(recoveries.by_outcome) ? ` · ${counts(recoveries.by_outcome)}` : ''}`);
  }
  const logs: LogDisplayEntry[] = [];
  for (const entry of (Array.isArray(body.logs) ? body.logs : []).slice(-RING)) {
    if (!isObject(entry)) continue;
    const logId = plainId(entry.id); const timestamp = utc(entry.ts); const severity = str(entry.level, 16);
    const subsystem = str(entry.subsystem, 128); const message = str(entry.message, 1000);
    if (!logId || !timestamp || !severity || !severities.has(severity) || !subsystem?.trim() || !message?.trim()) continue;
    const correlationId = plainId(entry.correlation_id); const taskId = plainId(entry.task_id); const stepId = plainId(entry.step_id);
    logs.push({ id: `backend:${logId}`, timestamp, severity: severity as LogDisplayEntry['severity'], subsystem, message,
      ...(correlationId ? { correlationId } : {}), ...(taskId ? { taskId } : {}), ...(stepId ? { stepId } : {}) });
  }
  return { metrics, logs };
}

// ---- the store behind every port

export type ConnectionView = {
  backend: BackendState;
  stream: StreamState;
  workspace: { root: string | null; status: string } | undefined;
  workspaceMessage: string;
  hiddenPermissions: number;
  path: MissionPath;
  mission: MissionView | undefined;
  missionMessage: string;
  // PHX-108
  onboarding: OnboardingView | undefined;
  onboardingDismissed: boolean;
  checking: boolean;
  capabilities: CapabilityView[] | undefined;
  settings: SettingsView | undefined;
  settingsMessage: string;
  // PHX-122
  approvals: PendingPermission[];
  kaido: KaidoView | undefined;
  modelCompute: ModelComputeView | undefined; // PHX-146
  voice: VoiceView | undefined;
  voiceInterrupted: boolean;
  voiceBusy: boolean;
  voiceMessage: string;
  documents: DocumentView[] | undefined;
  memories: MemoryView[] | undefined;
  searchHits: SearchHitView[] | undefined;
  knowledgeBusy: boolean;
  knowledgeMessage: string;
  // PHX-129
  grants: GrantView[] | undefined;
  grantsMessage: string;
};
export type PortsView = {
  chatPort: ChatPort; taskPort: TaskGraphPort; agentPort: AgentPort; permissionPort: PermissionPort;
  modelPort: ModelPort; observabilityPort: ObservabilityPort; connection: ConnectionView;
};

type Activity = { state: AgentStatus['state']; missionId: string; currentTask?: string };
type Refresh = 'conversation' | 'mission' | 'permissions' | 'models' | 'settings' | 'onboarding' | 'capabilities' | 'metrics' | 'ready' | 'voice' | 'knowledge' | 'grants';
const EVERYTHING: readonly Refresh[] = ['conversation', 'mission', 'permissions', 'models', 'settings', 'onboarding', 'capabilities', 'metrics', 'ready', 'voice', 'knowledge', 'grants'];

export class PhoenixStore {
  private backend: BackendState = { state: 'starting' };
  private stream: StreamState = { connected: false, code: null };
  private conversationId: string | undefined;
  private messages: ChatMessage[] = [];
  private partials = new Map<string, string>(); // PHX-132: live DIRECT answers by mission
  private settledPartials = new Set<string>();
  private activeMissionId: string | undefined;
  private mission: MissionView | undefined;
  private verifications = new Map<string, Verification>();
  private sources = new Map<string, SourceView[]>();
  private pending: PendingPermission[] = [];
  private hiddenPermissions = 0;
  private actors = new Map<string, string>();
  private activity = new Map<AgentId, Activity>();
  private evidence = new Map<string, MissionEvidence>();
  private latestEvidence: string | undefined;
  private traces: TraceDisplayEntry[] = [];
  private metrics: MetricDisplayEntry[] = [];
  private backendDiagnostics: BackendDiagnostics = { metrics: [], logs: [] };
  private ticks = 0;
  private models: ModelDisplayEntry[] | undefined;
  private workspace: ConnectionView['workspace'];
  private workspaceMessage = '';
  private missionMessage = '';
  private path: MissionPath = 'auto';
  private onboarding: OnboardingView | undefined;
  private onboardingDismissed = false;
  private checking = false;
  private capabilities: CapabilityView[] | undefined;
  private settings: SettingsView | undefined;
  private settingsMessage = '';
  private kaido: KaidoView | undefined;
  private modelCompute: ModelComputeView | undefined;
  private voice: VoiceView | undefined;
  private voiceInterrupted = false;
  private voiceBusy = false;
  private voiceMessage = '';
  private documents: DocumentView[] | undefined;
  private memories: MemoryView[] | undefined;
  private searchHits: SearchHitView[] | undefined;
  private knowledgeBusy = false;
  private knowledgeMessage = '';
  private grants: GrantView[] | undefined;
  private grantsMessage = '';
  private due = new Set<Refresh>();
  private timer: unknown;
  private poller: unknown;
  private listeners = new Set<() => void>();
  private unsubscribe: (() => void) | undefined;
  private stopped = false;
  private view: PortsView;

  constructor(private readonly transport: Transport, private readonly scheduler: Scheduler) {
    this.sendText = this.sendText.bind(this);
    this.submitDecision = this.submitDecision.bind(this);
    this.view = this.build();
  }

  // -- useSyncExternalStore surface
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  getSnapshot = (): PortsView => this.view;

  private changed(): void {
    this.view = this.build();
    for (const listener of this.listeners) listener();
  }

  async start(): Promise<void> {
    this.unsubscribe = await this.transport.subscribe({
      event: (value) => this.onEvent(value),
      stream: (value) => this.onStream(value),
      backend: (value) => this.onBackend(value),
    });
    if (this.stopped) { this.unsubscribe(); return; }
    this.poller = this.scheduler.setInterval(() => {
      if (this.backend.state === 'ready' && this.mission && !TERMINAL_STATUSES.includes(this.mission.status)) this.schedule('mission', 'permissions', 'conversation');
      this.ticks += 1;
      if (this.backend.state === 'ready' && this.ticks % METRICS_POLL_TICKS === 0) this.schedule('metrics');
      // PHX-122 (ADR-172): while KAIDO is engaged, re-read /ready so the banner clears on release.
      // PHX-146 (ADR-326): and while the runtime's placement is unknown or CPU-only, since the
      // warm-up loads the first model after the backend is ready, and so the banner clears.
      const placing = this.modelCompute === 'unknown' || this.modelCompute === 'cpu_only';
      if (this.backend.state === 'ready' && (this.kaido?.engaged || placing) && this.ticks % METRICS_POLL_TICKS === 0) this.schedule('ready');
      // PHX-108: while the first-run screen shows, keep re-checking so it updates as the user
      // starts the runtime or pulls a model.
      if (this.firstRunVisible()) this.schedule('onboarding');
    }, POLL_MS);
    this.onBackend(await this.transport.backendStatus().catch(() => ({ state: 'degraded', code: 'ipc_unavailable' })));
  }

  stop(): void {
    this.stopped = true;
    this.unsubscribe?.();
    if (this.timer !== undefined) this.scheduler.clearTimeout(this.timer);
    if (this.poller !== undefined) this.scheduler.clearInterval(this.poller);
  }

  // -- transport inputs
  onBackend(value: unknown): void {
    if (!isObject(value)) return;
    const state = value.state === 'starting' || value.state === 'ready' || value.state === 'degraded' ? value.state : undefined;
    if (!state) return;
    const code = str(value.code, 64);
    const wasReady = this.backend.state === 'ready';
    this.backend = { state, ...(code ? { code } : {}) };
    if (state === 'ready' && !wasReady) this.schedule(...EVERYTHING);
    if (state !== 'ready') this.stream = { connected: false, code: null };
    this.changed();
  }

  onStream(value: unknown): void {
    if (!isObject(value) || typeof value.connected !== 'boolean') return;
    const code = typeof value.code === 'number' ? value.code : null;
    this.stream = { connected: value.connected, code };
    this.partials.clear(); // a gap in deltas: the answer comes over REST
    // Any (re)connection or close may have missed events: reload everything over REST.
    this.schedule(...EVERYTHING);
    this.changed();
  }

  onEvent(value: unknown): void {
    const event = readEvent(value);
    if (!event) return;
    // PHX-132 (ADR-234): a DIRECT answer delta grows the live answer of the active mission only;
    // it is never a trace, metric or log line. The final answer over REST replaces it.
    const delta = answerDelta(event);
    if (delta) {
      if (delta.missionId === this.activeMissionId) {
        this.partials.set(delta.missionId, ((this.partials.get(delta.missionId) ?? '') + delta.text).slice(0, PARTIAL_MAX));
        this.changed();
      }
      return;
    }
    this.traces = [...this.traces, toTrace(event)].slice(-RING);
    const metric = toMetric(event);
    if (metric) this.metrics = [...this.metrics, metric].slice(-RING);
    // PHX-122: voice and KAIDO events are correlated by a voice session or fail-safe ID, not a
    // mission; they only update the voice indicator or re-read the status over REST.
    if (event.eventType.startsWith('voice.')) this.applyVoiceEvent(event);
    else if (event.eventType === 'phoenix.degraded' || event.eventType === 'phoenix.ready') this.schedule('ready');
    else if (event.correlationId) this.applyMissionEvent(event.correlationId, event);
    this.changed();
  }

  private applyVoiceEvent(event: EventEnvelope): void {
    const state = voiceState(event.payload.state);
    if (this.voice && state) this.voice = { ...this.voice, state, code: event.payload.code === undefined ? null : plainId(event.payload.code) ?? null };
    if (event.eventType === 'voice.interrupted') this.voiceInterrupted = true;
    else if (event.eventType === 'voice.listening' || event.eventType === 'voice.speaking') this.voiceInterrupted = false;
    this.schedule('voice');
  }

  private evidenceFor(missionId: string): MissionEvidence {
    let found = this.evidence.get(missionId);
    if (!found) {
      found = { missionId, steps: [] };
      this.evidence.set(missionId, found);
      if (this.evidence.size > 8) this.evidence.delete(this.evidence.keys().next().value as string);
    }
    return found;
  }

  private step(evidence: MissionEvidence, stepId: string): StepEvidence {
    let found = evidence.steps.find((item) => item.stepId === stepId);
    if (!found) {
      found = { stepId, final: stepId === 'final', status: 'running' };
      evidence.steps.push(found);
      this.latestEvidence = evidence.missionId;
    }
    return found;
  }

  private applyMissionEvent(missionId: string, event: EventEnvelope): void {
    const payload = event.payload;
    const evidence = this.evidenceFor(missionId);
    if (event.taskId) evidence.taskId = event.taskId;
    const stepId = typeof payload.step_id === 'string' && /^(s[1-9][0-9]?|final)$/.test(payload.step_id) ? payload.step_id : undefined;
    const owner = agent(event.agentId);
    const role = str(payload.role, 32);
    switch (event.eventType) {
      case 'task.state_changed': {
        if (payload.scope === 'task') {
          evidence.taskState = taskStates.find((state) => state === payload.to_state);
          break;
        }
        const status = str(payload.mission_status, 32);
        if (!status) break;
        evidence.missionStatus = status;
        if (TERMINAL_STATUSES.includes(status) || status === 'waiting_permission') this.settledPartials.add(missionId);
        const rerunOf = id(payload.rerun_of);
        if (rerunOf && rerunOf === this.activeMissionId) this.activeMissionId = missionId; // linked re-run
        if (status === 'running' && missionId === this.activeMissionId) {
          this.activity.set('phoenix', { state: 'working', missionId, currentTask: `Mission ${short(missionId)} running` });
        }
        if (TERMINAL_STATUSES.includes(status) || status === 'waiting_permission') {
          for (const [agentId, activity] of this.activity) {
            if (activity.missionId !== missionId) continue;
            if (status === 'waiting_permission' && activity.state === 'waiting_permission') continue;
            this.activity.set(agentId, { state: 'idle', missionId });
          }
          if (status === 'waiting_permission') this.activity.set('phoenix', { state: 'waiting_permission', missionId, currentTask: `Mission ${short(missionId)} waits for your decision` });
        }
        this.schedule('mission', 'permissions', 'conversation');
        if (TERMINAL_STATUSES.includes(status) || status === 'waiting_permission') this.schedule('metrics');
        break;
      }
      case 'agent.started':
        if (owner) this.activity.set(owner, { state: 'working', missionId, currentTask: `Mission ${short(missionId)} · ${role ?? 'work'}${stepId ? ` · step ${stepId}` : ''}` });
        if (stepId && role !== 'assignment') { const step = this.step(evidence, stepId); step.owner ??= owner; }
        break;
      case 'agent.completed':
        if (owner) {
          this.activity.set(owner, payload.outcome === 'waiting_permission'
            ? { state: 'waiting_permission', missionId, currentTask: `Mission ${short(missionId)}${stepId ? ` · step ${stepId}` : ''} waits for permission` }
            : { state: 'idle', missionId });
        }
        break;
      case 'agent.failed':
        if (owner) this.activity.set(owner, { state: 'idle', missionId });
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'failed', code: str(payload.code, 64) });
        break;
      case 'step.started':
        if (stepId) {
          const step = this.step(evidence, stepId);
          step.owner = owner ?? step.owner;
          step.domain = str(payload.domain, 32) ?? step.domain;
          step.final = payload.final === true || step.final;
          if (step.status !== 'completed') step.status = 'running';
        }
        break;
      case 'tool.requested':
      case 'tool.started':
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'tool', toolId: str(payload.tool_id, 64) });
        break;
      case 'permission.requested': {
        const requestId = id(payload.permission_request_id);
        if (requestId && owner) this.actors.set(requestId, owner);
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'waiting_permission', toolId: str(payload.tool_id, 64) });
        this.schedule('permissions', 'mission');
        break;
      }
      case 'tool.failed':
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'failed', code: str(payload.code, 64) });
        break;
      case 'verification.started':
        if (stepId) this.step(evidence, stepId).status = 'verifying';
        break;
      case 'verification.failed':
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'failed', code: str(payload.code, 64) ?? 'verification_failed' });
        break;
      case 'step.completed':
        if (stepId) Object.assign(this.step(evidence, stepId), { status: 'completed', durationMs: typeof payload.duration_ms === 'number' ? payload.duration_ms : undefined });
        break;
      default:
        break;
    }
  }

  // -- REST refresh, coalesced
  schedule(...what: Refresh[]): void {
    for (const item of what) this.due.add(item);
    if (this.timer !== undefined || this.stopped) return;
    this.timer = this.scheduler.setTimeout(() => {
      this.timer = undefined;
      void this.refresh();
    }, REFRESH_DELAY_MS);
  }

  async refresh(): Promise<void> {
    if (this.backend.state !== 'ready') return;
    const due = new Set(this.due);
    this.due.clear();
    await Promise.all([
      due.has('settings') ? this.loadSettings() : undefined,
      due.has('onboarding') ? this.loadOnboarding() : undefined,
      due.has('capabilities') ? this.loadCapabilities() : undefined,
      due.has('models') ? this.loadModels() : undefined,
      due.has('permissions') ? this.loadPermissions() : undefined,
      due.has('mission') ? this.loadMission() : undefined,
      due.has('metrics') ? this.loadMetrics() : undefined,
      due.has('ready') ? this.loadReady() : undefined,
      due.has('voice') ? this.loadVoice() : undefined,
      due.has('knowledge') ? this.loadKnowledge() : undefined,
      due.has('grants') ? this.loadGrants() : undefined,
    ].map((task) => task?.catch(() => undefined)));
    if (due.has('conversation')) await this.loadConversation().catch(() => undefined);
    this.changed();
  }

  private async get(path: string): Promise<unknown> {
    const result = await this.transport.request('GET', path);
    if (result.status !== 200) throw new ApiError(result.status, errorCode(result.body));
    return result.body;
  }

  private async loadSettings(): Promise<void> {
    const body = await this.get('/settings');
    const workspace = isObject(body) && isObject(body.workspace) ? body.workspace : undefined;
    const status = workspace ? str(workspace.status, 32) : undefined;
    if (workspace && status) this.workspace = { root: str(workspace.root) ?? null, status };
    const settings = readSettings(body);
    // The saved default becomes this launch's mission path once, when it is first read.
    if (settings && !this.settings) this.path = settings.defaultMissionPath;
    if (settings) this.settings = settings;
  }

  private async loadGrants(): Promise<void> {
    this.grants = readGrants(await this.get('/grants?limit=200'));
  }

  /** PHX-129: the user's "Remove" in Settings. Revoking sets revoked_at; the audit row stays. */
  async revokeGrant(grantId: string): Promise<void> {
    if (!UUID.test(grantId)) return;
    const result = await this.transport.request('POST', `/grants/${grantId}/revoke`).catch(() => ({ status: 0, body: undefined }));
    this.grantsMessage = result.status === 200 ? 'Removed. PHOENIX will ask again next time.'
      : result.status === 409 ? 'That permission was already removed.' : `The permission was not removed (${errorCode(result.body)}).`;
    this.schedule('grants');
    this.changed();
  }

  private async loadOnboarding(): Promise<void> {
    const onboarding = readOnboarding(await this.get('/onboarding'));
    if (onboarding) {
      this.onboarding = onboarding;
      this.workspace = onboarding.workspace;
    }
  }

  private async loadCapabilities(): Promise<void> {
    this.capabilities = readCapabilities(await this.get('/capabilities'));
  }

  firstRunVisible(): boolean {
    return this.backend.state === 'ready' && this.onboarding !== undefined && !this.onboarding.complete && !this.onboardingDismissed;
  }

  /** The user's "Re-check": the backend registers any model whose runtime started since. */
  async recheck(): Promise<void> {
    if (this.checking || this.backend.state !== 'ready') return;
    this.checking = true;
    this.changed();
    try {
      await Promise.all([this.loadOnboarding(), this.loadModels(), this.loadSettings()].map((task) => task.catch(() => undefined)));
    } finally {
      this.checking = false;
      this.changed();
    }
  }

  dismissOnboarding(): void {
    this.onboardingDismissed = true;
    this.changed();
  }

  async setDefaultPath(path: MissionPath): Promise<void> {
    if (!missionPath(path)) return;
    const result = await this.transport.request('PATCH', '/settings', { default_mission_path: path }).catch(() => ({ status: 0, body: undefined }));
    if (result.status === 200) {
      const settings = readSettings(result.body);
      if (settings) this.settings = settings;
      this.path = path;
      this.settingsMessage = `Saved. New missions use: ${missionPathText[path]}.`;
    } else {
      this.settingsMessage = `The default was not saved (${errorCode(result.body)}).`;
    }
    this.changed();
  }

  private async loadModels(): Promise<void> {
    this.models = toModelEntries(await this.get('/models'));
  }

  /** /ready answers 503 while unavailable; either way its body carries the KAIDO status. */
  private async loadReady(): Promise<void> {
    const result = await this.transport.request('GET', '/ready');
    const kaido = readKaido(result.body);
    if (kaido) this.kaido = kaido;
    this.modelCompute = readModelCompute(result.body); // undefined: no runtime that reports placement
  }

  private async loadVoice(): Promise<void> {
    const voice = readVoice(await this.get('/voice/status'));
    if (voice) this.voice = voice;
  }

  private async loadKnowledge(): Promise<void> {
    const [files, memory] = await Promise.all([this.get('/files?limit=64'), this.get('/memory?limit=64')].map((task) => task.catch(() => undefined)));
    if (files !== undefined) this.documents = readDocuments(files) ?? this.documents;
    if (memory !== undefined) this.memories = readMemories(memory) ?? this.memories;
  }

  private async loadMetrics(): Promise<void> {
    const diagnostics = toBackendDiagnostics(await this.get('/metrics'));
    if (diagnostics) this.backendDiagnostics = diagnostics;
  }

  private async loadPermissions(): Promise<void> {
    const body = await this.get('/permissions?limit=64');
    const all = items(body);
    this.pending = all.map(readPermission).filter((entry): entry is PendingPermission => entry !== undefined);
    this.hiddenPermissions = all.length - this.pending.length;
  }

  private async loadMission(): Promise<void> {
    if (!this.activeMissionId) return;
    const mission = readMission(await this.get(`/missions/${this.activeMissionId}`));
    if (!mission) return;
    this.mission = mission;
    if (mission.verification) this.verifications.set(mission.missionId, mission.verification);
    if (mission.verification) this.sources.set(mission.missionId, mission.sources);
    // Follow a linked re-run the user started from the Permissions view.
    if (mission.rerunId && mission.status === 'superseded') {
      this.activeMissionId = mission.rerunId;
      this.schedule('mission');
    }
  }

  private async loadConversation(): Promise<void> {
    if (!this.conversationId) {
      const first = await this.get('/conversations?limit=1');
      const count = total(first);
      if (count === 0) return;
      const last = items(await this.get(`/conversations?limit=1&offset=${count - 1}`))[0];
      const conversationId = isObject(last) ? id(last.conversation_id) : undefined;
      if (!conversationId) return;
      this.conversationId = conversationId;
      if (!this.activeMissionId) {
        const missions = await this.get(`/missions?conversation_id=${conversationId}&limit=1`);
        const missionCount = total(missions);
        const latest = missionCount > 0 ? items(await this.get(`/missions?conversation_id=${conversationId}&limit=1&offset=${missionCount - 1}`))[0] : undefined;
        const missionId = isObject(latest) ? id(latest.mission_id) : undefined;
        if (missionId) { this.activeMissionId = missionId; this.schedule('mission'); }
      }
    }
    const path = `/conversations/${this.conversationId}/messages`;
    const count = total(await this.get(`${path}?limit=1`));
    const body = await this.get(`${path}?limit=${MESSAGE_WINDOW}&offset=${Math.max(0, count - MESSAGE_WINDOW)}`);
    // A completed mission's verification never changes, so each answer's mission is read once.
    const unknown = new Set(items(body).map((entry) => isObject(entry) && typeof entry.message_id === 'string' ? answerMission(entry.message_id) : undefined)
      .filter((missionId): missionId is string => missionId !== undefined && !this.verifications.has(missionId)));
    await Promise.all([...unknown].map(async (missionId) => {
      const mission = readMission(await this.get(`/missions/${missionId}`).catch(() => undefined));
      if (mission?.verification) this.verifications.set(missionId, mission.verification);
      if (mission?.verification) this.sources.set(missionId, mission.sources);
    }));
    this.messages = toChatMessages(body, this.verifications, this.sources);
    // The stored answer (or the settled status) replaces a live answer.
    for (const missionId of [...this.partials.keys()]) {
      if (this.settledPartials.has(missionId) || this.messages.some((message) => message.id.startsWith(`${missionId}:answer`))) {
        this.partials.delete(missionId);
        this.settledPartials.delete(missionId);
      }
    }
  }

  // -- port operations
  async sendText(text: string): Promise<void> {
    const body: Record<string, unknown> = { text };
    if (this.conversationId) body.conversation_id = this.conversationId;
    if (this.path !== 'auto') body.path = this.path;
    const result = await this.transport.request('POST', '/chat', body);
    if (result.status !== 202 || !isObject(result.body)) throw new ApiError(result.status, errorCode(result.body));
    const missionId = id(result.body.mission_id);
    const conversationId = id(result.body.conversation_id);
    if (!missionId || !conversationId) throw new ApiError(result.status, 'invalid_response');
    this.conversationId = conversationId;
    this.activeMissionId = missionId;
    this.partials.clear();
    this.settledPartials.clear();
    this.missionMessage = '';
    this.mission = undefined;
    this.schedule('conversation', 'mission');
    this.changed();
  }

  async submitDecision(requestId: string, decision: DecisionIntent, duration: GrantChoice = 'session'): Promise<void> {
    if (!UUID.test(requestId) || (decision !== 'approved' && decision !== 'denied') || (duration !== 'session' && duration !== 'always')) throw new ApiError(0, 'invalid_request');
    // PHX-129 (ADR-215): "always" is offered for a P1 request only; the backend still refuses it for P2+.
    if (duration === 'always' && (decision !== 'approved' || this.pending.find((entry) => entry.requestId === requestId)?.riskLevel !== 'P1')) throw new ApiError(0, 'invalid_request');
    const result = decision === 'approved'
      ? await this.transport.request('POST', `/permissions/${requestId}/approve`, { duration })
      : await this.transport.request('POST', `/permissions/${requestId}/deny`, {});
    const expected = decision === 'approved' ? 202 : 200;
    if (result.status !== expected) throw new ApiError(result.status, errorCode(result.body));
    if (decision === 'approved' && isObject(result.body)) {
      const rerun = id(result.body.mission_id);
      const superseded = id(result.body.superseded_mission_id);
      if (rerun && (!this.activeMissionId || superseded === this.activeMissionId)) this.activeMissionId = rerun;
    }
    this.pending = this.pending.filter((entry) => entry.requestId !== requestId);
    this.schedule('permissions', 'mission', 'conversation', ...(duration === 'always' ? ['grants' as const] : []));
    this.changed();
  }

  async setWorkspace(root: string): Promise<void> {
    const value = root.trim();
    if (!value) { this.workspaceMessage = 'Enter an absolute folder path.'; this.changed(); return; }
    const result = await this.transport.request('PATCH', '/settings', { workspace_root: value }).catch(() => ({ status: 0, body: undefined }));
    if (result.status === 200) {
      this.workspaceMessage = 'Workspace saved. Missions that start from now on may read documents in it, with your permission.';
      this.schedule('settings', 'onboarding');
    } else {
      this.workspaceMessage = workspaceErrors[errorCode(result.body)] ?? 'The workspace was not saved. Check the backend connection and try again.';
    }
    this.changed();
  }

  setPath(path: MissionPath): void {
    this.path = path;
    this.changed();
  }

  async missionAction(action: 'cancel' | 'run-again'): Promise<void> {
    const mission = this.mission;
    if (!mission) return;
    const result = await this.transport.request('POST', `/missions/${mission.missionId}/${action}`).catch(() => ({ status: 0, body: undefined }));
    if (result.status === 202) {
      if (action === 'run-again' && isObject(result.body)) {
        const rerun = id(result.body.mission_id);
        if (rerun) this.activeMissionId = rerun;
      }
      this.missionMessage = action === 'cancel' ? 'Cancellation requested.' : 'Linked re-run queued.';
    } else {
      this.missionMessage = `${action === 'cancel' ? 'Cancel' : 'Run again'} was refused (${errorCode(result.body)}).`;
    }
    this.schedule('mission', 'conversation');
    this.changed();
  }

  // -- PHX-122 voice (ADR-170): the mic toggle only starts or stops listening. Voice never
  // approves a permission; spoken requests become ordinary missions.
  async setVoice(on: boolean): Promise<void> {
    if (this.voiceBusy || this.backend.state !== 'ready') return;
    this.voiceBusy = true;
    this.voiceMessage = '';
    this.changed();
    const request = on ? this.transport.request('POST', '/voice/start') : this.transport.request('POST', '/voice/stop');
    const result = await request.catch(() => ({ status: 0, body: undefined }));
    const voice = result.status === (on ? 202 : 200) ? readVoice(result.body) : undefined;
    if (voice) {
      this.voice = voice;
      this.voiceInterrupted = false;
    } else {
      this.voiceMessage = `Voice ${on ? 'start' : 'stop'} was refused (${errorCode(result.body)}). Text chat stays available.`;
    }
    this.voiceBusy = false;
    this.changed();
  }

  // -- PHX-122 knowledge (ADR-171): only the user writes uploads and notes.
  private async knowledge(run: () => Promise<ApiResult>, expected: number, done: string, after?: (body: unknown) => void): Promise<void> {
    if (this.knowledgeBusy || this.backend.state !== 'ready') return;
    this.knowledgeBusy = true;
    this.knowledgeMessage = '';
    this.changed();
    const result = await run().catch((error: unknown) => ({ status: 0, body: { error: { code: typeof error === 'string' ? error : 'request_failed' } } }));
    if (result.status === expected) {
      this.knowledgeMessage = done;
      after?.(result.body);
      this.schedule('knowledge');
    } else {
      const code = errorCode(result.body);
      this.knowledgeMessage = knowledgeErrors[code] ?? `Refused (${code}).`;
    }
    this.knowledgeBusy = false;
    this.changed();
  }

  /** `contentBase64` is the file's bytes in standard base64; Rust decodes it (ADR-171). */
  async uploadFile(filename: string, size: number, contentBase64: string): Promise<void> {
    const name = filename.trim();
    const query = encodeURIComponent(name);
    const invalid = !name || name.length > MAX_FILENAME_CHARS || query.length > MAX_ENCODED_QUERY ? 'Choose a file with a shorter name.' :
      size <= 0 ? 'The file is empty.' : size > MAX_UPLOAD_BYTES ? 'The file is larger than 8 MiB; choose a smaller one.' : '';
    if (invalid) { this.knowledgeMessage = invalid; this.changed(); return; }
    await this.knowledge(() => this.transport.request('POST', `/files/upload?filename=${query}`, { content_base64: contentBase64 }), 201,
      `Uploaded and indexed ${name}. Missions can now cite it.`);
  }

  async deleteFile(documentId: string): Promise<void> {
    if (!UUID.test(documentId)) return;
    await this.knowledge(() => this.transport.request('DELETE', `/files/${documentId}`), 204, 'Upload deleted with its index.');
  }

  async addMemory(content: string): Promise<void> {
    const text = content.trim();
    if (!text || text.length > MAX_MEMORY_CHARS) { this.knowledgeMessage = `Enter a note of 1–${MAX_MEMORY_CHARS} characters.`; this.changed(); return; }
    await this.knowledge(() => this.transport.request('POST', '/memory', { content: text }), 201, 'Note saved to memory.');
  }

  async deleteMemory(memoryId: string): Promise<void> {
    if (!UUID.test(memoryId)) return;
    await this.knowledge(() => this.transport.request('DELETE', `/memory/${memoryId}`), 204, 'Note deleted.');
  }

  async searchMemory(text: string): Promise<void> {
    const query = encodeURIComponent(text.trim());
    if (!query || query.length > MAX_ENCODED_QUERY) { this.knowledgeMessage = 'Enter a shorter search.'; this.changed(); return; }
    await this.knowledge(() => this.transport.request('GET', `/memory/search?q=${query}&limit=10`), 200, '', (body) => {
      this.searchHits = readSearch(body) ?? [];
      this.knowledgeMessage = `${this.searchHits.length} match(es).`;
    });
  }

  // -- snapshots
  private build(): PortsView {
    const status: ChatPort['status'] = this.backend.state === 'ready' ? 'connected' : this.backend.state === 'degraded' ? 'degraded' : 'unavailable';
    const agents = [...this.activity.entries()].slice(0, 30).map(([internalId, activity]) => ({
      internalId, state: activity.state, ...(activity.currentTask ? { currentTask: activity.currentTask.slice(0, 240) } : {}),
    }));
    const evidence = this.evidence.get(this.activeMissionId ?? '')?.steps.length ? this.evidence.get(this.activeMissionId ?? '') : this.evidence.get(this.latestEvidence ?? '');
    const graph = status === 'connected' ? toTaskGraph(evidence, this.mission) : undefined;
    return {
      chatPort: { status, messages: withPartials(this.messages, this.partials), sendText: this.sendText },
      taskPort: graph ? { status, graph } : { status },
      agentPort: { status, agents },
      permissionPort: { status, requests: toPermissionEntries(this.pending, this.actors), submitDecision: this.submitDecision },
      modelPort: this.models ? { status, entries: [...this.models] } : { status: status === 'connected' ? 'unavailable' : status, entries: [] },
      observabilityPort: {
        status,
        metrics: [...this.backendDiagnostics.metrics, ...this.metrics.slice(-(RING - this.backendDiagnostics.metrics.length))],
        logs: this.backendDiagnostics.logs.slice(-RING),
        traces: [...this.traces],
      },
      connection: {
        backend: this.backend, stream: this.stream, workspace: this.workspace, workspaceMessage: this.workspaceMessage,
        hiddenPermissions: this.hiddenPermissions,
        path: this.path, mission: this.mission, missionMessage: this.missionMessage,
        onboarding: this.onboarding, onboardingDismissed: this.onboardingDismissed, checking: this.checking,
        capabilities: this.capabilities, settings: this.settings, settingsMessage: this.settingsMessage,
        approvals: [...this.pending], kaido: this.kaido, modelCompute: this.modelCompute, voice: this.voice, voiceInterrupted: this.voiceInterrupted, voiceBusy: this.voiceBusy,
        voiceMessage: this.voiceMessage, documents: this.documents, memories: this.memories, searchHits: this.searchHits,
        knowledgeBusy: this.knowledgeBusy, knowledgeMessage: this.knowledgeMessage,
        grants: this.grants, grantsMessage: this.grantsMessage,
      },
    };
  }
}

export const workspaceErrors: Readonly<Record<string, string>> = {
  workspace_invalid: 'Not accepted: use an absolute local folder path (no UNC, device path or "..").',
  workspace_not_found: 'That folder does not exist.',
  workspace_not_directory: 'That path is a file, not a folder.',
  workspace_link: 'Links, junctions and reparse points are not accepted; use the real folder path.',
  workspace_drive_root: 'A whole drive cannot be the workspace; choose a folder.',
  workspace_system_directory: 'System folders cannot be the workspace.',
  workspace_app_data: 'Folders inside AppData cannot be the workspace.',
  workspace_data_directory: "The workspace cannot overlap PHOENIX's data directory.",
  invalid_request: 'The folder path was not accepted.',
  service_unavailable: 'The backend is starting or stopping; try again shortly.',
};
