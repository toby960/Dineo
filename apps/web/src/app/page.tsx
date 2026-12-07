import Link from "next/link";
import { Icon, LogoMark } from "@/components/ui/icons";

export default function Home() {
  return (
    <main className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden bg-ink-950 px-6 py-16 text-center text-white">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(700px_420px_at_50%_0%,rgb(217_98_44/0.38),transparent_70%),radial-gradient(500px_360px_at_50%_110%,rgb(195_154_72/0.16),transparent_70%)]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-[0.06] [background-image:linear-gradient(rgb(255_255_255)_1px,transparent_1px),linear-gradient(90deg,rgb(255_255_255)_1px,transparent_1px)] [background-size:56px_56px] [mask-image:radial-gradient(ellipse_at_center,black,transparent_70%)]"
      />
      <div className="relative flex max-w-xl animate-fade-up flex-col items-center">
        <LogoMark className="h-16 w-16" />
        <h1 className="mt-6 font-display text-5xl font-semibold tracking-[-0.02em] sm:text-6xl">SmartServe</h1>
        <p className="mt-3 text-xs font-semibold uppercase tracking-[0.22em] text-gold-300">Order · Cook · Serve · Settle</p>
        <p className="mt-6 max-w-md text-base leading-relaxed text-ink-300">
          Guests: scan the QR code on your table to see the menu and order. Need help? Any member of our team is happy to
          assist.
        </p>
        <div className="mt-10 flex flex-col items-center gap-3 sm:flex-row">
          <span className="inline-flex items-center gap-2 rounded-full bg-white/[0.07] px-4 py-2.5 text-sm text-ink-300 ring-1 ring-white/10">
            <Icon name="qr" className="h-4 w-4 text-brand-300" />
            Scan your table&apos;s code
          </span>
          <Link
            href="/login"
            className="inline-flex items-center gap-2 rounded-full bg-gradient-to-b from-brand-500 to-brand-600 px-5 py-2.5 text-sm font-semibold text-white shadow-glow transition hover:from-brand-600 hover:to-brand-700"
          >
            Staff sign in
            <Icon name="arrowRight" className="h-4 w-4" />
          </Link>
        </div>
      </div>
    </main>
  );
}
