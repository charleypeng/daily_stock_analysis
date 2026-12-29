import { Bot, ChevronDown, Network, RotateCcw, UsersRound } from 'lucide-react';
import { agentLabels, stageName } from '../../locales/agentRuntime';
import { Popover } from 'radix-ui';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { AgentStatusResponse } from '../../api/agent';
import {
  agentLabel, isAgentBackend, usesExternalAgent, type AgentMode, type AgentRole, type AgentRuntime,
} from '../../types/agentRuntime';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup,
  DropdownMenuRadioItem, DropdownMenuTrigger,
} from '../ui/dropdown-menu';

const modes = ['single', 'quick', 'standard', 'full', 'specialist'] as const;
function rolesFor(mode: AgentMode, debateEnabled?: boolean): AgentRole[] {
  if (mode === 'single') return [];
  const roles: AgentRole[] = ['technical'];
  if (mode !== 'quick') roles.push('intel');
  if (mode === 'specialist') roles.push('specialist');
  if (mode === 'full' || mode === 'specialist' || debateEnabled) roles.push('risk');
  return [...roles, 'decision'];
}

const trigger = 'inline-flex h-8 min-w-0 items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 text-xs font-medium text-foreground hover:bg-accent focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-60';

interface Props {
  status: AgentStatusResponse;
  value: AgentRuntime;
  onChange: (value: AgentRuntime) => void;
  disabled: boolean;
}

export function AgentRuntimePicker({ status, value, onChange, disabled }: Props) {
  const { language, t } = useUiLanguage();
  const l = agentLabels[language];
  const options = status.options?.filter((option) => isAgentBackend(option.backend)) ?? [];
  const backend = value.backend ?? status.backend;
  const mode = value.mode ?? status.mode ?? 'single';
  const overrides = value.role_backends ?? {};
  const count = Object.keys(overrides).length;
  const roles = rolesFor(mode, status.debateEnabled);
  const roleLabel = (role: AgentRole) => role === 'specialist' ? l.expert : stageName(role, language);
  const name = (id: string) => agentLabel(id, id === 'litellm' ? t('chat.defaultBackendBadge') : id);
  const external = usesExternalAgent(backend, overrides);

  function chooseMode(next: string) {
    const selected = modes.find((key) => key === next);
    if (!selected) return;
    const active = rolesFor(selected, status.debateEnabled);
    const kept = Object.fromEntries(Object.entries(overrides).filter(([key]) => active.some((role) => role === key)));
    onChange({ backend: value.backend, mode: selected, role_backends: Object.keys(kept).length ? kept : undefined });
  }

  function assign(role: AgentRole, id: string) {
    const next = { ...overrides };
    if (isAgentBackend(id)) next[role] = id;
    else delete next[role];
    onChange({ ...value, role_backends: Object.keys(next).length ? next : undefined });
  }

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <DropdownMenu>
          <DropdownMenuTrigger disabled={disabled} className={trigger} aria-label={`${l.backend} · ${name(backend)}`}>
            <Bot className="size-4 text-primary" />
            <span className="max-w-32 truncate sm:max-w-none">{name(backend)}</span>
            <ChevronDown className="size-3 text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="min-w-56">
            <DropdownMenuLabel>{l.backend}</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={backend} onValueChange={(id) => {
              if (isAgentBackend(id)) onChange({ ...value, backend: id });
            }}>
              {options.map((option) => (
                <DropdownMenuRadioItem key={option.backend} value={option.backend} disabled={!option.available}>
                  {name(option.backend)}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {!option.available ? l.unavailable : option.backend === status.backend ? l.default : ''}
                  </span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        <DropdownMenu>
          <DropdownMenuTrigger disabled={disabled} className={trigger} aria-label={`${l.mode} · ${l[mode]}`}>
            <UsersRound className="size-4 text-primary" />{l[mode]}<ChevronDown className="size-3 text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="max-w-[calc(100vw-1.5rem)]">
            <DropdownMenuLabel>{l.mode}</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={mode} onValueChange={chooseMode}>
              {modes.filter((id) => id !== 'single' || status.singleAllowed !== false).map((id) => (
                <DropdownMenuRadioItem key={id} value={id} className="flex-col items-start gap-0.5">
                  {l[id]}
                  <span className="text-xs text-muted-foreground">
                    {id === 'single' ? l.one : rolesFor(id, status.debateEnabled).map(roleLabel).join(' · ')}
                  </span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        {roles.length > 0 && (
          <Popover.Root>
            <Popover.Trigger className={trigger} disabled={disabled} aria-label={l.roles}>
              <Network className="size-4 text-primary" /><span className="max-sm:sr-only">{l.roles}</span>
              {count > 0 && <span className="font-mono text-primary">{count}</span>}
            </Popover.Trigger>
            <Popover.Portal>
              <Popover.Content aria-label={l.roles} sideOffset={6} collisionPadding={10}
                className="z-[110] max-h-(--radix-popover-content-available-height) w-80 max-w-[calc(100vw-1.5rem)] space-y-3 overflow-auto rounded-xl border border-border bg-popover p-4 text-popover-foreground shadow-lg">
                <div className="flex items-center justify-between">
                  <strong className="text-sm">{l.roles}</strong>
                  <span className="text-xs text-muted-foreground">{l.limit} {status.cliConcurrency}</span>
                </div>
                {roles.map((role) => (
                  <label key={role} className="flex items-center justify-between gap-2 text-sm">
                    {roleLabel(role)}
                    <select aria-label={roleLabel(role)} className="h-8 w-44 rounded-md border border-border bg-card px-2 text-xs"
                      value={overrides[role] ?? ''} onChange={(event) => assign(role, event.target.value)} disabled={disabled}>
                      <option value="">{l.inherit}</option>
                      {options.map((option) => (
                        <option key={option.backend} value={option.backend} disabled={!option.available}>
                          {name(option.backend)}{option.available ? '' : ' · ' + l.unavailable}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
        )}
        {(value.backend || value.mode || count > 0) && (
          <button type="button" className="rounded-lg p-2 text-muted-foreground hover:bg-accent hover:text-foreground"
            disabled={disabled} onClick={() => onChange({})} aria-label={l.reset} title={l.reset}>
            <RotateCcw className="size-3.5" />
          </button>
        )}
      </div>
      {external && <p className="text-xs leading-5 text-muted-foreground">{l.shared}</p>}
    </div>
  );
}
