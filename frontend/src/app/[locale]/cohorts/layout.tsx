import { RequireSession } from "@/components/require-session";

export default function CohortsLayout({ children }: { children: React.ReactNode }) {
  return <RequireSession>{children}</RequireSession>;
}
