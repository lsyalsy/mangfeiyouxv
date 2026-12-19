import React from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout.jsx'
import { ErrorBoundary, ErrorPage, LoadingPage } from './components/UI.jsx'
import { useApp } from './store.jsx'
import Login from './pages/Login.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Devices from './pages/Devices.jsx'
import Cockpit from './pages/Cockpit.jsx'
import RoutesPage from './pages/Routes.jsx'
import Missions from './pages/Missions.jsx'
import Events from './pages/Events.jsx'
import Orchard from './pages/Orchard.jsx'
import Evaluation from './pages/Evaluation.jsx'
import Experiments from './pages/Experiments.jsx'
import Integrations from './pages/Integrations.jsx'
import Rules from './pages/Rules.jsx'
import Evidence from './pages/Evidence.jsx'
import Settings from './pages/Settings.jsx'
import Users from './pages/Users.jsx'

export default function App() {
  const { loading, error, refresh, user, authReady, isAdmin } = useApp()
  if (!authReady) return <LoadingPage message="正在验证登录状态…" />
  if (!user) return <ErrorBoundary><Login /></ErrorBoundary>
  if (loading) return <LoadingPage />
  if (error) return <ErrorPage message={error} onRetry={() => refresh().catch(() => {})} />
  return <ErrorBoundary>
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="devices" element={<Devices />} />
        <Route path="cockpit" element={<Cockpit />} />
        <Route path="routes" element={<RoutesPage />} />
        <Route path="missions" element={<Missions />} />
        <Route path="events" element={<Events />} />
        <Route path="orchard" element={<Orchard />} />
        <Route path="evaluation" element={<Evaluation />} />
        <Route path="experiments" element={<Experiments />} />
        <Route path="integrations" element={<Integrations />} />
        <Route path="rules" element={<Rules />} />
        <Route path="evidence" element={<Evidence />} />
        <Route path="settings" element={<Settings />} />
        <Route path="users" element={isAdmin ? <Users /> : <Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  </ErrorBoundary>
}
