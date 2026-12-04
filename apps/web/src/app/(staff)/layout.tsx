import { StaffProvider } from "@/lib/staff/context";
import { StaffShell } from "./shell";

export default function StaffLayout({ children }: { children: React.ReactNode }) {
  return (
    <StaffProvider>
      <StaffShell>{children}</StaffShell>
    </StaffProvider>
  );
}
