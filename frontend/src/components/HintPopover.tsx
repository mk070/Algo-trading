import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { CircleHelp, X } from 'lucide-react';

function anchor(button: HTMLButtonElement) {
  const rect = button.getBoundingClientRect();
  const width = Math.min(320, window.innerWidth - 24);
  const left = Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12));
  const above = rect.top >= 180 || rect.top > window.innerHeight - rect.bottom;
  return { left, width, maxHeight: Math.max(80, Math.min(300, above ? rect.top - 16 : window.innerHeight - rect.bottom - 16)),
    ...(above ? {bottom: Math.max(12,window.innerHeight - rect.top + 6)} : {top: Math.max(12,rect.bottom + 6)}) };
}

export function HintPopover({ label, children }: { label: string; children: ReactNode }) {
  const id = useId(), button = useRef<HTMLButtonElement>(null), panel = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<{ left: number; width: number; bottom?: number; top?: number; maxHeight: number } | null>(null);
  const close = () => setPosition(null);
  useEffect(() => {
    if (!position) return;
    const dismiss = (e: PointerEvent) => {
      if (!button.current?.contains(e.target as Node) && !panel.current?.contains(e.target as Node)) close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { close(); button.current?.focus(); }
    };
    const viewport = (e: Event) => {
      if (e.target instanceof Node && panel.current?.contains(e.target)) return;
      if (button.current) setPosition(anchor(button.current));
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', key);
    window.addEventListener('resize', viewport);
    window.addEventListener('scroll', viewport, true);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', key);
      window.removeEventListener('resize', viewport);
      window.removeEventListener('scroll', viewport, true);
    };
  }, [position]);
  return <>
    <button ref={button} type="button" aria-label={label} aria-haspopup="dialog" aria-expanded={!!position} aria-controls={position ? id : undefined}
      className="inline-flex items-center justify-center shrink-0 w-11 h-11 rounded-md text-slate-400 hover:text-emerald-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
      onClick={e => {
        e.stopPropagation();
        if (position) { close(); return; }
        setPosition(anchor(e.currentTarget));
      }}><CircleHelp aria-hidden="true" className="w-4 h-4"/></button>
    {position && createPortal(<div ref={panel} id={id} role="dialog" aria-label={label} style={position}
        onClick={e=>e.stopPropagation()}
        className="fixed z-[100] overflow-y-auto rounded-xl border border-slate-700 bg-slate-900 text-slate-200 shadow-xl p-3 text-xs leading-relaxed break-words">
        <div className="flex items-center justify-between gap-2 mb-2"><strong className="text-sm text-white">{label}</strong>
          <button type="button" aria-label="Close hint" className="shrink-0 p-2 rounded-md hover:bg-slate-800" onClick={()=>{close();button.current?.focus();}}><X className="w-4 h-4"/></button>
        </div>{children}</div>, document.body)}
  </>;
}
