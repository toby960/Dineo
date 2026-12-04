import Link from "next/link";

export default function Home() {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-4 p-6 text-center">
      <h1 className="text-3xl font-semibold text-brand-700">SmartServe</h1>
      <p className="max-w-md text-ink-700">
        Guests: scan the QR code on your table to see the menu and order. Need help? Any member of our team is happy to
        assist.
      </p>
      <Link href="/login" className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700">
        Staff sign in
      </Link>
    </main>
  );
}
