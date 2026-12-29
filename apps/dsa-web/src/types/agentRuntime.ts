export const externalAgentNames = {
  codex_cli: 'Codex',
  dsh_cli: 'DeepSeek Harness (dsh)',
  claude_code_cli: 'Claude Code',
  opencode_cli: 'OpenCode',
} as const;

export type AgentBackend = 'litellm' | keyof typeof externalAgentNames;
export type AgentMode = 'single' | 'quick' | 'standard' | 'full' | 'specialist';
export type AgentRole = 'technical' | 'intel' | 'risk' | 'decision' | 'specialist';

export interface AgentRuntime {
  backend?: AgentBackend;
  mode?: AgentMode;
  role_backends?: Partial<Record<AgentRole, AgentBackend>>;
}

export function isAgentBackend(value: unknown): value is AgentBackend {
  return value === 'litellm' || (typeof value === 'string' && Object.hasOwn(externalAgentNames, value));
}

export function usesExternalAgent(backend?: string, roles?: AgentRuntime['role_backends']): boolean {
  return [backend, ...Object.values(roles ?? {})].some((id) => isAgentBackend(id) && id !== 'litellm');
}

export function agentLabel(backend: string, fallback: string): string {
  return isAgentBackend(backend) && backend !== 'litellm' ? externalAgentNames[backend] : fallback;
}
