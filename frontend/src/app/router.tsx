import { Navigate, type RouteObject } from 'react-router'

import { RequireAuth } from '@/app/auth/RequireAuth'
import { AppLayout } from '@/app/layout/AppLayout'
import { HOME_PATH } from '@/app/routes'
import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'
import { ForgotPasswordPage } from '@/pages/auth/ForgotPasswordPage'
import { LoginPage } from '@/pages/auth/LoginPage'
import { ResetPasswordPage } from '@/pages/auth/ResetPasswordPage'
import { NotFoundPage } from '@/pages/not-found/NotFoundPage'
import { CompanyContextPage } from '@/pages/company/CompanyContextPage'
import { ConnectionsPage } from '@/pages/connections/ConnectionsPage'
import { HistoryPage } from '@/pages/history/HistoryPage'
import { MetricsPage } from '@/pages/metrics/MetricsPage'
import { QueriesPage } from '@/pages/queries/QueriesPage'
import { MembersPage } from '@/pages/members/MembersPage'
import { TeamPage } from '@/pages/members/TeamPage'
import { ProfilePage } from '@/pages/profile/ProfilePage'
import { BacklogPage } from '@/pages/tests/BacklogPage'
import { BoardPage } from '@/pages/tests/BoardPage'
import { NewTestPage } from '@/pages/tests/NewTestPage'
import { TestFormPage } from '@/pages/tests/TestFormPage'
import { TestPage } from '@/pages/tests/TestPage'

// Маршруты без привязки к типу роутера: браузер в приложении, память — в тестах.
export const routes: RouteObject[] = [
  // До входа: вход, приглашение и сброс пароля. Регистрации без приглашения нет.
  { path: '/login', element: <LoginPage /> },
  { path: '/forgot-password', element: <ForgotPasswordPage /> },
  { path: '/reset-password', element: <ResetPasswordPage /> },
  { path: '/invite', element: <AcceptInvitePage /> },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppLayout />,
        children: [
          { index: true, element: <Navigate to={HOME_PATH} replace /> },
          { path: '/profile', element: <ProfilePage /> },
          // Готовые экраны этапа 1; остальные разделы — заглушки с номером этапа.
          { path: '/settings/members', element: <MembersPage /> },
          { path: '/settings/teams/:teamId', element: <TeamPage /> },
          { path: '/settings/context', element: <CompanyContextPage /> },
          // Экран этапа 2.
          { path: '/settings/connections', element: <ConnectionsPage /> },
          // Экран этапа 3.
          { path: '/settings/metrics', element: <MetricsPage /> },
          { path: '/settings/queries', element: <QueriesPage /> },
          // Экраны этапа 4: канбан (S6), форма (S7) и дизайн (S8).
          { path: '/tests', element: <BoardPage /> },
          { path: '/backlog', element: <BacklogPage /> },
          { path: '/tests/new', element: <NewTestPage /> },
          { path: '/tests/new/form', element: <TestFormPage /> },
          // Дизайн (S8) или проверка (S9): решают статус теста и кто смотрит.
          { path: '/tests/:testId', element: <TestPage /> },
          { path: '/tests/:testId/form', element: <TestFormPage /> },
          { path: '/history', element: <HistoryPage /> },
          { path: '*', element: <NotFoundPage /> },
        ],
      },
    ],
  },
]
