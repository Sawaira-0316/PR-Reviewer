import { useQueryClient } from "@tanstack/react-query";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useMe } from "../api/hooks";
import { Button } from "./ui";

const link = ({ isActive }: { isActive: boolean }) =>
  `rounded px-3 py-1.5 text-sm font-medium ${isActive ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"}`;

export function Layout() {
  const me = useMe();
  const client = useQueryClient();
  const navigate = useNavigate();

  async function logout() {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {
      // The server could not be told. The person leaves this page anyway; the session ends by
      // itself when it expires.
    }
    client.clear(); // nothing of the old login may stay in memory
    navigate("/login", { replace: true });
  }

  const user = me.data;
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
          <span className="font-semibold">PR Reviewer</span>
          <nav aria-label="Main" className="flex flex-1 gap-1">
            <NavLink to="/reviews" className={link}>Reviews</NavLink>
            <NavLink to="/repos" className={link}>Repositories</NavLink>
            <NavLink to="/usage" className={link}>Usage</NavLink>
            {user?.is_admin && <NavLink to="/admin" className={link}>Admin</NavLink>}
          </nav>
          {user && (
            <div className="flex items-center gap-2 text-sm">
              {user.avatar_url && (
                <img src={user.avatar_url} alt="" className="h-6 w-6 rounded-full" />
              )}
              <span>{user.login}</span>
              <Button onClick={() => void logout()}>Log out</Button>
            </div>
          )}
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}
