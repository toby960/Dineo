"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api/client";
import type { Location, Me } from "./types";

interface StaffState {
  me: Me;
  locations: Location[];
  location: Location;
  setLocationId: (id: string) => void;
  can: (permission: string) => boolean;
  logout: () => Promise<void>;
  /** location-scoped API path: loc('/orders') => /api/v1/locations/{id}/orders */
  loc: (path: string) => string;
}

const Ctx = createContext<StaffState | null>(null);
const LOCATION_KEY = "ss.location";

export function StaffProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [locations, setLocations] = useState<Location[]>([]);
  const [locationId, setLocationIdState] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [m, locs] = await Promise.all([
          api<Me>("/api/v1/auth/me"),
          api<Location[]>("/api/v1/locations"),
        ]);
        if (cancelled) return;
        setMe(m);
        setLocations(locs);
        const saved = localStorage.getItem(LOCATION_KEY);
        setLocationIdState(locs.find((l) => l.id === saved)?.id ?? locs[0]?.id ?? null);
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          router.replace(`/login?next=${encodeURIComponent(window.location.pathname)}`);
        } else if (!cancelled) {
          setError(e instanceof Error ? e.message : "Failed to load your account");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  const setLocationId = useCallback((id: string) => {
    localStorage.setItem(LOCATION_KEY, id);
    setLocationIdState(id);
  }, []);

  const value = useMemo<StaffState | null>(() => {
    const location = locations.find((l) => l.id === locationId);
    if (!me || !location) return null;
    const perms = new Set([...(me.permissions_by_location["*"] ?? []), ...(me.permissions_by_location[location.id] ?? [])]);
    return {
      me,
      locations,
      location,
      setLocationId,
      can: (p) => perms.has(p),
      loc: (path) => `/api/v1/locations/${location.id}${path}`,
      logout: async () => {
        await api("/api/v1/auth/logout", { method: "POST" }).catch(() => undefined);
        router.replace("/login");
      },
    };
  }, [me, locations, locationId, setLocationId, router]);

  if (error) return <div className="p-6 text-sm text-red-700">{error}</div>;
  if (!value) {
    return (
      <div className="flex min-h-dvh items-center justify-center text-sm text-ink-500">
        {me && locations.length === 0 ? "Your account has no locations assigned." : "Loading…"}
      </div>
    );
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useStaff(): StaffState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useStaff must be used inside StaffProvider");
  return v;
}
