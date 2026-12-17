"use client";

interface PoweredByProps {
  className?: string;
}

export function PoweredBy({ className = "" }: PoweredByProps) {
  const handleNavigate = () => {
    window.open("https://fagoonai.com", "_blank", "noopener,noreferrer");
  };

  return (
    <button
      type="button"
      className={`flex select-none items-center justify-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-muted-foreground/70 transition hover:text-foreground ${className}`}
      onClick={handleNavigate}
    >
      Powered by
      <strong className="font-semibold text-foreground/80">Fagoon AI</strong>
    </button>
  );
}
