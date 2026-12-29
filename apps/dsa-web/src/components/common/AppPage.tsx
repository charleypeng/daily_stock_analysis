import type React from 'react';
import { cn } from '../../utils/cn';

interface AppPageProps {
  children: React.ReactNode;
  className?: string;
}

export const AppPage: React.FC<AppPageProps> = ({ children, className = '' }) => {
  return (
    <div className={cn('mx-auto min-h-full w-full max-w-[1500px] px-3 pb-8 pt-4 sm:px-5 xl:px-6', className)}>
      {children}
    </div>
  );
};
