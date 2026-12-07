import { Icon, LogoMark, type IconName } from "./icons";

const POINTS: { icon: IconName; title: string; body: string }[] = [
  { icon: "qr", title: "Order from the table", body: "Guests scan, browse and order without waiting." },
  { icon: "flame", title: "A calmer kitchen", body: "Tickets reach the right station the moment they're placed." },
  { icon: "card", title: "Pay and turn tables faster", body: "Secure checkout, then clear and reset in a tap." },
];

/** Split-screen frame for sign-in style pages: brand story on the left (lg+), form on the right. */
export function AuthFrame({ children }: { children: React.ReactNode }) {
  return (
    <main className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <section
        aria-label="About SmartServe"
        className="relative hidden overflow-hidden bg-ink-950 p-12 text-white lg:flex lg:flex-col"
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-[radial-gradient(600px_400px_at_10%_0%,rgb(217_98_44/0.40),transparent_70%),radial-gradient(500px_400px_at_100%_100%,rgb(195_154_72/0.18),transparent_70%)]"
        />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-[0.07] [background-image:linear-gradient(rgb(255_255_255)_1px,transparent_1px),linear-gradient(90deg,rgb(255_255_255)_1px,transparent_1px)] [background-size:48px_48px] [mask-image:radial-gradient(ellipse_at_center,black,transparent_75%)]"
        />
        <div className="relative flex items-center gap-3">
          <LogoMark className="h-11 w-11" />
          <span className="font-display text-2xl font-semibold tracking-[-0.01em]">SmartServe</span>
        </div>
        <div className="relative mt-auto max-w-md">
          <p className="mb-4 text-xs font-semibold uppercase tracking-[0.2em] text-gold-300">Restaurant operations</p>
          <p className="font-display text-[2.6rem] font-medium leading-[1.1] tracking-[-0.02em]">
            Every table, ticket and bill, in one calm flow.
          </p>
          <ul className="mt-10 flex flex-col gap-5">
            {POINTS.map((p) => (
              <li key={p.title} className="flex items-start gap-4">
                <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white/[0.07] text-brand-300 ring-1 ring-white/10">
                  <Icon name={p.icon} className="h-5 w-5" />
                </span>
                <span>
                  <span className="block text-sm font-semibold">{p.title}</span>
                  <span className="block text-sm text-ink-400">{p.body}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative mt-12 text-xs text-ink-400">Staff remain available for every guest who prefers a person.</p>
      </section>
      <div className="flex items-center justify-center bg-ink-50 bg-[radial-gradient(700px_300px_at_50%_-80px,rgb(217_98_44/0.08),transparent)] p-5 sm:p-10">
        <div className="w-full max-w-[400px] animate-fade-up">
          <div className="mb-8 flex items-center gap-3 lg:hidden">
            <LogoMark className="h-10 w-10" />
            <span className="font-display text-xl font-semibold tracking-[-0.01em]">SmartServe</span>
          </div>
          {children}
        </div>
      </div>
    </main>
  );
}
