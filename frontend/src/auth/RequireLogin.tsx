import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useMe } from "../api/hooks";
import { ErrorBox, Loading } from "../components/ui";

/** Show the page only to someone who is logged in; send everyone else to the login page. */
export function RequireLogin({ children }: { children: ReactNode }) {
  const me = useMe();
  if (me.isPending) return <div className="p-8"><Loading what="Checking your login" /></div>;
  if (me.error instanceof ApiError && me.error.status === 401) return <Navigate to="/login" replace />;
  if (me.error) return <div className="p-8"><ErrorBox error={me.error} onRetry={() => void me.refetch()} /></div>;
  return <>{children}</>;
}
