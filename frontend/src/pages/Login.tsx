import { Navigate } from "react-router-dom";
import { API_BASE } from "../api/client";
import { useMe } from "../api/hooks";
import { Card, Loading } from "../components/ui";

export function Login() {
  const me = useMe();
  if (me.isPending) return <div className="p-8"><Loading /></div>;
  if (me.data) return <Navigate to="/reviews" replace />;

  return (
    <div className="mx-auto mt-24 max-w-sm">
      <Card>
        <h1 className="mb-2 text-xl font-semibold">PR Reviewer</h1>
        <p className="mb-4 text-sm text-slate-600">
          Log in with GitHub to see the reviews of the accounts where the App is installed.
        </p>
        {/* A normal link, not a request: the browser must leave this page and go to GitHub. */}
        <a
          href={`${API_BASE}/api/v1/auth/github/login`}
          className="block rounded bg-slate-900 px-4 py-2 text-center text-sm font-medium text-white hover:bg-slate-700"
        >
          Log in with GitHub
        </a>
      </Card>
    </div>
  );
}
