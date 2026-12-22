import { cn } from '../../lib/utils';

type InputProps = React.InputHTMLAttributes<HTMLInputElement>;

export function Input({ className, ...props }: InputProps) {
  return (
    <input
      className={cn(
        'w-full rounded-xl border border-line-strong bg-surface px-4 py-3',
        'text-fg placeholder-fg-muted text-base',
        'focus:outline-none focus:ring-2 focus:ring-focus focus:border-transparent',
        className
      )}
      {...props}
    />
  );
}
