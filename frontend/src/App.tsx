import { lazy, Suspense } from "react";
import { Link, NavLink, Route, Routes } from "react-router";
import { Loading } from "./components/ui";
import { RECORDED } from "./lib/recorded";
import NewChangePage from "./features/change/NewChangePage";
import IndexesPage from "./features/indexes/IndexesPage";
import OverviewPage from "./features/overview/OverviewPage";
import RunPage from "./features/runs/RunPage";
import RunsPage from "./features/runs/RunsPage";
import SystemPage from "./features/system/SystemPage";
import TablesPage from "./features/tables/TablesPage";

// The graph library is only needed on these two pages.
const LineagePage = lazy(() => import("./features/lineage/LineagePage"));
const PlanPage = lazy(() => import("./features/plan/PlanPage"));

const NAV = [
  ["/", "Overview"],
  ["/changes/new", "New change"],
  ["/runs", "Runs"],
  ["/lineage", "Lineage"],
  ["/tables", "Tables"],
  ["/indexes", "Key indexes"],
  ["/system", "System"],
] as const;

const REPOSITORY = "https://github.com/Ayush865/reflow";

export default function App() {
  return (
    <>
      <a href="#main" className="btn sr-only focus:not-sr-only focus:absolute focus:m-2">
        Skip to content
      </a>
      <header className="border-line bg-surface border-b">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-5 px-3 py-2 sm:px-4">
          <strong className="text-base">Reflow</strong>
          <nav aria-label="Main" className="flex flex-wrap gap-x-4">
            {NAV.filter(([to]) => !RECORDED || to !== "/changes/new").map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                className="!text-dim border-b-2 border-transparent py-1 !no-underline aria-[current=page]:!border-accent aria-[current=page]:!text-ink"
              >
                {label}
              </NavLink>
            ))}
          </nav>
        </div>
        {RECORDED && (
          <p className="bg-sunken px-3 py-2 text-center">
            <strong>Recorded demo.</strong> Every plan, check and number comes from real runs on a laptop. Nothing can
            be changed here. <a href="/how-it-works.html">See how it works</a> or{" "}
            <a href={REPOSITORY}>run it yourself</a>.
          </p>
        )}
      </header>
      <main id="main" className="mx-auto max-w-7xl p-3 sm:p-4">
        <Suspense fallback={<Loading />}>
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            {!RECORDED && <Route path="/changes/new" element={<NewChangePage />} />}
            <Route path="/plans/:planId" element={<PlanPage />} />
            <Route path="/runs" element={<RunsPage />} />
            <Route path="/runs/:runId" element={<RunPage />} />
            <Route path="/lineage" element={<LineagePage />} />
            <Route path="/tables/:modelId?" element={<TablesPage />} />
            <Route path="/indexes" element={<IndexesPage />} />
            <Route path="/system" element={<SystemPage />} />
            <Route
              path="*"
              element={
                <p>
                  No such page. <Link to="/">Go to the overview</Link>.
                </p>
              }
            />
          </Routes>
        </Suspense>
      </main>
    </>
  );
}
