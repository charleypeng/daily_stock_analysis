import { FileText, Settings2 } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button } from '../common';
import { ChartIllustration } from '../common/ChartIllustration';
import { Card } from '../ui/card';

interface ResearchStartProps {
  setupMessage?: string;
  showExamples: boolean;
  analyzing: boolean;
  onOpenSettings: () => void;
  onSamplePreview: () => void;
  onExample: (code: string, label: string) => void;
}

export function ResearchStart({ setupMessage, showExamples, analyzing, onOpenSettings, onSamplePreview, onExample }: ResearchStartProps) {
  const { t } = useUiLanguage();
  const needsSetup = Boolean(setupMessage);
  const examples = [
    { code: '600519', label: t('home.quickTryMoutai') },
    { code: 'hk00700', label: t('home.quickTryTencent') },
    { code: 'AAPL', label: t('home.quickTryApple') },
    { code: '2330.TW', label: t('home.quickTryTsmc') },
  ];
  return (
    <Card className="flex min-h-full flex-col items-center justify-center gap-5 px-4 py-8 text-center">
      <div className="flex max-w-md flex-col items-center">
        <ChartIllustration className="mb-4 w-52 text-primary" />
        <h1 className="text-xl font-semibold tracking-tight">{t(needsSetup ? 'home.setupIncomplete' : 'home.startAnalysisTitle')}</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          {setupMessage ?? t('home.startAnalysisDescription')}
        </p>
      </div>
      {!needsSetup && showExamples && (
        <div>
          <p className="mb-2.5 text-xs font-medium text-secondary-text">{t('home.quickTryLabel')}</p>
          <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">
            {examples.map(({ code, label }) => (
              <Button
                key={code}
                variant="secondary"
                aria-label={`${code} ${label}`}
                disabled={analyzing}
                className="h-auto flex-col items-start gap-1 px-4 py-2.5 hover:border-primary/50"
                onClick={() => onExample(code, label)}
              >
                <span>{label}</span>
                <span className="font-mono text-xs font-normal text-muted-foreground">{code}</span>
              </Button>
            ))}
          </div>
        </div>
      )}
      <div className="flex flex-wrap justify-center gap-2">
        {needsSetup && (
          <Button onClick={onOpenSettings}>
            <Settings2 className="size-4" aria-hidden="true" />
            {t('home.openSettings')}
          </Button>
        )}
        <Button variant={needsSetup ? 'secondary' : 'ghost'} className="text-primary" onClick={onSamplePreview}>
          <FileText className="size-4" aria-hidden="true" />
          {t('home.previewSampleReport')}
        </Button>
      </div>
    </Card>
  );
}
