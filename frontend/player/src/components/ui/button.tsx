import { cn } from '../../lib/utils';

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'default' | 'outline' | 'ghost' | 'destructive';
  size?: 'sm' | 'md' | 'lg';
}

export function Button({ className, variant = 'default', size = 'md', ...props }: ButtonProps) {
  return (
    <button
      className={cn(
        'inline-flex items-center justify-center rounded-xl font-semibold transition-colors',
        'focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-offset-canvas',
        'disabled:opacity-50 disabled:pointer-events-none',
        'active:scale-95',
        variant === 'default' && 'bg-accent text-on-accent hover:bg-accent-hover focus:ring-focus',
        variant === 'outline' && 'border border-line-strong text-fg hover:bg-raised focus:ring-focus',
        variant === 'ghost' && 'text-fg-secondary hover:bg-raised hover:text-fg focus:ring-focus',
        variant === 'destructive' && 'bg-danger text-on-danger hover:bg-danger-hover focus:ring-focus',
        size === 'sm' && 'px-3 py-2 text-sm',
        size === 'md' && 'px-5 py-3 text-base',
        size === 'lg' && 'px-6 py-4 text-lg',
        className
      )}
      {...props}
    />
  );
}
