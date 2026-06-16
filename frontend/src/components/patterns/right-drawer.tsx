"use client";
import * as Dialog from "@radix-ui/react-dialog";
import { cn } from "@/lib/cn";

export function RightDrawer({
  open, onOpenChange, title, description = "Details panel", tone = "light", children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  description?: string;
  tone?: "light" | "dark";
  children: React.ReactNode;
}) {
  const dark = tone === "dark";
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-forest/25 data-[state=open]:[animation:overlay-in_150ms_ease]" />
        <Dialog.Content
          className={cn(
            "fixed right-0 top-0 z-50 flex h-screen w-[380px] flex-col border-l shadow-2xl outline-none",
            "data-[state=open]:[animation:drawer-in_150ms_ease]",
            dark ? "bg-forest text-linen border-forest" : "bg-canvas text-grey border-linen",
          )}
        >
          <Dialog.Description className="sr-only">{description}</Dialog.Description>
          <div className={cn("flex items-center justify-between border-b px-5 py-4", dark ? "border-white/10" : "border-linen")}>
            <Dialog.Title className={cn("font-serif text-[16px] font-medium", dark ? "text-linen" : "text-forest")}>
              {title}
            </Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className={cn("rounded p-1 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-gold", dark ? "text-linen/60 hover:text-linen" : "text-grey/50 hover:text-grey")}
            >
              ✕
            </Dialog.Close>
          </div>
          <div className="flex-1 overflow-auto px-5 py-4">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
