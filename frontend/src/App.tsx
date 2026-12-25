import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { RequireLogin } from "./auth/RequireLogin";
import { Layout } from "./components/Layout";
import { Admin } from "./pages/Admin";
import { Login } from "./pages/Login";
import { RepoSettings } from "./pages/RepoSettings";
import { Repositories } from "./pages/Repositories";
import { ReviewDetailPage } from "./pages/ReviewDetail";
import { Reviews } from "./pages/Reviews";
import { Loading } from "./components/ui";

// The charts library is large, and only this page needs it.
const Usage = lazy(() => import("./pages/Usage").then((m) => ({ default: m.Usage })));

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireLogin>
            <Layout />
          </RequireLogin>
        }
      >
        <Route path="/reviews" element={<Reviews />} />
        <Route path="/reviews/:id" element={<ReviewDetailPage />} />
        <Route path="/repos" element={<Repositories />} />
        <Route path="/repos/:installationId/:repoId" element={<RepoSettings />} />
        <Route
          path="/usage"
          element={
            <Suspense fallback={<Loading />}>
              <Usage />
            </Suspense>
          }
        />
        <Route path="/admin" element={<Admin />} />
      </Route>
      <Route path="*" element={<Navigate to="/reviews" replace />} />
    </Routes>
  );
}
