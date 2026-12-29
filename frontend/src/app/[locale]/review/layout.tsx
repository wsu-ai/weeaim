import { RequireSession } from "@/components/require-session";

export default function ReviewLayout({ children }: { children: React.ReactNode }) {
  return <RequireSession>{children}</RequireSession>;
}
