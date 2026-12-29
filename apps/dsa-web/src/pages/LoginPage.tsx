import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import { Lock, ShieldCheck } from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Button, Input } from '../components/common';
import { ChartIllustration } from '../components/common/ChartIllustration';
import { ThemeToggle } from '../components/theme/ThemeToggle';
import { Card, CardHeader, CardContent, CardDescription } from '../components/ui/card';
import { UiLanguageToggle } from '../components/i18n/UiLanguageToggle';
import type { ParsedApiError } from '../api/error';
import { isParsedApiError } from '../api/error';
import { useAuth } from '../hooks';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import { SettingsAlert } from '../components/settings';
import { resolveLoginRedirect } from '../utils/loginRedirect';

const LoginPage: React.FC = () => {
  const { login, passwordSet, setupState } = useAuth();
  const { t } = useUiLanguage();
  const navigate = useNavigate();

  // Set page title
  useEffect(() => {
    document.title = t('login.pageTitle');
  }, [t]);
  const [searchParams] = useSearchParams();
  const redirect = resolveLoginRedirect(searchParams.get('redirect'));

  const [password, setPassword] = useState('');
  const [passwordConfirm, setPasswordConfirm] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | ParsedApiError | null>(null);
  const mountedRef = useRef(true);
  const submittingRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const isFirstTime = setupState === 'no_password' || !passwordSet;

  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const prefersReducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReducedMotion) {
      return;
    }

    const handleMouseMove = (e: MouseEvent) => {
      const node = rootRef.current;
      if (!node || window.innerWidth <= 0 || window.innerHeight <= 0) {
        return;
      }
      const x = e.clientX / window.innerWidth - 0.5;
      const y = e.clientY / window.innerHeight - 0.5;
      node.style.setProperty('--login-px', x.toFixed(4));
      node.style.setProperty('--login-py', y.toFixed(4));
    };
    window.addEventListener("mousemove", handleMouseMove, { passive: true });
    return () => window.removeEventListener("mousemove", handleMouseMove);
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting || submittingRef.current) return;
    setError(null);
    if (isFirstTime && password !== passwordConfirm) {
      setError(t('login.passwordMismatch'));
      return;
    }
    submittingRef.current = true;
    setIsSubmitting(true);
    try {
      const result = await login(password, isFirstTime ? passwordConfirm : undefined);
      if (!mountedRef.current) return;
      if (result.success) {
        navigate(redirect, { replace: true });
      } else {
        setError(result.error ?? t('login.loginFailed'));
      }
    } finally {
      submittingRef.current = false;
      if (mountedRef.current) {
        setIsSubmitting(false);
      }
    }
  };

  return (
    <div ref={rootRef} className="relative flex min-h-dvh items-center justify-center bg-background px-4 py-16">
      <div className="absolute right-4 top-4 flex items-center gap-1">
        <UiLanguageToggle />
        <ThemeToggle />
      </div>
      <Card className="grid w-full max-w-[26rem] overflow-hidden shadow-soft-card-strong md:max-w-[52rem] md:grid-cols-[0.95fr_1.05fr]">
        <div className="relative flex items-center gap-3 overflow-hidden border-b border-border bg-primary/5 px-6 py-5 md:flex-col md:items-start md:justify-between md:gap-12 md:border-b-0 md:border-r md:p-10">
          <img src="/dsa.svg" className="size-9 md:size-11" alt="" />
          <div>
            <h2 className="text-lg font-semibold leading-tight tracking-tight md:text-[30px]">DAILY STOCK</h2>
            <h3 className="mt-1 text-xs font-medium tracking-wide text-muted-foreground md:text-base">
              Analysis Engine
            </h3>
          </div>
          <div
            className="absolute -right-7 w-32 opacity-50 motion-reduce:transform-none md:static md:-mx-5 md:w-[calc(100%+2.5rem)] md:opacity-100"
            style={{ translate: 'calc(var(--login-px, 0) * 10px) calc(var(--login-py, 0) * 10px)' }}
          >
            <ChartIllustration className="w-full text-primary" />
          </div>
        </div>
        <div className="flex flex-col justify-center p-6 sm:p-8 md:p-10">
          <CardHeader className="mb-6 gap-2 p-0">
            <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
              {isFirstTime ? <ShieldCheck className="size-5 text-primary" /> : <Lock className="size-5 text-primary" />}
              {isFirstTime ? t('login.setupTitle') : t('login.adminLogin')}
            </h1>
            <CardDescription className="leading-6">
              {isFirstTime ? t('login.setupDescription') : t('login.loginDescription')}
            </CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            <form onSubmit={handleSubmit} className="space-y-5">
              <div className="space-y-4">
                <Input
                  id="password"
                  type="password"
                  appearance="login"
                  allowTogglePassword
                  iconType="password"
                  label={isFirstTime ? t('login.adminPassword') : t('login.loginPassword')}
                  placeholder={isFirstTime ? t('login.setupPasswordPlaceholder') : t('login.loginPasswordPlaceholder')}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  disabled={isSubmitting}
                  autoFocus
                  autoComplete={isFirstTime ? 'new-password' : 'current-password'}
                />

                {isFirstTime && (
                  <Input
                    id="passwordConfirm"
                    type="password"
                    appearance="login"
                    allowTogglePassword
                    iconType="password"
                    label={t('login.confirmPassword')}
                    placeholder={t('login.confirmPasswordPlaceholder')}
                    value={passwordConfirm}
                    onChange={(e) => setPasswordConfirm(e.target.value)}
                    disabled={isSubmitting}
                    autoComplete="new-password"
                  />
                )}
              </div>

              {error && (
                <div className="overflow-hidden">
                  <SettingsAlert
                    title={isFirstTime ? t('login.setupFailed') : t('login.validationFailed')}
                    message={isParsedApiError(error) ? error.message : error}
                    variant="error"
                    className="!border-[var(--login-error-border)] !bg-[var(--login-error-bg)] !text-[var(--login-error-text)]"
                  />
                </div>
              )}

              <Button
                type="submit"
                className="w-full"
                isLoading={isSubmitting}
                loadingText={isFirstTime ? t('login.setupSubmitting') : t('login.loginSubmitting')}
              >
                {isFirstTime ? t('login.setupSubmit') : t('login.loginSubmit')}
              </Button>
            </form>
          </CardContent>
        </div>
      </Card>
    </div>
  );
};

export default LoginPage;
