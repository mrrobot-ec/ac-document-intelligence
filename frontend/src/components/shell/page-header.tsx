import { cn } from "@/lib/cn";

export function PageHeader({
  title, subtitle, eyebrow, actions, className,
}: {
  title: string;
  subtitle?: string;
  eyebrow?: string;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("header-wash border-b border-linen px-7 pb-5 pt-6", className)}>
      <div className="flex items-end justify-between gap-4">
        <div>
          {eyebrow && <div className="eyebrow mb-1">{eyebrow}</div>}
          <h1 className="font-serif text-[26px] font-medium leading-tight text-forest">{title}</h1>
          {subtitle && <p className="mt-1 max-w-2xl text-[13px] text-grey/70">{subtitle}</p>}
        </div>
        {actions && <div className="flex items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}
