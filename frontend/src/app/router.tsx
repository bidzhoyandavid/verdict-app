import { Navigate, type RouteObject } from 'react-router'

import { RequireAuth } from '@/app/auth/RequireAuth'
import { AppLayout } from '@/app/layout/AppLayout'
import { ALL_SECTIONS, HOME_PATH } from '@/app/routes'
import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'
import { ForgotPasswordPage } from '@/pages/auth/ForgotPasswordPage'
import { LoginPage } from '@/pages/auth/LoginPage'
import { ResetPasswordPage } from '@/pages/auth/ResetPasswordPage'
import { NotFoundPage } from '@/pages/not-found/NotFoundPage'
import { PlaceholderPage } from '@/pages/placeholder/PlaceholderPage'
import { ProfilePage } from '@/pages/profile/ProfilePage'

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
          ...ALL_SECTIONS.map((section) => ({
            path: section.path,
            element: <PlaceholderPage section={section} />,
          })),
          { path: '*', element: <NotFoundPage /> },
        ],
      },
    ],
  },
]
