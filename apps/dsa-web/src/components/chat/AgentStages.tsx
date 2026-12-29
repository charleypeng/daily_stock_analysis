import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { agentFailureHint, compactAgentName, stageName, stageSucceeded } from '../../locales/agentRuntime';
import type { ProgressStep } from '../../stores/agentChatStore';
import { cn } from '../../utils/cn';

/** Show business stages only. The synthetic single-agent loop has no role. */
export function AgentStages({ steps }: { steps?: ProgressStep[] }) {
  const { language } = useUiLanguage();
  const stages = new Map<string, ProgressStep>();
  for (const event of steps ?? []) {
    if (event.stage && event.backend && (event.type === 'stage_start' || event.type === 'stage_done')) {
      stages.set(event.stage, event);
    }
  }
  if (!stages.size) return null;

  return (
    <ul className="my-2 grid grid-cols-2 gap-1.5 text-xs sm:flex sm:flex-wrap">
      {Array.from(stages.entries(), ([stage, event]) => {
        const running = event.type === 'stage_start';
        const failed = !running && !stageSucceeded(event.status);
        return (
          <li key={stage} title={agentFailureHint(event.error_code, language) ?? event.error_code}
            className="min-w-0 rounded-lg border border-border bg-background/60 px-2.5 py-1.5">
            <div className="flex items-center gap-2 leading-5">
              <span className="truncate font-medium text-foreground">{stageName(stage, language)}</span>
              <span className={cn('ml-auto font-mono tabular-nums', failed ? 'text-danger' : 'text-muted-foreground')}>
                {running ? '…' : failed ? (language === 'zh' ? '未完成' : 'Failed') : `${(event.duration ?? 0).toFixed(1)}s`}
              </span>
            </div>
            <p className="flex items-center gap-1.5 truncate leading-5 text-muted-foreground">
              <span aria-hidden className={cn('size-1.5 shrink-0 rounded-full', running ? 'animate-pulse bg-primary' : failed ? 'bg-danger' : 'bg-success')} />
              {compactAgentName(event.backend!, language)}
            </p>
          </li>
        );
      })}
    </ul>
  );
}
